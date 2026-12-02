import argparse
from collections.abc import Sequence
import subprocess
import sys
from pathlib import Path

from ctxpack.adapters import get_adapter, supported_extensions
from ctxpack.adapters.html_adapter import parse_html_to_bundle
from ctxpack.adapters.plain_adapter import PlainAdapter
from ctxpack.ingest import BROWSER_SPECS, fetch_active_tab, fetch_url, is_http_url
from ctxpack.middlewares import (
    make_embed_data_middleware,
    make_expand_docs_middleware,
    make_redact_middleware,
    make_stats_middleware,
)
from ctxpack.models import ContextBudget, ContextBundle, DetailLevel, OutputMode
from ctxpack.outputs import get_output_strategy
from ctxpack.outputs.preview import open_preview_canvas
from ctxpack.pipeline import run_pipeline
from ctxpack.protocols import Middleware, RunConfig
from ctxpack.repomix import run_repomix


def _build_middlewares(config: RunConfig) -> list[Middleware]:
    """按固定顺序组装 Phase 2 -> Phase 3 -> Phase 4a 中间件链。"""
    return [
        make_expand_docs_middleware(config),
        make_embed_data_middleware(config),
        make_redact_middleware(config),
        make_stats_middleware(),
    ]


def _load_initial_bundle(
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    config: RunConfig,
    *,
    use_repomix: bool = False,
    repomix_args: Sequence[str] = (),
) -> ContextBundle:
    use_tab = args.tab or (not args.repomix and args.target == "tab" and not Path("tab").exists())
    if use_repomix:
        if use_tab:
            parser.error("--repomix 不能与 --tab 同时使用")
        try:
            output_path, is_temp, stdout_text = run_repomix(repomix_args)
        except RuntimeError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            sys.exit(1)
        if stdout_text:
            print(stdout_text)
        bundle = PlainAdapter().load(output_path)
        bundle.metadata["repomix_temp_path"] = output_path if is_temp else None
        return bundle

    if use_tab:
        if args.tab and args.target is not None:
            parser.error("--tab 不能与目标文件路径或 URL 同时使用")
        try:
            web_doc = fetch_active_tab(browser=args.browser)
        except RuntimeError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            sys.exit(1)
        bundle = parse_html_to_bundle(
            web_doc.html,
            title_fallback=web_doc.title or "tab",
            base_url=web_doc.base_url or None,
            selector=config.html_selector,
            raw_html=config.raw_html or web_doc.is_selection,
        )
        bundle.warnings.extend(web_doc.warnings)
        return bundle

    if args.target is None:
        parser.error("请提供目标文件路径、URL，或使用 --tab / repomix")

    target_str: str = args.target
    if is_http_url(target_str):
        try:
            web_doc = fetch_url(target_str, use_js=args.js)
        except RuntimeError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            sys.exit(1)
        return parse_html_to_bundle(
            web_doc.html,
            title_fallback=web_doc.title or "webpage",
            base_url=web_doc.base_url or target_str,
            selector=config.html_selector,
            raw_html=config.raw_html,
        )

    target = Path(target_str)
    if not target.is_file() and "#" in target_str:
        base_part, frag_part = target_str.split("#", 1)
        candidate = Path(base_part)
        if candidate.is_file() and candidate.suffix.lower() == ".xlsx":
            target = candidate
            if not config.sheet and frag_part.strip():
                config = RunConfig(
                    output_mode=config.output_mode,
                    max_doc_depth=config.max_doc_depth,
                    embed_data=config.embed_data,
                    detail=config.detail,
                    budget=config.budget,
                    enable_redact=config.enable_redact,
                    as_plain=config.as_plain,
                    html_selector=config.html_selector,
                    raw_html=config.raw_html,
                    sheet=frag_part.strip(),
                )

    if not target.exists():
        print(f"错误：找不到文件或目录 {target}", file=sys.stderr)
        sys.exit(1)

    adapter = get_adapter(target, config)
    if adapter is None:
        supported = ", ".join(supported_extensions())
        print(f"错误：暂不支持 {target.suffix} 格式（当前支持：{supported}，以及本地目录）", file=sys.stderr)
        sys.exit(1)

    try:
        return adapter.load(target)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        sys.exit(1)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="ctx",
        description="将本地上下文或当前网页快速打包进剪贴板，直接 Cmd+V 喂给 AI。",
    )
    parser.add_argument("target", nargs="?", type=str, default=None, help="目标文件路径、http(s) URL、tab 或 repomix")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--pdf", action="store_true", help="强制渲染为 PDF 文件并复制")
    mode.add_argument("--text", action="store_true", help="强制复制纯文本（忽略本地图片）")
    mode.add_argument("--files", action="store_true", help="将文档及关联本地图片作为多文件附件复制")

    parser.add_argument(
        "--tab",
        action="store_true",
        help="从当前活跃浏览器标签页抓取渲染后页面（若已划选内容则仅抓取选区）",
    )
    parser.add_argument(
        "--repomix",
        action="store_true",
        help="调用 repomix 打包目录为 Markdown（默认复制生成的文件；多余参数会透传给 repomix）",
    )
    parser.add_argument(
        "--browser",
        choices=tuple(BROWSER_SPECS.keys()),
        default=None,
        help="配合 --tab 指定浏览器（默认自动检测当前/运行中浏览器）",
    )
    parser.add_argument(
        "--js",
        action="store_true",
        help="抓取 URL 时强制使用无头 Chromium 渲染 JS（适用于 SPA 页面）",
    )

    parser.add_argument(
        "-d",
        "--depth",
        type=int,
        default=0,
        help="递归展开引用 Markdown 文档的最大深度（默认 0：仅展开显式嵌入）",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=60_000,
        help="附录（子文档与数据投影）共享的字符总预算（默认 60000）",
    )
    parser.add_argument(
        "--detail",
        choices=("auto", "full", "compact", "schema"),
        default="auto",
        help="数据投影详细程度（默认 auto）",
    )
    parser.add_argument(
        "--no-embed-data",
        action="store_true",
        help="关闭自动内联引用的数据文件",
    )
    parser.add_argument(
        "--redact",
        action="store_true",
        help="启用隐私脱敏（自动遮蔽密钥、内网 IP 与本机用户目录）",
    )
    parser.add_argument(
        "--as-plain",
        action="store_true",
        help="强制按纯文本源码读取（跳过 Markdown/HTML 专用解析）",
    )
    parser.add_argument(
        "--selector",
        type=str,
        default=None,
        help="仅针对 HTML/网页：用 CSS 选择器精准抽取正文节点（跳过 Readability）",
    )
    parser.add_argument(
        "--raw-html",
        action="store_true",
        help="仅针对 HTML/网页：跳过 Readability 自动提纯，保留全部主体标签清洗",
    )
    parser.add_argument(
        "--sheet",
        type=str,
        default=None,
        help="仅针对 .xlsx：指定 Sheet 名或 1-based 序号（支持逗号多选，如 '汇总,明细' 或 '1,3'）",
    )
    parser.add_argument(
        "--gitignore",
        action="store_true",
        help="打包目录时遵循 .gitignore（默认不遵循，仅过滤 .git/.DS_Store/__pycache__ 等无信息噪音）",
    )
    parser.add_argument(
        "--include",
        type=str,
        default=None,
        help="打包目录时仅包含匹配的通配符（逗号分隔，如 '*.csv,*.py'）",
    )
    parser.add_argument(
        "--exclude",
        type=str,
        default=None,
        help="打包目录时额外排除的通配符（逗号分隔，如 '*.log,tmp/*'）",
    )

    parser.add_argument("-p", "--preview", action="store_true", help="打开交互式全屏/大窗画布预览（支持原始表格对齐与紧凑压缩切换）")
    parser.add_argument("-o", "--open", action="store_true", help="打包后用默认应用打开预览")
    parser.add_argument("-r", "--reveal", action="store_true", help="打包后在 Finder 中高亮定位文件")
    args, unknown_args = parser.parse_known_args(argv)

    use_repomix = args.repomix or (args.target == "repomix" and not Path("repomix").exists())
    if not use_repomix and unknown_args:
        parser.error(f"unrecognized arguments: {' '.join(unknown_args)}")

    repomix_args = (
        [args.target, *unknown_args]
        if args.repomix and args.target is not None
        else list(unknown_args)
    )

    output_mode: OutputMode = (
        "pdf"
        if args.pdf
        else (
            "text"
            if args.text
            else ("files" if args.files or use_repomix else "auto")
        )
    )
    detail: DetailLevel = args.detail
    include_globs = tuple(p.strip() for p in (args.include or "").split(",") if p.strip())
    exclude_globs = tuple(p.strip() for p in (args.exclude or "").split(",") if p.strip())
    config = RunConfig(
        output_mode=output_mode,
        max_doc_depth=max(0, args.depth),
        embed_data=not args.no_embed_data,
        detail=detail,
        budget=ContextBudget(max_appendix_chars=max(0, args.budget)),
        enable_redact=args.redact,
        as_plain=args.as_plain,
        html_selector=args.selector,
        raw_html=args.raw_html,
        sheet=args.sheet,
        respect_gitignore=args.gitignore,
        include_globs=include_globs,
        exclude_globs=exclude_globs,
    )

    initial_bundle = _load_initial_bundle(
        args,
        parser,
        config,
        use_repomix=use_repomix,
        repomix_args=repomix_args,
    )
    bundle = run_pipeline(initial_bundle, _build_middlewares(config))
    for warning in bundle.warnings:
        print(f"警告：{warning}", file=sys.stderr)

    delivery = get_output_strategy(config.output_mode, bundle).deliver(bundle)
    print(delivery.summary)
    if (
        config.output_mode == "files"
        and bundle.metadata.get("repomix_temp_path") is not None
        and "临时文件位置" not in delivery.summary
        and delivery.preview_target is not None
    ):
        print(f"临时文件位置：{delivery.preview_target}")

    stats = bundle.metadata.get("stats") or {}
    if stats:
        unit_count = stats.get("unit_count", len(bundle.units))
        est_tokens = stats.get("estimated_tokens", 0)
        extra = f" | 单元数：{unit_count}" if unit_count > 1 else ""
        redacted = bundle.metadata.get("redacted_count", 0)
        redact_info = f" | 已脱敏 {redacted} 处" if redacted else ""
        print(f"上下文统计：约 {est_tokens:,} tokens{extra}{redact_info}")

    if args.preview:
        preview_path = open_preview_canvas(bundle)
        print(f"预览画布：{preview_path}")

    if delivery.preview_target is not None:
        if args.open:
            subprocess.run(["open", str(delivery.preview_target)], check=False)
        if args.reveal:
            subprocess.run(["open", "-R", str(delivery.preview_target)], check=False)


if __name__ == "__main__":
    main()
