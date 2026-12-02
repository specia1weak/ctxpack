from ctxpack.models import ContextBundle
from ctxpack.protocols import Middleware


def estimate_tokens(text: str) -> int:
    """中英混排 Token 粗略估算（中文字符约 1 token/字，其余字符约 4 字符/token）。"""
    if not text:
        return 0
    cjk_count = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other_count = len(text) - cjk_count
    return max(1, round(cjk_count + other_count / 4.0))


def make_stats_middleware() -> Middleware:
    """[Phase 4a] 汇总最终字符数、预估 Token 与各单元保真度诊断信息。"""

    def middleware(bundle: ContextBundle) -> ContextBundle:
        total_chars = bundle.total_chars
        total_tokens = sum(estimate_tokens(u.content) for u in bundle.units)
        degraded = [f"{u.title} ({u.fidelity})" for u in bundle.units if u.fidelity != "L0"]

        bundle.metadata["stats"] = {
            "total_chars": total_chars,
            "estimated_tokens": total_tokens,
            "unit_count": len(bundle.units),
            "degraded_units": degraded,
        }
        return bundle

    return middleware


collect_stats = make_stats_middleware()
