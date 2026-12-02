from __future__ import annotations

import base64
import binascii
import hashlib
import mimetypes
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote, urljoin

from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter
from readability import Document

from ctxpack.models import ContentUnit, ContextBundle, ResourceRef

SINGLEFILE_URL_RE = re.compile(
    r"Page saved with SingleFile[\s\S]*?url:\s*(https?://\S+)",
    re.IGNORECASE,
)
DATA_URI_RE = re.compile(
    r"^data:(?P<mime>image/[a-zA-Z0-9.+-]+)(?P<params>[^,]*),(?P<data>[\s\S]*)$",
    re.IGNORECASE,
)
CODE_LANG_RE = re.compile(r"(?:language|lang)-([a-zA-Z0-9_+#.-]+)")
MULTI_BLANK_RE = re.compile(r"\n{3,}")

NOISE_TAGS = ("script", "style", "template", "iframe", "noscript", "object", "embed")
CHROME_TAGS = ("nav", "header", "footer", "aside", "form")
LAZY_SRC_ATTRS = ("data-src", "data-original", "data-lazy-src", "data-actualsrc")

MIN_IMAGE_DIM = 24
MIN_DATA_IMAGE_BYTES = 256
MIN_SVG_BYTES = 4096

MIME_EXT_MAP = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "image/avif": ".avif",
}


class _CtxMarkdownConverter(MarkdownConverter):
    """定制转换器：保留代码块语言标记并自适应围栏长度。"""

    def convert_pre(self, el: Tag, text: str, parent_tags: set[str]) -> str:
        code_el = el.find("code")
        lang = ""
        for node in (code_el, el):
            if not isinstance(node, Tag):
                continue
            classes = " ".join(node.get("class") or [])
            match = CODE_LANG_RE.search(classes)
            if match:
                lang = match.group(1)
                break
            data_lang = node.get("data-lang") or node.get("data-language")
            if isinstance(data_lang, str) and data_lang.strip():
                lang = data_lang.strip()
                break

        raw_code = code_el.get_text() if isinstance(code_el, Tag) else el.get_text()
        raw_code = raw_code.strip("\n")
        if not raw_code:
            return ""

        max_run = max((len(m.group(0)) for m in re.finditer(r"`+", raw_code)), default=0)
        fence = "`" * max(3, max_run + 1)
        return f"\n\n{fence}{lang}\n{raw_code}\n{fence}\n\n"


def _sniff_metadata(html_text: str, soup: BeautifulSoup, fallback_title: str) -> tuple[str, str | None]:
    title = fallback_title
    if soup.title and soup.title.string and soup.title.string.strip():
        title = soup.title.string.strip()

    origin_url: str | None = None
    sf_match = SINGLEFILE_URL_RE.search(html_text[:4096])
    if sf_match:
        origin_url = sf_match.group(1).strip()
    else:
        canonical = soup.find("link", rel="canonical")
        if isinstance(canonical, Tag) and isinstance(canonical.get("href"), str):
            origin_url = canonical["href"].strip()

    return title, origin_url


SRCSET_ENTRY_RE = re.compile(
    r"(data:[^,\s]+,[^\s,]+|[^\s,]+)(?:\s+([0-9.]+[wx]))?(?:\s*,|\s*$)"
)


def _pick_best_srcset(srcset: str) -> str | None:
    """从 srcset 提取最高清候选 URL（兼容内含逗号的 data:image/...;base64, URI）。"""
    candidates = [match.group(1).strip() for match in SRCSET_ENTRY_RE.finditer(srcset.strip()) if match.group(1)]
    return candidates[-1] if candidates else None


def _parse_int_px(val: object) -> int | None:
    if not isinstance(val, str):
        return None
    m = re.match(r"^\s*(\d+)", val)
    return int(m.group(1)) if m else None


def _is_tiny_decorative_img(img: Tag) -> bool:
    w = _parse_int_px(img.get("width"))
    h = _parse_int_px(img.get("height"))
    if (w is not None and w <= MIN_IMAGE_DIM) or (h is not None and h <= MIN_IMAGE_DIM):
        return True
    role = str(img.get("role") or "").lower()
    if role == "presentation" or str(img.get("aria-hidden") or "").lower() == "true":
        return True
    return False


def _normalize_lazy_images(root: Tag) -> None:
    # 0. 若 <noscript> 内部含真实 <img>，先将其提升出来以免后续被当作噪音标签删掉
    for noscript in list(root.find_all("noscript")):
        inner_imgs = noscript.find_all("img")
        if inner_imgs:
            noscript.unwrap()

    # 1. 处理 <picture><source srcset>
    for picture in root.find_all("picture"):
        img = picture.find("img")
        if not isinstance(img, Tag):
            continue
        if not img.get("src") or str(img.get("src")).startswith("data:image/gif"):
            for source in picture.find_all("source"):
                srcset = source.get("srcset") or source.get("data-srcset")
                if isinstance(srcset, str):
                    best = _pick_best_srcset(srcset)
                    if best:
                        img["src"] = best
                        break

    # 2. 还原 img 的 data-src / srcset
    for img in root.find_all("img"):
        current_src = str(img.get("src") or "").strip()
        is_placeholder = not current_src or current_src.startswith("data:image/gif")
        if is_placeholder:
            for attr in LAZY_SRC_ATTRS:
                candidate = img.get(attr)
                if isinstance(candidate, str) and candidate.strip():
                    img["src"] = candidate.strip()
                    break
            else:
                srcset = img.get("srcset") or img.get("data-srcset")
                if isinstance(srcset, str):
                    best = _pick_best_srcset(srcset)
                    if best:
                        img["src"] = best


def _extract_content_root(
    normalized_html: str,
    full_soup: BeautifulSoup,
    *,
    selector: str | None,
    raw_html: bool,
    warnings: list[str],
) -> Tag:
    if selector:
        matched = full_soup.select(selector)
        if matched:
            wrapper = BeautifulSoup("<div></div>", "lxml").div
            assert isinstance(wrapper, Tag)
            for node in matched:
                wrapper.append(node)
            return wrapper
        warnings.append(f"CSS 选择器 '{selector}' 未匹配任何节点，已回退至整页清洗。")

    if not raw_html:
        body_text_len = len((full_soup.body or full_soup).get_text(" ", strip=True))
        if body_text_len >= 250:
            try:
                summary_html = Document(normalized_html).summary(html_partial=True)
                summary_soup = BeautifulSoup(summary_html, "lxml")
                summary_root = summary_soup.body or summary_soup

                summary_text_len = len(summary_root.get_text(" ", strip=True))
                if summary_text_len >= 200 or summary_text_len >= body_text_len * 0.15:
                    return summary_root
                warnings.append("Readability 正文提取结果过短，已自动回退至语义容器/整页清洗。")
            except Exception as exc:
                warnings.append(f"Readability 提取异常（{exc}），已回退至整页清洗。")
        elif body_text_len > 0:
            warnings.append("页面文本较短，已跳过 Readability 并自动回退至语义容器/整页清洗。")

    fallback = full_soup.find("article") or full_soup.find("main") or full_soup.body or full_soup
    assert isinstance(fallback, Tag)
    for tag_name in CHROME_TAGS:
        for el in fallback.find_all(tag_name):
            el.decompose()
    return fallback


def _materialize_images(
    root: Tag,
    *,
    doc_scope_id: str,
    source_path: Path | None,
    base_url: str | None,
    warnings: list[str],
) -> list[ResourceRef]:
    assets_dir = Path(tempfile.gettempdir()) / "ctxpack" / "html_assets" / doc_scope_id
    resources: list[ResourceRef] = []
    seen_refs: set[str] = set()

    for img in list(root.find_all("img")):
        src = str(img.get("src") or "").strip()
        if not src or _is_tiny_decorative_img(img):
            img.decompose()
            continue

        data_match = DATA_URI_RE.match(src)
        if data_match:
            mime = data_match.group("mime").lower()
            params = data_match.group("params").lower()
            raw_data = data_match.group("data")

            if ";base64" not in params:
                img.decompose()
                continue
            try:
                img_bytes = base64.b64decode(raw_data, validate=False)
            except (ValueError, binascii.Error):
                img.decompose()
                continue

            if len(img_bytes) < MIN_DATA_IMAGE_BYTES:
                img.decompose()
                continue
            if mime == "image/svg+xml" and len(img_bytes) < MIN_SVG_BYTES:
                img.decompose()
                continue

            ext = MIME_EXT_MAP.get(mime) or mimetypes.guess_extension(mime) or ".png"
            img_hash = hashlib.sha256(img_bytes).hexdigest()[:12]
            assets_dir.mkdir(parents=True, exist_ok=True)
            disk_path = assets_dir / f"{img_hash}{ext}"
            if not disk_path.exists():
                disk_path.write_bytes(img_bytes)

            virtual_ref = f"./assets/{disk_path.name}"
            img["src"] = virtual_ref
            if virtual_ref not in seen_refs:
                seen_refs.add(virtual_ref)
                resources.append(
                    ResourceRef(
                        raw_ref=virtual_ref,
                        kind="media",
                        resolved_path=disk_path,
                        exists=True,
                        is_embed=True,
                    )
                )
            continue

        if src.startswith(("http://", "https://")):
            continue
        if src.startswith("//") and base_url:
            img["src"] = urljoin(base_url, src)
            continue

        if source_path is not None:
            clean = unquote(src.removeprefix("file://"))
            resolved = (source_path.parent / clean).resolve()
            exists = resolved.is_file()
            if src not in seen_refs:
                seen_refs.add(src)
                resources.append(
                    ResourceRef(
                        raw_ref=src,
                        kind="media",
                        resolved_path=resolved,
                        exists=exists,
                        is_embed=True,
                    )
                )
            if not exists:
                if base_url:
                    img["src"] = urljoin(base_url, src)
                else:
                    warnings.append(f"找不到本地图片 '{src}' -> 实际查找路径：{resolved}")
        elif base_url:
            img["src"] = urljoin(base_url, src)

    return resources


def parse_html_to_bundle(
    html_text: str,
    *,
    title_fallback: str = "webpage",
    source_path: Path | None = None,
    base_url: str | None = None,
    selector: str | None = None,
    raw_html: bool = False,
) -> ContextBundle:
    """纯 HTML -> ContextBundle 核心入口（本地文件、URL、--tab 共用）。"""
    warnings: list[str] = []
    full_soup = BeautifulSoup(html_text, "lxml")

    title, sniffed_url = _sniff_metadata(html_text, full_soup, title_fallback)
    effective_base_url = base_url or sniffed_url

    # 必须在 Readability 与噪音剥离前完成懒加载与 noscript 图片归一化，避免图片丢失
    _normalize_lazy_images(full_soup)
    normalized_html = str(full_soup)

    root = _extract_content_root(
        normalized_html,
        full_soup,
        selector=selector,
        raw_html=raw_html,
        warnings=warnings,
    )

    for tag_name in NOISE_TAGS:
        for el in root.find_all(tag_name):
            el.decompose()

    scope_seed = str(source_path) if source_path else (effective_base_url or html_text[:2048])
    doc_scope_id = hashlib.sha256(scope_seed.encode("utf-8")).hexdigest()[:8]

    resources = _materialize_images(
        root,
        doc_scope_id=doc_scope_id,
        source_path=source_path,
        base_url=effective_base_url,
        warnings=warnings,
    )

    md_body = _CtxMarkdownConverter(heading_style="ATX", bullets="-").convert_soup(root)
    md_body = MULTI_BLANK_RE.sub("\n\n", md_body).strip()

    if title and not md_body.startswith("# "):
        md_body = f"# {title}\n\n{md_body}"

    notes = []
    if effective_base_url:
        notes.append(f"来源: {effective_base_url}")
    if selector:
        notes.append(f"选择器: {selector}")
    elif raw_html:
        notes.append("模式: 原始网页清洗")

    unit = ContentUnit(
        title=title,
        content=md_body,
        role="primary",
        format="markdown",
        source_path=source_path,
        summary_note=" | ".join(notes),
        resources=resources,
    )
    return ContextBundle(
        units=[unit],
        warnings=warnings,
        content_mutated=True,
        metadata={"adapter": "html", "origin_url": effective_base_url},
    )


class HtmlAdapter:
    """[Phase 1] 本地 .html / .htm 网页适配器。"""

    extensions: tuple[str, ...] = (".html", ".htm")

    def __init__(self, *, selector: str | None = None, raw_html: bool = False) -> None:
        self.selector = selector
        self.raw_html = raw_html

    def load(self, path: Path) -> ContextBundle:
        html_path = path.resolve()
        html_text = html_path.read_text(encoding="utf-8", errors="replace")
        return parse_html_to_bundle(
            html_text,
            title_fallback=html_path.stem,
            source_path=html_path,
            selector=self.selector,
            raw_html=self.raw_html,
        )
