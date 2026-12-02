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