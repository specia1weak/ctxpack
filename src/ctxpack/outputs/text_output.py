from ctxpack.models import ContextBundle, DeliveryResult
from ctxpack.outputs.clipboard import copy_text
from ctxpack.outputs.serializer import serialize


class TextOutput:
    """[Phase 4b] 纯文本输出策略：序列化后通过 pbcopy 写入系统剪贴板。"""

    def deliver(self, bundle: ContextBundle) -> DeliveryResult:
        text = serialize(bundle)
        copy_text(text)

        primary = bundle.primary
        preview_target = primary.source_path if primary else None
        display_name = preview_target.name if preview_target else bundle.title
        summary = f"已写入剪贴板 [纯文本]：{display_name}（约 {len(text):,} 字符）"

        return DeliveryResult(
            mode_label="纯文本",
            summary=summary,
            preview_target=preview_target,
        )
