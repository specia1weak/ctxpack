from datetime import date, datetime
from pathlib import Path

import openpyxl
import pytest

from ctxpack import cli
from ctxpack.adapters import MarkdownAdapter, XlsxAdapter, get_adapter
from ctxpack.middlewares import make_embed_data_middleware
from ctxpack.outputs import FilesOutput, artifacts, files_output, text_output
from ctxpack.projectors import XlsxProjector, get_projector
from ctxpack.protocols import RunConfig
from ctxpack.resources import classify_resource
from ctxpack.xlsx_engine import resolve_sheet_selection


def _make_workbook(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    assert ws1 is not None
    ws1.title = "汇总"
    ws1.append(["日期", "指标", "数值"])
    ws1.append([date(2026, 12, 1), "DAU", 1200])
    ws1.append([datetime(2026, 12, 2, 10, 30, 0), "留存", 0.42])

    ws2 = wb.create_sheet("订单明细")
    ws2.append(["order_id", "amount", "note"])
    for i in range(1, 121):
        ws2.append([i, i * 10, f"sk-secretkey1234567890abcd_{i}" if i == 1 else f"row_{i}"])

    ws3 = wb.create_sheet("空表")
    ws4 = wb.create_sheet("内部辅助")
    ws4.sheet_state = "hidden"
    ws4.append(["tmp"])
    ws4.append([1])

    wb.save(path)
    wb.close()
    return path


def test_xlsx_resource_classification_and_registries(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "book.xlsx"
    assert classify_resource(xlsx_path) == "data"
    assert classify_resource(tmp_path / "legacy.xls") == "opaque"
    assert isinstance(get_projector(xlsx_path), XlsxProjector)
    assert isinstance(get_adapter(xlsx_path), XlsxAdapter)


def test_resolve_sheet_selection_prefers_name_over_index_and_supports_1based_multiselect() -> None:
    names = ["汇总", "2", "明细"]
    states = {"汇总": "visible", "2": "visible", "明细": "hidden"}

    # 默认只选可见 sheet
    sel_default, notes_default = resolve_sheet_selection(names, states, None)
    assert sel_default == ["汇总", "2"]
    assert notes_default == []

    # 同名 "2" 优先于下标 2
    sel_name, notes_name = resolve_sheet_selection(names, states, "2")
    assert sel_name == ["2"]
    assert notes_name == []

    # 下标多选 1,3（3 为隐藏表也允许显式点名）
    sel_idx, notes_idx = resolve_sheet_selection(names, states, "1,3")
    assert sel_idx == ["汇总", "明细"]
    assert len(notes_idx) == 2
    assert "序号 #1" in notes_idx[0]
    assert "序号 #3" in notes_idx[1]

    # 容错大小写
    sel_case, _ = resolve_sheet_selection(["Summary", "Data"], {}, " summary ")
    assert sel_case == ["Summary"]

    with pytest.raises(ValueError, match=r"可用 Sheet：\[1\] 汇总"):
        resolve_sheet_selection(names, states, "9")


def test_xlsx_projector_secondary_water_filling_schema_stub_and_circuit_breaker(
    tmp_path: Path,
) -> None:
    xlsx_path = _make_workbook(tmp_path / "report.xlsx")
    proj = XlsxProjector()

    # 预算适中时：工作簿目录总览 + 小表(汇总) L0 全量 + 大表(订单明细) L1 抽样，跳过空表和隐藏表
    res = proj.project(xlsx_path, budget_chars=1_600)
    assert res.fidelity == "L1"
    assert "工作簿目录（共 4 个 Sheet）" in res.body
    assert "[1] 汇总(2行×3列)" in res.body
    assert "[2] 订单明细(120行×3列)" in res.body
    assert "[3] 空表(空)" in res.body
    assert "[4] 内部辅助(隐藏已跳过)" in res.body
    assert "2026-12-01,DAU,1200" in res.body
    assert "L1 结构抽样" in res.body
    assert "不可用于精确加总" in res.body

    # --detail schema 输出各表列画像
    res_schema = proj.project(xlsx_path, budget_chars=5_000, detail="schema")
    assert res_schema.fidelity == "L2"
    assert "| order_id | int |" in res_schema.body

    # 预算极低时返回 L3 存根并保留工作簿目录
    res_stub = proj.project(xlsx_path, budget_chars=120)
    assert res_stub.fidelity == "L3"
    assert "工作簿目录" in res_stub.body

    # 体积熔断：只读每张表前 OVERSIZED_ROW_LIMIT 行
    res_cb = proj.project(xlsx_path, budget_chars=5_000, max_scan_bytes=200)
    assert "熔断" in res_cb.summary_note or "熔断" in res_cb.body


def test_markdown_referencing_two_sheets_of_same_xlsx(tmp_path: Path) -> None:
    xlsx_path = _make_workbook(tmp_path / "sales.xlsx")
    md = tmp_path / "note.md"
    md.write_text(
        "# Note\n[表1](./sales.xlsx#汇总)\n[表2](./sales.xlsx#2)\n[坏](./sales.xlsx#不存在)\n",
        encoding="utf-8",
    )

    bundle = make_embed_data_middleware(RunConfig())(MarkdownAdapter().load(md))
    # 两个不同 fragment 的同文件引用都应独立投影
    assert len(bundle.units) == 3
    assert "汇总" in bundle.units[1].title
    assert "2026-12-01,DAU,1200" in bundle.units[1].content
    assert "订单明细" in bundle.units[2].content
    assert any("找不到 Sheet '不存在'" in w for w in bundle.warnings)


def test_cli_xlsx_sheet_fragment_redact_and_files_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    xlsx_path = _make_workbook(tmp_path / "data.xlsx")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))

    copied_texts: list[str] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)

    # 通过 #Sheet 语法和 --redact 脱敏
    cli.main([f"{xlsx_path}#2", "--redact"])
    text = copied_texts[-1]
    assert "订单明细" in text
    assert "sk-secretkey1234567890abcd" not in text
    assert "[REDACTED_API_KEY]" in text

    # --files 模式安全落盘转换后的 .md，而不是把含密钥原 .xlsx 塞进剪贴板
    copied_files: list[list[Path]] = []
    monkeypatch.setattr(files_output, "copy_files", lambda paths: copied_files.append(list(paths)))
    cli.main([str(xlsx_path), "--sheet", "1,2", "--redact", "--files"])
    assert len(copied_files) == 1
    out_md = copied_files[0][0]
    assert out_md.suffix == ".md"
    assert xlsx_path.resolve() not in copied_files[0]
    assert "sk-secretkey1234567890abcd" not in out_md.read_text(encoding="utf-8")

    # 非法 sheet 名报 exit 1
    with pytest.raises(SystemExit) as exc:
        cli.main([str(xlsx_path), "--sheet", "no_such_sheet"])
    assert exc.value.code == 1
    assert "找不到 Sheet 'no_such_sheet'" in capsys.readouterr().err
