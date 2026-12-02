from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from ctxpack.models import ContentUnit, ContextBundle, ResourceRef
from ctxpack.pipeline import run_pipeline


def test_resource_ref_is_frozen() -> None:
    ref = ResourceRef(
        raw_ref="./chart.png",
        kind="media",
        resolved_path=Path("/tmp/chart.png"),
        exists=True,
    )
    with pytest.raises(FrozenInstanceError):
        ref.exists = False  # type: ignore[misc]


def test_context_bundle_defaults_and_derived_properties() -> None:
    empty = ContextBundle()
    assert empty.primary is None
    assert empty.title == "context"
    assert empty.total_chars == 0
    assert empty.all_local_media == []
    assert empty.has_local_media is False
    assert empty.requires_materialized_doc is True

    img_a = Path("/tmp/a.png")
    img_b = Path("/tmp/b.png")
    missing_img = Path("/tmp/missing.png")
    doc_ref = Path("/tmp/sub.md")

    u1 = ContentUnit(
        title="main",
        content="hello",
        source_path=Path("/tmp/main.md"),
        resources=[
            ResourceRef("./a.png", "media", img_a, True, is_embed=True),
            ResourceRef("a.png", "media", img_a, True, is_embed=True),
            ResourceRef("./missing.png", "media", missing_img, False, is_embed=True),
            ResourceRef("./sub.md", "document", doc_ref, True),
        ],
    )
    u2 = ContentUnit(
        title="sub",
        content="world!",
        role="referenced_doc",
        source_path=doc_ref,
        resources=[
            ResourceRef("./b.png", "media", img_b, True, is_embed=True),
            ResourceRef("../a.png", "media", img_a, True, is_embed=True),
        ],
    )

    single = ContextBundle(units=[u1])
    assert single.primary is u1
    assert single.title == "main"
    assert single.total_chars == 5
    assert single.all_local_media == [img_a]
    assert single.has_local_media is True
    assert single.requires_materialized_doc is False

    single_mutated = ContextBundle(units=[u1], content_mutated=True)
    assert single_mutated.requires_materialized_doc is True

    multi = ContextBundle(units=[u1, u2])
    assert multi.total_chars == 11
    assert multi.all_local_media == [img_a, img_b]
    assert multi.requires_materialized_doc is True


def test_requires_materialized_doc_when_primary_has_no_source_path() -> None:
    virtual = ContextBundle(units=[ContentUnit(title="diff", content="patch", source_path=None)])
    assert virtual.requires_materialized_doc is True


def test_run_pipeline_executes_middlewares_in_order() -> None:
    def make_tag_middleware(tag: str):
        def middleware(bundle: ContextBundle) -> ContextBundle:
            assert bundle.primary is not None
            bundle.primary.content = f"{tag}:{bundle.primary.content}"
            bundle.content_mutated = True
            return bundle

        return middleware

    bundle = ContextBundle(units=[ContentUnit(title="t", content="core")])
    assert run_pipeline(bundle) is bundle

    result = run_pipeline(bundle, [make_tag_middleware("first"), make_tag_middleware("second")])
    assert result.primary is not None
    assert result.primary.content == "second:first:core"
    assert result.content_mutated is True
