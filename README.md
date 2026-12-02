# ctxpack (`ctx`)

一个面向 macOS 的本地上下文打包命令行工具。将零散的本地文档、图片与数据快速压成适合大模型阅读的成品并写入系统剪贴板，切到网页端 AI 直接 `Cmd + V` 即可投喂。

---

## 一、底层诉求与设计哲学

### 1. 为什么做这个工具？

随着大模型能力持续增强、上下文窗口不断拉长，人机协作的真正瓶颈已经从“模型够不够聪明”转移到了**“人类向 AI 输送上下文的速度”**。

在日常工作流中（例如本地 Agent / Codex 生成分析报告，再交给网页版 Gemini / Claude / ChatGPT 做多模态复核或讨论），存在明显的物理断层：

* **图文割裂**：本地 Markdown 中的图片是相对路径引用，直接复制文本或拖入 `.md` 文件时，浏览器沙盒无法读取本地硬盘图片，AI 看不到图。
* **操作路径过长**：被迫打开编辑器导出 PDF $\rightarrow$ 选保存目录 $\rightarrow$ 打开 Finder 寻找临时文件 $\rightarrow$ 拖进网页 $\rightarrow$ 事后手动清理污染项目目录的临时文件。
* **多源信息零碎**：上下文常散落在文档链接的 `.csv`、代码变更 `git diff`、大表格和终端日志里，缺乏统一、低摩擦的打包入口。

### 2. 核心定位与设计红线

`ctxpack` 的定位始终是一把极度克制的**“上下文装弹器”**——不管对面换了哪家大模型、用网页端还是本地客户端，它只负责把最干净、最完整的上下文压进系统剪贴板。

为了保证每周碎片时间也能轻松维护、不陷入重型软件泥潭，后续迭代死守以下红线：

1. **绝不碰对话管理**：不接入大模型 API、不做聊天 UI、不管理对话历史。
2. **纯本地无后端**：不依赖云端服务器，零运维成本，所有处理与数据均不出本机。
3. **不改变原有工作习惯**：不要求用户迁移文档或切换编辑器，输入是现有的本地文件，输出永远是系统剪贴板。
4. **管道优先于单点脚本**：虽然从带图 Markdown 起步，但底层始终维持统一的三段式管道，保证未来新需求可以像插积木一样低成本接入。

---

## 二、当前架构（v0.1）

采用**三段式单向数据管道**，所有模块通过统一的数据契约 `ContextPayload` 解耦：

```text
终端命令: ctx <target> [--pdf | --text] [-o] [-r]
   │
   ▼
[1. 输入适配层 adapters/]     读取源文件、解析本地依赖 ──► 产出 ContextPayload
   │
   ▼
[2. 中间件层 middlewares/]    通用加工（脱敏 / 内联 / 模板 / 估算，当前预留为空）
   │
   ▼
[3. 输出交付层 outputs/]      智能分流 ──► 渲染 PDF 或纯文本 ──► 写入 macOS 剪贴板
```

### 目录结构

```text
ctxpack/
├── pyproject.toml              # 依赖与全局 CLI 命令映射 (ctx = "ctxpack.cli:main")
├── README.md
└── src/ctxpack/
    ├── __init__.py
    ├── cli.py                  # CLI 参数解析、格式路由表 (ADAPTERS)、后置动作 (-o/-r)
    ├── pipeline.py             # 核心数据契约 ContextPayload 与管道执行器
    ├── adapters/               # 【输入层】不同格式与上下文源的解析器
    │   └── markdown.py         # 解析 .md，基于文件所在目录校验本地图片路径
    ├── middlewares/            # 【中间件层】通用内容加工插件（待扩展）
    └── outputs/                # 【输出层】渲染与系统剪贴板交付
        ├── pdf.py              # 复用本机 Chromium 无头打印 AI 友好型 PDF
        └── clipboard.py        # 封装 pbcopy 与 macOS 原生 NSPasteboard (JXA)
```

### 关键工程取舍

* **延迟媒体编码**：`adapters/markdown.py` 阶段只收集图片的磁盘路径，不提前做 Base64 编码，保证 `ContextPayload.content` 在经过中间件时始终是轻量干净的纯文本；直到确定渲染 PDF 时才在 `outputs/pdf.py` 中内嵌图片。
* **严格相对路径 + 显式告警**：本地资源寻址严格遵循 Markdown 标准（以 `.md` 文件所在目录为基准）；若路径失效，在终端打印实际拼接的完整绝对路径告警，绝不静默丢图。
* **原生 `NSPasteboard` 协议**：通过 JXA 直接调用 AppKit 的 `NSPasteboard.generalPasteboard.writeObjects()` 写入标准 `public.file-url`，粘贴行为与 Finder 原生 `Cmd + C` 完全一致，兼容主流浏览器附件上传。
* **无污染临时输出**：复用本机已安装的 Chrome / Edge / Brave / Arc 执行无头打印，成品保留原文件名输出到系统临时目录（`/tmp/ctxpack/<stem>.pdf`），不污染工作仓库。

---

## 三、安装与使用

### 运行环境

* macOS
* Python 3.12+ 与 `uv`
* 本机已安装任意 Chromium 内核浏览器（Chrome / Edge / Brave / Arc）

### 本地开发与全局安装

```bash
# 1. 安装依赖并同步本地开发环境
uv sync

# 2. 以可编辑模式安装为系统全局命令 `ctx`
uv tool install -e .
```

> **开发备忘（`uv` 机制）**
>
> * 修改 `src/ctxpack/` 下的 `.py` 代码后**实时生效**，无需重装。
> * 当使用 `uv add <包名>` 新增第三方依赖或修改 `pyproject.toml` 后，顺手再执行一次 `uv tool install -e .` 即可刷新全局工具的独立环境。

### 常用命令

```bash
# 默认智能模式：无本地图复制纯文本，有本地图自动编成 PDF 写入剪贴板
ctx report.md

# 强制输出格式
ctx report.md --pdf     # 强制渲染为 PDF 文件并写入剪贴板
ctx report.md --text    # 强制仅复制纯文本（忽略本地图片）

# 打包后顺便预览或定位文件
ctx report.md -o        # 写入剪贴板，并用系统默认应用打开预览
ctx report.md -r        # 写入剪贴板，并在 Finder 中高亮定位文件
```

---

## 四、后续演进路线（Roadmap）

后续按日常使用中的真实摩擦频率，逐步往三个预留插槽里补积木：

### 1. 输入与内容增强（`adapters/`）

- [ ] **本地引用文件自动内联**：识别 Markdown 中的本地数据链接（如 `.csv`、`.json`、`.log`、`.py`），自动读取并以附录代码块拼接进上下文（大 CSV 自动抽样为“表头 + 总行数 + 前后样本”骨架）。
- [ ] **Obsidian 双链图片语法支持**：兼容 `![[image.png]]` 引用格式。
- [ ] **CSV / JSON 独立适配器**：支持 `ctx data.csv` 直接输出紧凑的字段骨架与样本。
- [ ] **Git 案发现场打包**：支持 `ctx diff` 将当前 `git diff` + 涉及的完整文件合并打包。
- [ ] **多图连拼适配器**：将多张截图拼成带编号（1、2、3）的单张紧凑图写入剪贴板。

### 2. 通用中间件（`middlewares/`）

- [ ] **自动隐私脱敏**：输出前通过正则规则自动遮蔽 API Key、Token、内网 IP 与敏感路径。
- [ ] **Token 预算估算**：在终端直接反馈预估 Token 数及超长提示。
- [ ] **Prompt 模板与 XML 封装**：通过 `--mode review` 等参数自动包裹常用审查指令与结构化标签。
- [ ] **历史快照复用**：缓存最近几次打包结果，方便跨多个网页 AI 横评时一键重新装入剪贴板。

### 3. 输出体验打磨（`outputs/`）

- [ ] **PDF 防断页排版优化**：增加 `pre, table, img { break-inside: avoid; }` 或长卷单页模式，避免图表与代码跨页截断。
- [ ] **多文件原样粘贴模式（`--files`）**：直接复用 `clipboard.py` 已预留的 `copy_files()`，将原 `.md` 与所有本地图作为多附件一次性塞进剪贴板。
- [ ] **Mermaid 流程图渲染**：转 PDF 时自动将文档内的 Mermaid 代码块渲染为矢量图。

## 总体链路
```
终端输入: ctx 39.md [--pdf | --text] [-o] [-r]
   │
   ▼
[1. 入口路由] cli.py
   ├── 校验文件存在，按后缀名查 ADAPTERS 字典分发
   ▼
[2. 输入适配器] adapters/markdown.py :: load_markdown()
   ├── 读取 .md 原始文本
   ├── 正则提取 ![]() 与 <img> 路径，严格基于 md_path.parent 解析绝对路径
   ├── 区分「已找到的本地图」与「缺失路径」
   └── 产出统一数据包 ──► ContextPayload(content, has_local_media, media_paths, metadata)
   │
   ▼
[3. 中间件管道] pipeline.py :: run_pipeline()
   └── 依次执行 MIDDLEWARES 列表中的转换函数（当前为空列表，原样透传）
   │
   ▼
[4. 输出分流与交付] cli.py + outputs/
   ├── 打印 missing_media 警告（若有）
   ├── 分支 A（含本地图 或 指定 --pdf）：
   │     ├── outputs/pdf.py :: render_pdf()
   │     │     └── MD转HTML ─► 本地图片转Base64内嵌 ─► 无头Chrome打印 ─► /tmp/ctxpack/39.pdf
   │     └── outputs/clipboard.py :: copy_file()
   │           └── JXA 调用 macOS 原生 NSPasteboard 写入 public.file-url
   └── 分支 B（无本地图 或 指定 --text）：
         └── outputs/clipboard.py :: copy_text()
               └── 调 pbcopy 写入纯文本 UTF-8
   │
   ▼
[5. 后置动作] cli.py
   ├── 若带 -o：subprocess 调用 open <output_file>（系统默认应用预览）
   └── 若带 -r：subprocess 调用 open -R <output_file>（Finder 高亮定位）

```