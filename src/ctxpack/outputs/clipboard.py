from collections.abc import Sequence
import subprocess
from pathlib import Path

_JXA_COPY_FILES_SCRIPT = """
ObjC.import("AppKit");
ObjC.import("Foundation");

function run(argv) {
  const pb = $.NSPasteboard.generalPasteboard;
  pb.clearContents;
  const urls = $.NSMutableArray.alloc.init;
  for (let i = 0; i < argv.length; i++) {
    urls.addObject($.NSURL.fileURLWithPath(argv[i]));
  }
  if (!pb.writeObjects(urls)) {
    throw new Error("NSPasteboard.writeObjects failed");
  }
}
""".strip()


def copy_text(text: str) -> None:
    subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)


def copy_files(file_paths: Sequence[Path]) -> None:
    """通过 JXA 调用 macOS 原生 NSPasteboard 写入单文件或多文件 NSURL。"""
    resolved = [str(Path(p).resolve()) for p in file_paths]
    if not resolved:
        raise ValueError("copy_files 至少需要传入一个文件路径。")

    subprocess.run(
        ["osascript", "-l", "JavaScript", "-e", _JXA_COPY_FILES_SCRIPT, *resolved],
        check=True,
    )


def copy_file(file_path: Path) -> None:
    copy_files([file_path])
