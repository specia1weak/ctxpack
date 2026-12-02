# `ctxpack` 架构设计文档（v0.2 闭环版）

本文档定义 `ctxpack`（命令名 `ctx`）从 v0.1 单文件脚本向**多源、可递归、带预算控制、多输出模式**的本地上下文打包引擎演进的完整架构。

---

## 1. 设计定位与架构红线

`ctxpack` 的定位是面向 macOS 的**纯本地“上下文装弹器”**：将本地文档及其关联图片、子文档、数据文件快速压成适合大模型阅读的形态并写入系统剪贴板。

### 1.1 不可妥协的红线

1. **绝不碰对话与模型层**：不接大模型 API、不做聊天 UI、不管理对话历史。
2. **纯本地、低延迟、零后端**：所有处理在本机完成，不依赖远程服务，核心链路不引入重型常驻依赖，保证碎片时间可维护。
3. **IR 稳定，引擎与输出自由插拔**：全链路只认统一的中间表示（`ContextBundle`）。底层 Markdown 解析引擎（正则 / `markdown-it-py`）、数据投影引擎（标准库 / 可选 `polars`）和输出策略均可独立替换，绝不跨层反向依赖。
4. **防幻觉与安全闭环**：任何有损裁剪必须向大模型显式声明省略范围；任何隐私脱敏改写必须在所有输出模式（包括 `--files`）下严格生效，不允许旁路泄露原始文件。

---

## 2. 总体架构与四阶段闭环流水线

v0.1 采用扁平的 `ContextPayload(content: str)` 模型，在遇到「嵌套 `.md` 同名图片冲突」「跨文件统一预算分配」「脱敏后多文件输出」时会出现结构断层。v0.2 将中间契约升维为**带局部作用域的单元集合 `ContextBundle`**，并将执行链路收口为确定性的四阶段单向管道：

```text
CLI 输入: ctx <target...> [--pdf | --text | --files] [-d N] [--budget N] [--detail ...] [-o] [-r]
   │
   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Phase 1: LOAD（输入适配层 adapters/）                                     │
│   读取入口文件 -> 产出初始 ContextBundle（仅含 primary ContentUnit）         │
│   提取本地引用并按完备四分法标记：media | document | data | opaque         │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Phase 2: EXPAND（文档图展开 middlewares/expand_docs.py）                  │
│   对 unit.resources 中的 document 引用做 BFS 展开（受 max_depth 约束）      │
│   • visited: set[Path] 防环路与菱形重复                                   │
│   • 支持 #anchor 章节切片                                                │
│   • 子文档作为独立 ContentUnit 追加，自带局部 resources（彻底隔离同名图片） │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Phase 3: PROJECT（叶子数据投影 middlewares/embed_data.py + projectors/）   │
│   汇总全部 unit 中去重后的 data 引用，由注水算法分配全局剩余字符预算          │
│   • 按后缀路由至 FileProjector（csv / json / log / text）                 │
│   • 产出 L0~L3 投影 + 防幻觉元信息，作为 data_appendix ContentUnit 追加    │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Phase 4a: TRANSFORM（横切中间件 middlewares/）                            │
│   统一遍历 bundle.units（主文 + 子文档 + 数据附录无死角覆盖）               │
│   • redact.py: 隐私脱敏（若发生替换，置 bundle.content_mutated = True）    │
│   • stats.py:  估算字符/Token 与各单元保真度诊断信息                       │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
┌─────────────────────────────────────────────────────────────────────────┐
│ Phase 4b: DELIVER（输出策略与交付层 outputs/）                             │
│   纯消费 ContextBundle，严禁反向导入 adapters/                            │
│   • text_output:  serializer 拼接 -> pbcopy                             │
│   • pdf_output:   逐 Unit 渲染 HTML + 各自局部内嵌图片 -> 无头 Chromium    │
│   • files_output: 未改写单主文用原文件；已改写/多单元先落盘临时 .md        │
│                   再连同 all_local_media 经 JXA NSPasteboard 写入剪贴板   │
└────────────────────────────────────┬────────────────────────────────────┘
                                     ▼
后置动作: -o (open 预览) / -r (Finder 高亮定位)
```

### 2.1 模块依赖方向矩阵（铁律）

任何模块只允许向下游基础层单向依赖，禁止同层互调或输出层反向依赖输入层：

| 模块 | 允许导入的内部模块 | 明确禁止导入 |
| --- | --- | --- |
| `models.py` | 无（仅 Python 标准库） | 项目内任何其他模块 |
| `protocols.py` | `models.py` | `adapters/`, `middlewares/`, `projectors/`, `outputs/` |
| `resources.py` | `models.py` | `adapters/`, `outputs/` |
| `adapters/` | `models.py`, `protocols.py`, `resources.py` | `middlewares/`, `projectors/`, `outputs/` |
| `projectors/` | `models.py`, `protocols.py` | `adapters/`, `middlewares/`, `outputs/` |
| `middlewares/` | `models.py`, `protocols.py`, `adapters/`（仅 `expand_docs`）, `projectors/`（仅 `embed_data`） | `outputs/`, `cli.py` |
| `outputs/` | `models.py`, `protocols.py` | **`adapters/`**, `middlewares/`, `projectors/` |
| `pipeline.py` | `models.py`, `protocols.py` | 具体适配器/输出实现（由 `cli.py` 注入） |
| `cli.py` | 顶层装配入口，负责注册表查询与依赖注入 | 不写任何解析、投影、渲染业务逻辑 |

---

## 3. 目录结构与文件命名规范

```text
ctxpack/
├── pyproject.toml
├── README.md
├── docs/
│   └── architecture.md
├── playground/
├── tests/
│   ├── fixtures/
│   ├── test_models.py
│   ├── test_resources.py
│   ├── test_markdown_adapter.py
│   ├── test_expand_docs.py
│   ├── test_budget_and_projectors.py
│   └── test_outputs.py
└── src/ctxpack/
    ├── __init__.py
    ├── cli.py
    ├── models.py
    ├── protocols.py
    ├── pipeline.py
    ├── resources.py
    ├── adapters/
    │   ├── __init__.py
    │   ├── markdown_adapter.py
    │   └── plain_adapter.py
    ├── middlewares/
    │   ├── __init__.py
    │   ├── expand_docs.py
    │   ├── embed_data.py
    │   ├── redact.py
    │   └── stats.py
    ├── projectors/
    │   ├── __init__.py
    │   ├── budget.py
    │   ├── csv_projector.py
    │   ├── json_projector.py
    │   ├── log_projector.py
    │   └── text_projector.py
    └── outputs/
        ├── __init__.py
        ├── serializer.py
        ├── text_output.py
        ├── pdf_output.py
        ├── files_output.py
        └── clipboard.py
```

---

## 4. 分阶段实施路线

* **M1**：核心契约落地（`models.py`、`protocols.py`、`resources.py`、`pipeline.py`）、`adapters/`、`outputs/serializer.py` / `text_output.py` / `pdf_output.py`、`cli.py` 与 `tests/` 基线。
* **M2**：原生多文件剪贴板（JXA `NSPasteboard`、`files_output.py`、`--files`）与 Obsidian 双链 `![[...]]` 补齐。
* **M3**：注水预算（`projectors/budget.py`）与叶子数据投影器（`csv` / `json` / `log` / `text`）及 `middlewares/embed_data.py`。
* **M4**：递归文档展开（`middlewares/expand_docs.py`）、隐私脱敏（`middlewares/redact.py`）与统计诊断（`middlewares/stats.py`）。
