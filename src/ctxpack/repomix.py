from collections.abc import Sequence
import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

STYLE_SUFFIXES: dict[str, str] = {
    "markdown": ".md",
    "xml": ".xml",
    "json": ".json",
    "plain": ".txt",
}

_VALUE_FLAGS = frozenset({
    "-o",
    "--output",
    "--style",
    "--output-file-path-style",
    "--top-files-len",
    "--header-text",
    "--instruction-file-path",
    "--split-output",
    "--include-logs-count",
    "--include",
    "-i",
    "--ignore",
    "--remote",
    "--remote-branch",
    "-c",
    "--config",
    "--token-count-encoding",
    "--token-budget",
    "--skill-project-name",
    "--skill-output",
})

_OPTIONAL_INT_FLAGS = frozenset({"--token-count-tree"})
_VERBOSE_FLAGS = frozenset({"--verbose", "--token-count-tree"})


def _normalize_repomix_args(extra_args: Sequence[str]) -> tuple[list[str], str, Path | None, str, str, bool]:
    """
    解析透传给 repomix 的参数，提取风格、自定义输出路径、作用域名称与交互标志。
    返回：(规范化后的参数列表, style, custom_output, project_name, scope_seed, show_stdout)
    """
    normalized: list[str] = []
    style: str | None = None
    custom_output: Path | None = None
    remote_target: str | None = None
    positional_targets: list[str] = []
    show_stdout = False

    i = 0
    args_list = list(extra_args)
    while i < len(args_list):
        arg = args_list[i]

        if arg == "--stdout":
            raise RuntimeError("--stdout 与 ctx repomix 文件打包冲突；如需复制文本请使用 --text")

        if arg in ("-o", "--output"):
            if i + 1 >= len(args_list):
                raise RuntimeError(f"{arg} 缺少输出文件路径参数")
            val = args_list[i + 1]
            if val == "-":
                raise RuntimeError("--output - 与 ctx repomix 文件打包冲突；如需复制文本请使用 --text")
            custom_output = Path(val)
            normalized.extend([arg, val])
            i += 2
            continue

        if arg.startswith("--output="):
            val = arg.split("=", 1)[1]
            if val == "-":
                raise RuntimeError("--output=- 与 ctx repomix 文件打包冲突；如需复制文本请使用 --text")
            custom_output = Path(val)
            normalized.append(arg)
            i += 1
            continue

        if arg == "--style":
            if i + 1 >= len(args_list):
                raise RuntimeError("--style 缺少格式参数（markdown / xml / json / plain）")
            raw_style = args_list[i + 1].lower()
            style = "markdown" if raw_style == "md" else raw_style
            normalized.extend(["--style", style])
            i += 2
            continue

        if arg.startswith("--style="):
            raw_style = arg.split("=", 1)[1].lower()
            style = "markdown" if raw_style == "md" else raw_style
            normalized.append(f"--style={style}")
            i += 1
            continue

        if arg == "--remote" and i + 1 < len(args_list):
            remote_target = args_list[i + 1]
            normalized.extend([arg, remote_target])
            i += 2
            continue

        if arg.startswith("--remote="):
            remote_target = arg.split("=", 1)[1]
            normalized.append(arg)
            i += 1
            continue

        if arg in _VERBOSE_FLAGS or arg.startswith("--token-count-tree="):
            show_stdout = True
            normalized.append(arg)
            if arg in _OPTIONAL_INT_FLAGS and i + 1 < len(args_list) and args_list[i + 1].isdigit():
                normalized.append(args_list[i + 1])
                i += 2
                continue
            i += 1
            continue

        if arg in _VALUE_FLAGS:
            normalized.append(arg)
            if i + 1 < len(args_list):
                normalized.append(args_list[i + 1])
                i += 2
            else:
                i += 1
            continue

        if not arg.startswith("-"):
            positional_targets.append(arg)

        normalized.append(arg)
        i += 1

    eff_style = style or "markdown"
    if style is None:
        normalized.extend(["--style", eff_style])

    if positional_targets:
        resolved_targets = [Path(p).resolve() for p in positional_targets]
        project_name = resolved_targets[0].name or "repo"
        scope_seed = "\0".join(str(p) for p in resolved_targets)
    elif remote_target:
        cleaned = remote_target.rstrip("/").removesuffix(".git")
        project_name = cleaned.split("/")[-1] or "remote-repo"
        scope_seed = f"remote:{remote_target}"
    else:
        cwd = Path.cwd().resolve()
        project_name = cwd.name or "repo"
        scope_seed = str(cwd)

    return normalized, eff_style, custom_output, project_name, scope_seed, show_stdout


def _resolve_repomix_output_path(project_name: str, scope_seed: str, suffix: str) -> Path:
    """为 repomix 生成隔离临时文件路径（<tempdir>/ctxpack/<hash>/<project>-repomix<suffix>）。"""
    scope_id = hashlib.sha256(f"repomix:{scope_seed}:{suffix}".encode("utf-8")).hexdigest()[:8]
    safe_name = re.sub(r'[\\/:*?"<>|]+', "_", project_name).strip() or "repo"
    out_dir = Path(tempfile.gettempdir()) / "ctxpack" / scope_id
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / f"{safe_name}-repomix{suffix}"


def run_repomix(extra_args: Sequence[str] = ()) -> tuple[Path, bool, str]:
    """
    调用系统 repomix 打包代码库到目标文件（默认 Markdown 到隔离临时目录）。
    返回：(输出文件路径, 是否为临时产物, stdout 文本)
    """
    repomix_bin = shutil.which("repomix")
    if not repomix_bin:
        raise RuntimeError(
            "未找到 repomix 命令，请先安装（例如：brew install repomix 或 npm install -g repomix）"
        )

    normalized, style, custom_output, project_name, scope_seed, show_stdout = _normalize_repomix_args(
        extra_args
    )
    suffix = STYLE_SUFFIXES.get(style, ".md")
    is_temp = custom_output is None

    if custom_output is not None:
        output_path = custom_output.resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        output_path = _resolve_repomix_output_path(project_name, scope_seed, suffix)
        if output_path.exists():
            output_path.unlink()
        normalized.extend(["--output", str(output_path)])

    if not show_stdout and "--quiet" not in normalized:
        normalized.append("--quiet")

    cmd = [repomix_bin, *normalized]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or f"退出码 {res.returncode}"
        raise RuntimeError(f"repomix 执行失败：{detail}")

    if not output_path.is_file():
        raise RuntimeError(f"repomix 执行完成，但未生成预期的输出文件：{output_path}")

    stdout_text = res.stdout.strip() if show_stdout else ""
    return output_path, is_temp, stdout_text
