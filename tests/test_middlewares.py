from pathlib import Path

import pytest

from ctxpack.middlewares.redact import make_redact_middleware
from ctxpack.middlewares.stats import estimate_tokens, make_stats_middleware
from ctxpack.models import ContentUnit, ContextBundle, ResourceRef
from ctxpack.outputs import FilesOutput, artifacts, files_output
from ctxpack.protocols import RunConfig


def test_redact_middleware_rewrites_all_units_and_marks_mutated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(artifacts.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(files_output, "copy_files", lambda _paths: None)

    raw_file = tmp_path / "secret.md"
    raw_file.write_text("OPENAI=sk-abcdefghijklmnopqrstuvwxyz1234", encoding="utf-8")

    bundle = ContextBundle(
        units=[
            ContentUnit(
                title="secret",
                content=(
                    "key=sk-abcdefghijklmnopqrstuvwxyz1234\n"
                    "gh=ghp_1234567890abcdefghij123456\n"
                    "aws=AKIAIOSFODNN7EXAMPLE\n"
                    "ip=192.168.10.24\n"
                    "path=/Users/lxogri/Developer/secret.txt\n"
                ),
                source_path=raw_file,
                resources=[ResourceRef("./img.png", "media", tmp_path / "img.png", False)],
            ),
            ContentUnit(
                title="data.json",
                content='{"Authorization": "Bearer supersecrettokenvalue12345"}',
                role="data_appendix",
                format="code",
                code_lang="json",
            ),
        ]
    )

    disabled = make_redact_middleware(RunConfig(enable_redact=False))(
        ContextBundle(units=[ContentUnit(title="t", content=bundle.units[0].content)])
    )
    assert disabled.content_mutated is False

    redacted = make_redact_middleware(RunConfig(enable_redact=True))(bundle)
    assert redacted.content_mutated is True
    assert redacted.metadata["redacted_count"] >= 6

    u0 = redacted.units[0].content
    u1 = redacted.units[1].content
    assert "sk-abcdefghijklmnopqrstuvwxyz1234" not in u0
    assert "ghp_1234567890abcdefghij123456" not in u0
    assert "AKIAIOSFODNN7EXAMPLE" not in u0
    assert "192.168.10.24" not in u0
    assert "/Users/lxogri/" not in u0
    assert "supersecrettokenvalue12345" not in u1
    assert "[REDACTED_API_KEY]" in u0
    assert "[REDACTED_INTERNAL_IP]" in u0
    assert "/Users/<USER>/" in u0

    # --files 安全闭环：绝不复制磁盘含密钥原文件
    delivery = FilesOutput().deliver(redacted)
    assert delivery.preview_target != raw_file.resolve()
    assert raw_file.resolve() not in delivery.artifact_paths
    assert delivery.preview_target is not None
    assert "sk-abcdefghijklmnopqrstuvwxyz1234" not in delivery.preview_target.read_text(encoding="utf-8")


def test_stats_middleware_calculates_tokens_and_degraded_units() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("测试中文字数") == 6
    assert estimate_tokens("abcd" * 10) == 10

    bundle = ContextBundle(
        units=[
            ContentUnit(title="main", content="hello world", fidelity="L0"),
            ContentUnit(title="big.csv", content="a,b\n1,2", role="data_appendix", fidelity="L1"),
        ]
    )
    res = make_stats_middleware()(bundle)
    stats = res.metadata["stats"]
    assert stats["total_chars"] == len("hello world") + len("a,b\n1,2")
    assert stats["unit_count"] == 2
    assert stats["estimated_tokens"] >= 4
    assert stats["degraded_units"] == ["big.csv (L1)"]
