import ast
import json
from pathlib import Path

from ctxpack.middlewares.embed_data import make_embed_data_middleware
from ctxpack.models import ContentUnit, ContextBudget, ContextBundle, ResourceRef
from ctxpack.projectors import (
    CsvProjector,
    JsonProjector,
    LogProjector,
    TextProjector,
    budget,
    csv_projector,
    get_projector,
    json_projector,
    log_projector,
    text_projector,
    xlsx_projector,
)
from ctxpack.projectors.budget import allocate_budgets
from ctxpack.protocols import RunConfig


def test_projectors_never_import_adapters_middlewares_or_outputs() -> None:
    forbidden = ("adapters", "middlewares", "outputs")
    for mod in (budget, csv_projector, json_projector, log_projector, text_projector, xlsx_projector):
        source = Path(mod.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        assert not any(any(bad in name for bad in forbidden) for name in imported)


def test_water_filling_budget_allocation() -> None:
    assert allocate_budgets([], 1000) == []
    assert allocate_budgets([100, 200], 0) == [0, 0]

    # 小文件拿满全量，大文件均分剩余预算
    allocs = allocate_budgets([200, 10_000, 8_000], 2_200)
    assert allocs[0] == 200
    assert allocs[1] == 1_000
    assert allocs[2] == 1_000

    # 预算极度紧张时保证不超出总预算
    tight = allocate_budgets([1_000, 1_000, 1_000, 1_000], 700)
    assert sum(tight) <= 700
    assert tight.count(300) == 2


def test_csv_projector_l0_l1_l2_l3_encoding_and_circuit_breaker(tmp_path: Path) -> None:
    proj = CsvProjector()

    small = tmp_path / "small.csv"
    small.write_bytes("姓名,分数\n张三,100\n李四,90\n".encode("gb18030"))
    r0 = proj.project(small, budget_chars=5000)
    assert r0.fidelity == "L0"
    assert r0.truncated is False
    assert "张三,100" in r0.body

    big = tmp_path / "big.csv"
    big.write_text(
        "\n".join(["id,val"] + [f"{i},{'x' * 30}_{i}" for i in range(1, 151)]),
        encoding="utf-8",
    )
    r1 = proj.project(big, budget_chars=900, max_cell_chars=20)
    assert r1.fidelity == "L1"
    assert r1.truncated is True
    assert len(r1.body) <= 900
    assert "不可用于精确加总" in r1.summary_note
    assert "..." in r1.body

    r2 = proj.project(big, budget_chars=5000, detail="schema")
    assert r2.fidelity == "L2"
    assert "| 列名 | 推断类型 |" in r2.body
    assert "| id | int |" in r2.body

    r3 = proj.project(big, budget_chars=100)
    assert r3.fidelity == "L3"
    assert "预算不足" in r3.summary_note

    # 体积熔断：只读 max_scan_bytes 头部而不全扫
    r_cb = proj.project(big, budget_chars=1000, max_scan_bytes=512)
    assert r_cb.fidelity == "L1"
    assert "熔断" in r_cb.summary_note


def test_json_and_jsonl_projector_levels(tmp_path: Path) -> None:
    proj = JsonProjector()

    data_file = tmp_path / "data.json"
    payload = {
        "meta": {"env": "prod"},
        "items": [{"id": i, "text": "a" * 80} for i in range(40)],
    }
    data_file.write_text(json.dumps(payload), encoding="utf-8")

    r0 = proj.project(data_file, budget_chars=50_000)
    assert r0.fidelity == "L0"
    assert json.loads(r0.body)["meta"]["env"] == "prod"

    r1 = proj.project(data_file, budget_chars=600, max_cell_chars=20)
    assert r1.fidelity == "L1"
    assert r1.truncated is True
    assert "items" in r1.body

    r2 = proj.project(data_file, budget_chars=5000, detail="schema")
    assert r2.fidelity == "L2"
    assert "list (len=40)" in r2.body

    r3 = proj.project(data_file, budget_chars=150)
    assert r3.fidelity == "L3"

    # 体积熔断不跑 json.loads
    broken_huge = tmp_path / "huge.json"
    broken_huge.write_text('{"items": [' + '{"k":1},' * 200, encoding="utf-8")
    r_cb = proj.project(broken_huge, budget_chars=500, max_scan_bytes=200)
    assert r_cb.fidelity == "L1"
    assert "熔断" in r_cb.summary_note

    jsonl_file = tmp_path / "events.jsonl"
    jsonl_file.write_text(
        "\n".join(json.dumps({"seq": i, "msg": "ok"}) for i in range(25)),
        encoding="utf-8",
    )
    rl1 = proj.project(jsonl_file, budget_chars=350)
    assert rl1.fidelity == "L1"
    assert "省略" in rl1.body


def test_log_and_text_projectors(tmp_path: Path) -> None:
    log_file = tmp_path / "app.log"
    lines = ["INFO boot ok"] * 20 + ["ERROR db timeout", "ERROR db timeout", "WARN retry"] + ["INFO done"] * 25
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    lp = LogProjector()
    r_l1 = lp.project(log_file, budget_chars=450)
    assert r_l1.fidelity == "L1"
    assert "ERROR db timeout" in r_l1.body

    r_l2 = lp.project(log_file, budget_chars=1000, detail="schema")
    assert r_l2.fidelity == "L2"
    assert "[2x] ERROR db timeout" in r_l2.body

    py_file = tmp_path / "mod.py"
    py_file.write_text("def foo():\n    pass\n\n" + "\n".join(f"x_{i} = {i}" for i in range(80)), encoding="utf-8")
    tp = TextProjector()
    r_py_l1 = tp.project(py_file, budget_chars=350)
    assert r_py_l1.fidelity == "L1"
    assert "省略" in r_py_l1.body

    r_py_l2 = tp.project(py_file, budget_chars=500, detail="schema")
    assert r_py_l2.fidelity == "L2"
    assert "def foo()" in r_py_l2.body
    assert isinstance(get_projector(py_file), TextProjector)


def test_embed_data_middleware_respects_config_dedupes_and_warns(tmp_path: Path) -> None:
    c1 = tmp_path / "a.csv"
    j1 = tmp_path / "b.json"
    missing = tmp_path / "missing.csv"
    c1.write_text("k,v\n1,2\n", encoding="utf-8")
    j1.write_text('{"ok": true}\n', encoding="utf-8")

    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="main",
                content="main",
                resources=[
                    ResourceRef("./a.csv", "data", c1, True),
                    ResourceRef("./missing.csv", "data", missing, False),
                ],
            ),
            ContentUnit(
                title="sub",
                content="sub" * 100,
                role="referenced_doc",
                resources=[
                    ResourceRef("./a.csv", "data", c1, True),
                    ResourceRef("./b.json", "data", j1, True),
                ],
            ),
        ]
    )

    disabled = make_embed_data_middleware(RunConfig(embed_data=False))(
        ContextBundle(units=[ContentUnit(title="m", content="x", resources=bundle.units[0].resources)])
    )
    assert len(disabled.units) == 1

    result = make_embed_data_middleware(
        RunConfig(budget=ContextBudget(max_appendix_chars=5_000))
    )(bundle)
    assert len(result.units) == 4  # main + sub + a.csv + b.json（a.csv 去重）
    assert [u.code_lang for u in result.units[2:]] == ["csv", "json"]
    assert len(result.warnings) == 1
    assert "找不到引用文件 './missing.csv'" in result.warnings[0]
