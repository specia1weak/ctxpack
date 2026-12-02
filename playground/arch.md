This file is a merged representation of the entire codebase, combined into a single document by Repomix.

<file_summary>
This section contains a summary of this file.

<purpose>
This file contains a packed representation of the entire repository's contents.
It is designed to be easily consumable by AI systems for analysis, code review,
or other automated processes.
</purpose>

<file_format>
The content is organized as follows:
1. This summary section
2. Repository information
3. Directory structure
4. Repository files (if enabled)
5. Multiple file entries, each consisting of:
  - File path as an attribute
  - Full contents of the file
</file_format>

<usage_guidelines>
- This file should be treated as read-only. Any changes should be made to the
  original repository files, not this packed version.
- When processing this file, use the file path to distinguish
  between different files in the repository.
- Be aware that this file may contain sensitive information. Handle it with
  the same level of security as you would the original repository.
</usage_guidelines>

<notes>
- Some files may have been excluded based on .gitignore rules and Repomix's configuration
- Binary files are not included in this packed representation. Please refer to the Repository Structure section for a complete list of file paths, including binary files
- Files matching patterns in .gitignore are excluded
- Files matching default ignore patterns are excluded
- Files are sorted by Git change count (files with more changes are at the bottom)
</notes>

</file_summary>

<directory_structure>
playground/
  repomix-proj.sh
  test1-csv.sh
  test2-png.sh
src/
  ctxpack/
    adapters/
      __init__.py
      markdown.py
    middlewares/
      __init__.py
    outputs/
      __init__.py
      clipboard.py
      pdf.py
    __init__.py
    cli.py
    pipeline.py
.gitignore
.python-version
pyproject.toml
README.md
</directory_structure>

<files>
This section contains the contents of the repository's files.

<file path="playground/repomix-proj.sh">
#!/usr/bin/env bash
repomix /Users/lxogri/Developer/pyprojects/ctxpack --output ./arch.md
ctx ./arch.md
</file>

<file path="playground/test1-csv.sh">
#! /usr/bin/env bash
ctx /Users/lxogri/Developer/pyprojects/time-budget/@reply/60.md
</file>

<file path="playground/test2-png.sh">
#! /usr/bin/env bash
ctx /Users/lxogri/Developer/pyprojects/time-budget/@reply/39.md -o
</file>

<file path="src/ctxpack/adapters/__init__.py">

</file>

<file path="src/ctxpack/adapters/markdown.py">
import re
from pathlib import Path
from urllib.parse import unquote

from ctxpack.pipeline import ContextPayload

MD_IMG_RE = re.compile(r"!\[[^\]]*\]\((<[^>]+>|[^)]+)\)")
HTML_IMG_RE = re.compile(r'<img\b[^>]*?\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)


def _clean_md_target(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("<") and raw.endswith(">"):
        return raw[1:-1].strip()
    return re.split(r'\s+["\']', raw, maxsplit=1)[0].strip()


def resolve_local_image(target: str, md_path: Path) -> tuple[Path | None, Path | None]:
    if not target or target.startswith(("http://", "https://", "data:")):
        return None, None
    clean = unquote(target.removeprefix("file://"))
    resolved = (md_path.parent / clean).resolve()
    return resolved, (resolved if resolved.is_file() else None)


def load_markdown(path: Path) -> ContextPayload:
    md_path = path.resolve()
    content = md_path.read_text(encoding="utf-8")

    raw_targets = [_clean_md_target(m) for m in MD_IMG_RE.findall(content)]
    raw_targets.extend(HTML_IMG_RE.findall(content))

    media_paths: list[Path] = []
    missing_media: list[tuple[str, Path]] = []
    seen: set[Path] = set()

    for target in raw_targets:
        resolved, valid = resolve_local_image(target, md_path)
        if valid:
            if valid not in seen:
                seen.add(valid)
                media_paths.append(valid)
        elif resolved:
            missing_media.append((target, resolved))

    return ContextPayload(
        source_path=md_path,
        content=content,
        has_local_media=bool(media_paths),
        media_paths=media_paths,
        metadata={"adapter": "markdown", "missing_media": missing_media},
    )
</file>

<file path="src/ctxpack/middlewares/__init__.py">

</file>

<file path="src/ctxpack/outputs/__init__.py">

</file>

<file path="src/ctxpack/outputs/clipboard.py">
import subprocess
from pathlib import Path


def copy_text(text: str) -> None:
    subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)


def copy_file(file_path: Path) -> None:
    # 通过 argv 传入路径，避免路径含空格或特殊引号时破坏 AppleScript
    script = "on run argv\nset the clipboard to (POSIX file (item 1 of argv))\nend run"
    subprocess.run(["osascript", "-e", script, str(file_path.resolve())], check=True)
</file>

<file path="src/ctxpack/outputs/pdf.py">
import base64
import mimetypes
import re
import subprocess
import tempfile
from pathlib import Path

import markdown

from ctxpack.adapters.markdown import resolve_local_image
from ctxpack.pipeline import ContextPayload

CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Arc.app/Contents/MacOS/Arc",
]

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  @page { margin: 10mm; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
    font-size: 13px;
    line-height: 1.55;
    color: #111;
  }
  pre {
    background: #f5f5f5;
    padding: 10px;
    border-radius: 4px;
    white-space: pre-wrap;
    word-break: break-word;
    font-size: 12px;
  }
  code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 12px; }
  th, td { border: 1px solid #ccc; padding: 6px 8px; text-align: left; }
  img { max-width: 100%; height: auto; display: block; margin: 8px 0; }
</style>
</head>
<body>
{body}
</body>
</html>
"""


def _find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    raise RuntimeError("未找到可用的 Chromium 系浏览器（Chrome / Edge / Brave / Arc）。")


def _inline_local_images(html: str, md_path: Path | None) -> str:
    if md_path is None:
        return html

    def replacer(match: re.Match[str]) -> str:
        prefix, src, suffix = match.group(1), match.group(2), match.group(3)
        _, img_path = resolve_local_image(src, md_path)
        if not img_path:
            return match.group(0)
        mime, _ = mimetypes.guess_type(img_path)
        b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
        return f"{prefix}data:{mime or 'image/png'};base64,{b64}{suffix}"

    return re.sub(
        r'(<img\b[^>]*?\bsrc=["\'])([^"\']+)(["\'])',
        replacer,
        html,
        flags=re.IGNORECASE,
    )


def render_pdf(payload: ContextPayload) -> Path:
    body_html = markdown.markdown(
        payload.content,
        extensions=["fenced_code", "tables", "sane_lists"],
    )
    body_html = _inline_local_images(body_html, payload.source_path)
    full_html = HTML_TEMPLATE.replace("{body}", body_html)

    out_dir = Path(tempfile.gettempdir()) / "ctxpack"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = payload.source_path.stem if payload.source_path else "context"
    pdf_path = out_dir / f"{stem}.pdf"

    chrome_bin = _find_chrome()
    with tempfile.TemporaryDirectory() as tmpdir:
        html_path = Path(tmpdir) / "doc.html"
        html_path.write_text(full_html, encoding="utf-8")

        result = subprocess.run(
            [
                chrome_bin,
                "--headless",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--print-to-pdf={pdf_path}",
                html_path.as_uri(),
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not pdf_path.is_file():
            raise RuntimeError(f"PDF 渲染失败：{result.stderr.strip()}")

    return pdf_path
</file>

<file path="src/ctxpack/__init__.py">
def main() -> None:
    print("Hello from ctxpack!")
</file>

<file path="src/ctxpack/cli.py">
import argparse
import subprocess
import sys
from pathlib import Path

from ctxpack.adapters.markdown import load_markdown
from ctxpack.outputs.clipboard import copy_file, copy_text
from ctxpack.outputs.pdf import render_pdf
from ctxpack.pipeline import Middleware, run_pipeline

ADAPTERS = {
    ".md": load_markdown,
    ".markdown": load_markdown,
}

MIDDLEWARES: list[Middleware] = []


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="ctx",
        description="将本地上下文快速打包进剪贴板，直接 Cmd+V 喂给 AI。",
    )
    parser.add_argument("target", type=Path, help="目标文件路径")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--pdf", action="store_true", help="强制渲染为 PDF 文件并复制")
    mode.add_argument("--text", action="store_true", help="强制复制纯文本（忽略本地图片）")

    parser.add_argument("-o", "--open", action="store_true", help="打包后用默认应用打开预览")
    parser.add_argument("-r", "--reveal", action="store_true", help="打包后在 Finder 中高亮定位文件")
    args = parser.parse_args()

    target: Path = args.target
    if not target.is_file():
        print(f"错误：找不到文件 {target}", file=sys.stderr)
        sys.exit(1)

    adapter = ADAPTERS.get(target.suffix.lower())
    if adapter is None:
        supported = ", ".join(ADAPTERS.keys())
        print(f"错误：暂不支持 {target.suffix} 格式（当前支持：{supported}）", file=sys.stderr)
        sys.exit(1)

    payload = run_pipeline(adapter(target), MIDDLEWARES)
    char_count = len(payload.content)

    missing = payload.metadata.get("missing_media") or []
    for raw_target, resolved_path in missing:
        print(f"警告：找不到图片 '{raw_target}' -> 实际查找路径：{resolved_path}", file=sys.stderr)

    use_pdf = args.pdf or (payload.has_local_media and not args.text)
    if use_pdf:
        output_file = render_pdf(payload)
        copy_file(output_file)
        print(
            f"已写入剪贴板 [PDF]：{output_file.name}（含 {len(payload.media_paths)} 张本地图，约 {char_count:,} 字符）"
            f"\n临时文件位置：{output_file}"
        )
    else:
        output_file = target.resolve()
        copy_text(payload.content)
        print(f"已写入剪贴板 [纯文本]：{target.name}（约 {char_count:,} 字符）")

    if args.open:
        subprocess.run(["open", str(output_file)], check=False)
    if args.reveal:
        subprocess.run(["open", "-R", str(output_file)], check=False)


if __name__ == "__main__":
    main()
</file>

<file path="src/ctxpack/pipeline.py">
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ContextPayload:
    source_path: Path | None
    content: str
    has_local_media: bool = False
    media_paths: list[Path] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


Middleware = Callable[[ContextPayload], ContextPayload]


def run_pipeline(
    payload: ContextPayload,
    middlewares: list[Middleware] | None = None,
) -> ContextPayload:
    for mw in middlewares or []:
        payload = mw(payload)
    return payload
</file>

<file path=".gitignore">
# Python-generated files
__pycache__/
*.py[oc]
build/
dist/
wheels/
*.egg-info

# Virtual environments
.venv
</file>

<file path=".python-version">
3.12
</file>

<file path="pyproject.toml">
[project]
name = "ctxpack"
version = "0.1.0"
description = "Add your description here"
readme = "README.md"
authors = [
    { name = "lxogri@macAir", email = "lxogri@foxmail.com" }
]
requires-python = ">=3.12"
dependencies = [
    "markdown>=3.11.4",
]

[project.scripts] # 命令行映射到函数
ctx = "ctxpack.cli:main"

[build-system]
requires = ["uv_build>=0.10.4,<0.11.0"]
build-backend = "uv_build"
</file>

<file path="README.md">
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
</file>

</files>
