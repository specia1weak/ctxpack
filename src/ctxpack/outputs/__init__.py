from ctxpack.models import ContextBundle, OutputMode
from ctxpack.outputs.files_output import FilesOutput
from ctxpack.outputs.pdf_output import PdfOutput
from ctxpack.outputs.text_output import TextOutput
from ctxpack.protocols import OutputStrategy


def get_output_strategy(mode: OutputMode, bundle: ContextBundle) -> OutputStrategy:
    """[Phase 4b] 根据输出模式与 bundle 状态选择交付策略。"""
    if mode == "text":
        return TextOutput()
    if mode == "pdf":
        return PdfOutput()
    if mode == "files":
        return FilesOutput()
    return PdfOutput() if bundle.has_local_media else TextOutput()


__all__ = ["FilesOutput", "PdfOutput", "TextOutput", "get_output_strategy"]
