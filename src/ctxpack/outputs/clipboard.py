import subprocess
from pathlib import Path


def copy_text(text: str) -> None:
    subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)


def copy_file(file_path: Path) -> None:
    # 通过 argv 传入路径，避免路径含空格或特殊引号时破坏 AppleScript
    script = "on run argv\nset the clipboard to (POSIX file (item 1 of argv))\nend run"
    subprocess.run(["osascript", "-e", script, str(file_path.resolve())], check=True)