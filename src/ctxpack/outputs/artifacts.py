import hashlib
import re
import tempfile
from pathlib import Path

from ctxpack.models import ContextBundle


def resolve_artifact_path(bundle: ContextBundle, suffix: str) -> Path:
    """为产物文件生成带作用域短哈希的隔离临时路径（<tempdir>/ctxpack/<hash>/<title><suffix>）。"""
    source_paths = [str(u.source_path) for u in bundle.units if u.source_path is not None]
    scope_seed = (
        "\0".join(source_paths)
        if source_paths
        else "\0".join(u.content for u in bundle.units)
    )
    scope_id = hashlib.sha256(scope_seed.encode("utf-8")).hexdigest()[:8]

    safe_title = re.sub(r'[\\/:*?"<>|]+', "_", bundle.title).strip() or "context"
    out_dir = Path(tempfile.gettempdir()) / "ctxpack" / scope_id
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir / f"{safe_title}{suffix}"
