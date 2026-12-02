from pathlib import Path

from ctxpack.models import ContextBundle, DeliveryResult
from ctxpack.outputs.artifacts import resolve_artifact_path
from ctxpack.outputs.clipboard import copy_files
from ctxpack.outputs.serializer import serialize


class FilesOutput:
    """[Phase 4b] 多文件附件输出策略：支持安全落盘并经 JXA NSPasteboard 写入剪贴板。"""

    def deliver(self, bundle: ContextBundle) -> DeliveryResult:
        materialized = bundle.requires_materialized_doc
        if materialized:
            doc_path = resolve_artifact_path(bundle, ".md")
            doc_path.write_text(serialize(bundle), encoding="utf-8")
        else:
            assert bundle.primary is not None and bundle.primary.source_path is not None
            doc_path = bundle.primary.source_path

        artifact_paths: list[Path] = []
        seen: set[Path] = set()
        for path in [doc_path, *bundle.all_local_media]:
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                artifact_paths.append(resolved)

        copy_files(artifact_paths)

        media_count = len(bundle.all_local_media)
        media_part = f" + {media_count} 张本地图" if media_count else ""
        summary = (
            f"已写入剪贴板 [多文件]：{doc_path.name}{media_part}"
            f"（共 {len(artifact_paths)} 个文件，约 {bundle.total_chars:,} 字符）"
        )
        if materialized:
            summary += f"\n临时文件位置：{doc_path}"

        return DeliveryResult(
            mode_label="多文件",
            summary=summary,
            preview_target=doc_path,
            artifact_paths=artifact_paths,
        )
