from pathlib import Path

from ctxpack.models import ContentUnit, ContextBundle, UnitFormat

CODE_LANG_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".sh": "bash",
    ".js": "javascript",
    ".ts": "typescript",
    ".json": "json",
    ".jsonl": "json",
    ".csv": "csv",
    ".tsv": "tsv",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
    ".xml": "xml",
    ".log": "log",
    ".txt": "",
}

EXTRA_PLAIN_LANG_BY_SUFFIX: dict[str, str] = {
    ".html": "html",
    ".htm": "html",
    ".md": "markdown",
    ".markdown": "markdown",
}


class PlainAdapter:
    """[Phase 1] 纯文本与源码文件直入适配器。"""

    extensions: tuple[str, ...] = tuple(CODE_LANG_BY_SUFFIX.keys())

    def load(self, path: Path) -> ContextBundle:
        file_path = path.resolve()
        content = file_path.read_text(encoding="utf-8", errors="replace")
        suffix = file_path.suffix.lower()
        code_lang = CODE_LANG_BY_SUFFIX.get(suffix) or EXTRA_PLAIN_LANG_BY_SUFFIX.get(suffix, "")
        unit_format: UnitFormat = "code" if code_lang else "plain"

        unit = ContentUnit(
            title=file_path.stem,
            content=content,
            role="primary",
            format=unit_format,
            source_path=file_path,
            code_lang=code_lang,
        )
        return ContextBundle(
            units=[unit],
            metadata={"adapter": "plain"},
        )
