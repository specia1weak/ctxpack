import ast
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ctxpack import cli
from ctxpack.adapters import MarkdownAdapter, ParquetAdapter, get_adapter
from ctxpack.middlewares import make_embed_data_middleware
from ctxpack.outputs import text_output
from ctxpack.projectors import ParquetProjector, get_projector, parquet_projector
from ctxpack.protocols import RunConfig
from ctxpack.resources import classify_resource


def _make_parquet(path: Path, *, num_rows: int = 120, row_group_size: int = 40) -> Path:
    table = pa.table(
        {
            "id": list(range(1, num_rows + 1)),
            "score": [i * 0.5 for i in range(1, num_rows + 1)],
            "note": [
                "sk-secretkey1234567890abcd" if i == 1 else f"row_{i}"
                for i in range(1, num_rows + 1)
            ],
        }
    )
    pq.write_table(table, path, row_group_size=row_group_size)
    return path


def test_parquet_dependency_boundary_and_registries(tmp_path: Path) -> None:
    source = Path(parquet_projector.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert not any(bad in mod for mod in imported for bad in ("adapters", "middlewares", "outputs"))

    pq_path = tmp_path / "events.parquet"
    assert classify_resource(pq_path) == "data"
    assert isinstance(get_projector(pq_path), ParquetProjector)
    assert isinstance(get_adapter(pq_path), ParquetAdapter)


def test_parquet_projector_l0_l1_l2_l3_and_empty(tmp_path: Path) -> None:
    proj = ParquetProjector()

    small = _make_parquet(tmp_path / "small.parquet", num_rows=5, row_group_size=5)
    r0 = proj.project(small, budget_chars=5_000)
    assert r0.fidelity == "L0"
    assert r0.truncated is False
    assert "1,0.5,sk-secretkey1234567890abcd" in r0.body

    big = _make_parquet(tmp_path / "big.parquet", num_rows=150, row_group_size=50)
    r1 = proj.project(big, budget_chars=1_200)
    assert r1.fidelity == "L1"
    assert r1.truncated is True
    assert "L1 Parquet 抽样" in r1.summary_note
    assert "row_150" in r1.body
    assert "不可用于精确加总" in r1.summary_note

    r2 = proj.project(big, budget_chars=5_000, detail="schema")
    assert r2.fidelity == "L2"
    assert "| id | int64 |" in r2.body
    assert "| score | double |" in r2.body

    r3 = proj.project(big, budget_chars=100)
    assert r3.fidelity == "L3"

    empty_pq = tmp_path / "empty.parquet"
    pq.write_table(pa.table({"a": pa.array([], type=pa.int64())}), empty_pq)
    r_empty = proj.project(empty_pq, budget_chars=1_000)
    assert r_empty.fidelity == "L0"
    assert r_empty.body == "a"


def test_parquet_markdown_embed_and_cli_redact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pq_path = _make_parquet(tmp_path / "metrics.parquet", num_rows=10, row_group_size=10)
    md = tmp_path / "report.md"
    md.write_text("# Report\n\n[pq](./metrics.parquet)\n", encoding="utf-8")

    bundle = make_embed_data_middleware(RunConfig())(MarkdownAdapter().load(md))
    assert len(bundle.units) == 2
    assert bundle.units[1].code_lang == "csv"
    assert "sk-secretkey1234567890abcd" in bundle.units[1].content

    copied_texts: list[str] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)
    cli.main([str(pq_path), "--redact"])
    assert "[REDACTED_API_KEY]" in copied_texts[-1]
    assert "sk-secretkey1234567890abcd" not in copied_texts[-1]
