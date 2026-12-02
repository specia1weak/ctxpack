from fnmatch import fnmatch
import os
from pathlib import Path
import subprocess

from ctxpack.adapters.html_adapter import HtmlAdapter
from ctxpack.adapters.markdown_adapter import MarkdownAdapter
from ctxpack.models import ContentUnit, ContextBundle, ResourceRef
from ctxpack.protocols import RunConfig
from ctxpack.resources import classify_resource
from ctxpack.tabular import format_bytes

DEFAULT_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".venv",
        "venv",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        ".idea",
        ".vscode",
        ".tox",
        "dist",
        "build",
        ".next",
        ".nuxt",
        ".parcel-cache",
        ".eggs",
    }
)
DEFAULT_IGNORED_FILES = frozenset({".DS_Store", "Thumbs.db", "Desktop.ini"})
DEFAULT_IGNORED_SUFFIXES = frozenset({".pyc", ".pyo", ".pyd", ".so", ".dylib", ".class", ".o"})


def _matches_any(rel_posix: str, name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch(rel_posix, pat) or fnmatch(name, pat) for pat in patterns)


def _git_ignored_paths(root: Path, rel_paths: list[str]) -> set[str]:
    if not rel_paths:
        return set()
    try:
        res = subprocess.run(
            ["git", "-C", str(root), "check-ignore", "--stdin"],
            input="\n".join(rel_paths),
            capture_output=True,
            text=True,
        )
    except OSError:
        return set()
    if res.returncode not in (0, 1):
        return set()
    return {line.strip() for line in res.stdout.splitlines() if line.strip()}


def _build_tree_text(root_name: str, entries: list[tuple[str, str]]) -> str:
    """生成带注解的紧凑目录树。entries 为 (rel_posix, note) 列表。"""
    tree: dict[str, dict] = {}
    notes: dict[str, str] = {}
    for rel_posix, note in entries:
        parts = rel_posix.split("/")
        cursor = tree
        for part in parts[:-1]:
            cursor = cursor.setdefault(part, {})
        cursor[parts[-1]] = {}
        notes[rel_posix] = note

    lines = [f"{root_name}/"]

    def walk(node: dict[str, dict], prefix: str, path_parts: list[str]) -> None:
        keys = sorted(node.keys(), key=lambda k: (not bool(node[k]), k.lower()))
        for idx, key in enumerate(keys):
            is_last = idx == len(keys) - 1
            connector = "└── " if is_last else "├── "
            child_parts = [*path_parts, key]
            rel_key = "/".join(child_parts)
            is_dir = bool(node[key]) and rel_key not in notes
            if is_dir:
                lines.append(f"{prefix}{connector}{key}/")
                ext = "    " if is_last else "│   "
                walk(node[key], prefix + ext, child_parts)
            else:
                note = notes.get(rel_key, "")
                suffix = f"  [{note}]" if note else ""
                lines.append(f"{prefix}{connector}{key}{suffix}")

    walk(tree, "", [])
    return "\n".join(lines)


class DirectoryAdapter:
    """[Phase 1] 本地目录精准打包适配器（默认不走 .gitignore，仅过滤无信息量噪音）。"""

    extensions: tuple[str, ...] = ()

    def __init__(self, config: RunConfig | None = None) -> None:
        self.config = config or RunConfig()

    def load(self, path: Path) -> ContextBundle:
        root_dir = path.resolve()
        if not root_dir.is_dir():
            raise ValueError(f"不是有效目录：{path}")

        candidates: list[tuple[str, Path]] = []
        skipped_noise = 0

        for cur_root, dir_names, file_names in os.walk(root_dir):
            dir_names[:] = sorted(
                d for d in dir_names if d not in DEFAULT_IGNORED_DIRS
            )
            cur_path = Path(cur_root)
            for fname in sorted(file_names):
                if fname in DEFAULT_IGNORED_FILES or Path(fname).suffix.lower() in DEFAULT_IGNORED_SUFFIXES:
                    skipped_noise += 1
                    continue
                fpath = cur_path / fname
                if fpath.is_symlink():
                    continue
                rel_posix = fpath.relative_to(root_dir).as_posix()

                if self.config.include_globs and not _matches_any(
                    rel_posix, fname, self.config.include_globs
                ):
                    continue
                if self.config.exclude_globs and _matches_any(
                    rel_posix, fname, self.config.exclude_globs
                ):
                    skipped_noise += 1
                    continue

                candidates.append((rel_posix, fpath))

        if self.config.respect_gitignore and candidates:
            ignored = _git_ignored_paths(root_dir, [rel for rel, _ in candidates])
            if ignored:
                kept: list[tuple[str, Path]] = []
                for rel, fp in candidates:
                    if rel in ignored:
                        skipped_noise += 1
                    else:
                        kept.append((rel, fp))
                candidates = kept

        candidates.sort(key=lambda item: item[0])

        md_adapter = MarkdownAdapter()
        html_adapter = HtmlAdapter(
            selector=self.config.html_selector,
            raw_html=self.config.raw_html,
        )

        primary_resources: list[ResourceRef] = []
        doc_units: list[ContentUnit] = []
        warnings: list[str] = []
        tree_entries: list[tuple[str, str]] = []

        max_doc_budget = max(4_000, self.config.budget.max_appendix_chars // 2)
        used_doc_chars = 0
        count_data = 0
        count_media = 0
        count_opaque = 0

        for rel_posix, fpath in candidates:
            suffix = fpath.suffix.lower()
            try:
                fsize = fpath.stat().st_size
            except OSError:
                continue

            if not self.config.as_plain and suffix in HtmlAdapter.extensions:
                try:
                    sub = html_adapter.load(fpath)
                    warnings.extend(sub.warnings)
                    if sub.primary is not None:
                        doc_units.append(
                            ContentUnit(
                                title=rel_posix,
                                content=sub.primary.content,
                                role="referenced_doc",
                                format="markdown",
                                source_path=fpath,
                                summary_note=sub.primary.summary_note,
                                fidelity=sub.primary.fidelity,
                                relative_path=rel_posix,
                                resources=sub.primary.resources,
                            )
                        )
                        used_doc_chars += len(sub.primary.content)
                        tree_entries.append((rel_posix, f"网页文档, {format_bytes(fsize)}"))
                        continue
                except OSError as exc:
                    warnings.append(f"读取文件失败 '{rel_posix}'：{exc}")
                    continue

            kind = classify_resource(fpath)
            if kind == "document" and not self.config.as_plain:
                try:
                    sub = md_adapter.load(fpath)
                    warnings.extend(sub.warnings)
                    if sub.primary is not None:
                        content = sub.primary.content
                        fidelity = "L0"
                        note = ""
                        if used_doc_chars + len(content) > max_doc_budget and used_doc_chars > 0:
                            remain = max(200, max_doc_budget - used_doc_chars)
                            if remain < len(content):
                                content = content[:remain].rstrip("\n") + "\n\n<!-- 目录总预算受限，已截断后续内容 -->"
                                fidelity = "L1"
                                note = f"L1 截断：原始 {len(sub.primary.content):,} 字符，按目录配额截断"
                        doc_units.append(
                            ContentUnit(
                                title=rel_posix,
                                content=content,
                                role="referenced_doc",
                                format="markdown",
                                source_path=fpath,
                                summary_note=note,
                                fidelity=fidelity,  # type: ignore[arg-type]
                                relative_path=rel_posix,
                                resources=sub.primary.resources,
                            )
                        )
                        used_doc_chars += len(content)
                        tree_entries.append((rel_posix, f"文档, {format_bytes(fsize)}"))
                        continue
                except OSError as exc:
                    warnings.append(f"读取文档失败 '{rel_posix}'：{exc}")
                    continue

            if kind == "media":
                count_media += 1
                primary_resources.append(
                    ResourceRef(
                        raw_ref=rel_posix,
                        kind="media",
                        resolved_path=fpath,
                        exists=True,
                        is_embed=True,
                    )
                )
                tree_entries.append((rel_posix, f"图片, {format_bytes(fsize)}"))
            elif kind == "data" or self.config.as_plain:
                count_data += 1
                primary_resources.append(
                    ResourceRef(
                        raw_ref=rel_posix,
                        kind="data",
                        resolved_path=fpath,
                        exists=True,
                    )
                )
                tree_entries.append((rel_posix, f"数据/代码, {format_bytes(fsize)}"))
            else:
                count_opaque += 1
                primary_resources.append(
                    ResourceRef(
                        raw_ref=rel_posix,
                        kind="opaque",
                        resolved_path=fpath,
                        exists=True,
                    )
                )
                tree_entries.append((rel_posix, f"二进制未展开, {format_bytes(fsize)}"))

        tree_text = _build_tree_text(root_dir.name, tree_entries)
        overview_body = (
            f"# 目录打包：{root_dir.name}\n\n"
            f"- 扫描目录：`{root_dir}`\n"
            f"- 纳入文件：{len(candidates)} 个（文档 {len(doc_units)} / 数据与代码 {count_data} / 图片 {count_media} / 二进制未展开 {count_opaque}）"
            f"；已忽略噪音文件：{skipped_noise} 个\n\n"
            f"```text\n{tree_text}\n```"
        )

        primary_unit = ContentUnit(
            title=root_dir.name,
            content=overview_body,
            role="primary",
            format="markdown",
            source_path=root_dir,
            relative_path=".",
            resources=primary_resources,
        )
        return ContextBundle(
            units=[primary_unit, *doc_units],
            warnings=warnings,
            content_mutated=True,
            metadata={"adapter": "directory", "root_dir": str(root_dir)},
        )
