from pathlib import Path
import subprocess

import pytest

from ctxpack import cli, repomix
from ctxpack.outputs import artifacts, files_output, text_output


def test_run_repomix_defaults_to_markdown_temp_file_and_forwards_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repomix.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setattr(repomix.shutil, "which", lambda name: "/opt/homebrew/bin/repomix" if name == "repomix" else None)

    project_dir = tmp_path / "my-repo"
    project_dir.mkdir()

    seen_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], capture_output: bool, text: bool):
        seen_cmds.append(cmd)
        out_idx = cmd.index("--output") + 1
        out_path = Path(cmd[out_idx])
        out_path.write_text("# Repomix Output\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(repomix.subprocess, "run", fake_run)

    out_path, is_temp, stdout_text = repomix.run_repomix(
        [str(project_dir), "--compress", "--include", "src/**"]
    )
    assert is_temp is True
    assert stdout_text == ""
    assert out_path.name == "my-repo-repomix.md"
    assert out_path.is_file()
    assert len(seen_cmds) == 1
    cmd = seen_cmds[0]
    assert cmd[0] == "/opt/homebrew/bin/repomix"
    assert str(project_dir) in cmd
    assert "--compress" in cmd
    assert "--include" in cmd
    assert "src/**" in cmd
    assert "--style" in cmd and cmd[cmd.index("--style") + 1] == "markdown"
    assert "--quiet" in cmd


def test_run_repomix_normalizes_md_style_and_respects_xml_or_custom_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(repomix.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setattr(repomix.shutil, "which", lambda _name: "/usr/local/bin/repomix")

    seen_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], capture_output: bool, text: bool):
        seen_cmds.append(cmd)
        out_idx = cmd.index("--output") + 1
        Path(cmd[out_idx]).write_text("<repomix/>\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(repomix.subprocess, "run", fake_run)

    out_md, is_temp_md, _ = repomix.run_repomix(["--style", "md"])
    assert is_temp_md is True
    assert out_md.suffix == ".md"
    assert seen_cmds[-1][seen_cmds[-1].index("--style") + 1] == "markdown"

    custom_xml = tmp_path / "custom" / "arch.xml"
    out_xml, is_temp_xml, _ = repomix.run_repomix(["--style", "xml", "--output", str(custom_xml)])
    assert is_temp_xml is False
    assert out_xml == custom_xml.resolve()
    assert out_xml.is_file()


def test_run_repomix_error_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repomix.shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="未找到 repomix 命令"):
        repomix.run_repomix([])

    monkeypatch.setattr(repomix.shutil, "which", lambda _name: "/usr/local/bin/repomix")
    with pytest.raises(RuntimeError, match="--stdout 与 ctx repomix"):
        repomix.run_repomix(["--stdout"])
    with pytest.raises(RuntimeError, match="--output - 与 ctx repomix"):
        repomix.run_repomix(["--output", "-"])

    monkeypatch.setattr(
        repomix.subprocess,
        "run",
        lambda cmd, capture_output, text: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="bad flag"),
    )
    with pytest.raises(RuntimeError, match="repomix 执行失败：bad flag"):
        repomix.run_repomix([])


def test_cli_repomix_copies_file_by_default_and_supports_text_and_redact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(repomix.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    monkeypatch.setattr(repomix.shutil, "which", lambda _name: "/opt/homebrew/bin/repomix")

    repo = tmp_path / "demo-proj"
    repo.mkdir()

    def fake_run(cmd: list[str], capture_output: bool, text: bool):
        out_path = Path(cmd[cmd.index("--output") + 1])
        out_path.write_text(
            "# File Summary\n\nSee [bad](./missing.md) and ![x](./missing.png)\n"
            "token=sk-secretkey1234567890abcdef\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(repomix.subprocess, "run", fake_run)

    copied_batches: list[list[Path]] = []
    copied_texts: list[str] = []
    monkeypatch.setattr(files_output, "copy_files", lambda paths: copied_batches.append(list(paths)))
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)

    # 默认复制生成的 .md 文件本身，不误扫描正文中的相对链接
    cli.main(["repomix", str(repo), "--compress"])
    captured = capsys.readouterr()
    assert captured.err == ""
    assert len(copied_batches) == 1
    assert len(copied_batches[0]) == 1
    assert copied_batches[0][0].name == "demo-proj-repomix.md"
    assert "[多文件]：demo-proj-repomix.md" in captured.out
    assert "临时文件位置：" in captured.out
    assert copied_texts == []

    # --redact 时落盘脱敏副本并复制脱敏后文件
    copied_batches.clear()
    cli.main(["--repomix", str(repo), "--redact"])
    captured = capsys.readouterr()
    assert len(copied_batches) == 1
    redacted_file = copied_batches[0][0]
    content = redacted_file.read_text(encoding="utf-8")
    assert "sk-secretkey1234567890abcdef" not in content
    assert "[REDACTED_API_KEY]" in content
    assert "已脱敏" in captured.out

    # --text 覆盖为复制纯文本
    copied_batches.clear()
    cli.main(["repomix", str(repo), "--text"])
    captured = capsys.readouterr()
    assert copied_batches == []
    assert len(copied_texts) == 1
    assert "# File Summary" in copied_texts[0]
    assert "[纯文本]：demo-proj-repomix.md" in captured.out


def test_cli_repomix_conflict_and_normal_unknown_args(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    md = tmp_path / "doc.md"
    md.write_text("hi", encoding="utf-8")

    with pytest.raises(SystemExit) as exc_unknown:
        cli.main([str(md), "--compress"])
    assert exc_unknown.value.code == 2
    assert "unrecognized arguments: --compress" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc_conflict:
        cli.main(["repomix", "--tab"])
    assert exc_conflict.value.code == 2
    assert "--repomix 不能与 --tab 同时使用" in capsys.readouterr().err
