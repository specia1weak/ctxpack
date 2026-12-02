from pathlib import Path
import subprocess

import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ctxpack import cli
from ctxpack.adapters import DirectoryAdapter, get_adapter
from ctxpack.outputs import text_output
from ctxpack.protocols import RunConfig


def _build_mixed_workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "mod.cpython-312.pyc").write_bytes(b"\x00\x01")
    (root / ".DS_Store").write_bytes(b"\x00")
    (root / ".gitignore").write_text("runs/\n*.csv\n", encoding="utf-8")

    (root / "README.md").write_text("# Exp\n\nSummary notes.\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "eval.py").write_text("API_KEY = 'sk-secretkey1234567890abcd'\n", encoding="utf-8")

    runs = root / "runs"
    runs.mkdir()
    (runs / "metrics.csv").write_text("step,loss\n1,0.5\n2,0.3\n", encoding="utf-8")
    (runs / "curve.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (runs / "blob.bin").write_bytes(b"\xff\xfe\x00")

    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sheet1"
    ws.append(["k", "v"])
    ws.append(["acc", 0.91])
    wb.save(runs / "summary.xlsx")
    wb.close()

    pq.write_table(pa.table({"x": [1, 2], "y": [3, 4]}), runs / "preds.parquet")
    return root


def test_directory_adapter_ignores_noise_not_gitignore_by_default(tmp_path: Path) -> None:
    ws = _build_mixed_workspace(tmp_path / "exp")
    adapter = get_adapter(ws, RunConfig())
    assert isinstance(adapter, DirectoryAdapter)

    bundle = adapter.load(ws)
    assert bundle.metadata["adapter"] == "directory"
    assert bundle.primary is not None
    assert bundle.primary.relative_path == "."

    # 默认不走 .gitignore，runs/metrics.csv 与 runs/curve.png 均应被纳入；.git / __pycache__ / .DS_Store 被忽略
    tree_content = bundle.primary.content
    assert "runs/" in tree_content
    assert "metrics.csv" in tree_content
    assert "summary.xlsx" in tree_content
    assert "preds.parquet" in tree_content
    assert "blob.bin  [二进制未展开" in tree_content
    assert ".DS_Store" not in tree_content
    assert "HEAD" not in tree_content
    assert "cpython-312" not in tree_content
    assert len(bundle.all_local_media) == 1
    assert bundle.all_local_media[0].name == "curve.png"


def test_directory_adapter_respects_include_exclude_and_opt_in_gitignore(
    tmp_path: Path,
) -> None:
    ws = _build_mixed_workspace(tmp_path / "exp")

    # --include / --exclude 精准过滤
    filtered = DirectoryAdapter(
        RunConfig(include_globs=("*.csv", "*.py"), exclude_globs=("src/*",))
    ).load(ws)
    assert filtered.primary is not None
    assert "metrics.csv" in filtered.primary.content
    assert "eval.py" not in filtered.primary.content

    # --gitignore 显式开启
    subprocess.run(["git", "-C", str(ws), "init", "-q"], check=True)
    gi_bundle = DirectoryAdapter(RunConfig(respect_gitignore=True)).load(ws)
    assert gi_bundle.primary is not None
    assert "metrics.csv" not in gi_bundle.primary.content
    assert "eval.py" in gi_bundle.primary.content


def test_cli_directory_runs_full_pipeline_and_redacts_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = _build_mixed_workspace(tmp_path / "exp")

    copied_texts: list[str] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)

    cli.main([str(ws), "--text", "--redact"])
    out = capsys.readouterr().out

    assert len(copied_texts) == 1
    text = copied_texts[0]
    assert "# 目录打包：exp" in text
    assert "## 附录（引用文档）：README.md" in text
    assert "### runs/metrics.csv" in text
    assert "### runs/summary.xlsx" in text
    assert "### runs/preds.parquet" in text
    assert "sk-secretkey1234567890abcd" not in text
    assert "[REDACTED" in text
    assert "已脱敏" in out
