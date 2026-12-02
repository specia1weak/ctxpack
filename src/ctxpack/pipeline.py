from collections.abc import Sequence

from ctxpack.models import ContextBundle
from ctxpack.protocols import Middleware


def run_pipeline(
    bundle: ContextBundle,
    middlewares: Sequence[Middleware] | None = None,
) -> ContextBundle:
    for mw in middlewares or ():
        bundle = mw(bundle)
    return bundle
