from dataclasses import dataclass
import html as html_lib
import json
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ctxpack.browser import find_chrome

BROWSER_SPECS: dict[str, tuple[str, str]] = {
    "chrome": ("Google Chrome", "chromium"),
    "arc": ("Arc", "chromium"),
    "edge": ("Microsoft Edge", "chromium"),
    "brave": ("Brave Browser", "chromium"),
    "safari": ("Safari", "safari"),
}
DEFAULT_BROWSER_ORDER = ("chrome", "arc", "safari", "edge", "brave")

_TAG_STRIP_RE = re.compile(r"<(script|style)\b[\s\S]*?</\1>|<[^>]+>", re.IGNORECASE)
_CHARSET_META_RE = re.compile(r'charset=["\']?\s*([a-zA-Z0-9._-]+)', re.IGNORECASE)

_TAB_CAPTURE_JS = r"""
(() => {
  const dataUrlBySrc = new Map();
  for (const img of document.querySelectorAll("img")) {
    if (!img.complete || img.naturalWidth <= 24 || img.naturalHeight <= 24) continue;
    const key = img.currentSrc || img.getAttribute("src") || "";
    if (!key || key.startsWith("data:") || dataUrlBySrc.has(key)) continue;
    try {
      const canvas = document.createElement("canvas");
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      const ctx = canvas.getContext("2d");
      if (ctx) {
        ctx.drawImage(img, 0, 0);
        dataUrlBySrc.set(key, canvas.toDataURL("image/png"));
      }
    } catch (_err) {
      // 跨域图受 CORS taint 保护时保留原 URL
    }
  }

  const applyInlinedImages = (root) => {
    for (const img of root.querySelectorAll("img")) {
      const rawSrc = img.getAttribute("src") || "";
      const absSrc = img.src || rawSrc;
      const inlined = dataUrlBySrc.get(absSrc) || dataUrlBySrc.get(rawSrc);
      if (inlined) {
        img.setAttribute("src", inlined);
      } else if (absSrc && !rawSrc.startsWith("data:")) {
        img.setAttribute("src", absSrc);
      }
    }
  };

  const sel = window.getSelection();
  if (sel && !sel.isCollapsed && sel.rangeCount > 0 && sel.toString().trim().length > 0) {
    const container = document.createElement("div");
    for (let i = 0; i < sel.rangeCount; i++) {
      container.appendChild(sel.getRangeAt(i).cloneContents());
    }
    applyInlinedImages(container);
    const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    const html = `<!doctype html><html><head><meta charset="utf-8"><title>${esc(document.title || "")}</title><link rel="canonical" href="${esc(location.href)}"></head><body><main>${container.innerHTML}</main></body></html>`;
    return JSON.stringify({
      url: location.href,
      title: document.title || "",
      isSelection: true,
      html,
    });
  }

  const clone = document.documentElement.cloneNode(true);
  applyInlinedImages(clone);
  return JSON.stringify({
    url: location.href,
    title: document.title || "",
    isSelection: false,
    html: "<!doctype html>\n" + clone.outerHTML,
  });
})()
""".strip()


@dataclass(frozen=True)
class WebDocument:
    html: str
    base_url: str
    title: str = ""
    is_selection: bool = False
    source_label: str = ""
    warnings: tuple[str, ...] = ()


def is_http_url(target: str) -> bool:
    lower = target.strip().lower()
    return lower.startswith(("http://", "https://"))


def _detect_target_browser(preferred: str | None) -> tuple[str, str]:
    if preferred is not None:
        key = preferred.lower()
        if key not in BROWSER_SPECS:
            raise ValueError(f"不支持的浏览器：{preferred}")
        return BROWSER_SPECS[key]

    detect_script = (
        'tell application "System Events"\n'
        '  set frontApp to name of first application process whose frontmost is true\n'
        '  set runningApps to name of every application process whose background only is false\n'
        '  set AppleScript\'s text item delimiters to "|"\n'
        '  return frontApp & "\n" & (runningApps as text)\n'
        'end tell'
    )
    res = subprocess.run(["osascript", "-e", detect_script], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"无法检测运行中的浏览器：{res.stderr.strip()}")

    lines = res.stdout.strip().splitlines()
    front_app = lines[0].strip() if lines else ""
    running_apps = {name.strip() for name in (lines[1].split("|") if len(lines) > 1 else [])}

    for key in DEFAULT_BROWSER_ORDER:
        app_name, kind = BROWSER_SPECS[key]
        if front_app == app_name:
            return app_name, kind

    for key in DEFAULT_BROWSER_ORDER:
        app_name, kind = BROWSER_SPECS[key]
        if app_name in running_apps:
            return app_name, kind

    raise RuntimeError("未检测到正在运行的受支持浏览器（Chrome / Arc / Safari / Edge / Brave）。")


def _build_tab_applescript(app_name: str, kind: str) -> str:
    if kind == "safari":
        return (
            "on run argv\n"
            "  set jsCode to item 1 of argv\n"
            f'  tell application "{app_name}"\n'
            '    if (count of documents) = 0 then error "NO_OPEN_WINDOW"\n'
            "    return do JavaScript jsCode in current tab of front window\n"
            "  end tell\n"
            "end run"
        )
    return (
        "on run argv\n"
        "  set jsCode to item 1 of argv\n"
        f'  tell application "{app_name}"\n'
        '    if (count of windows) = 0 then error "NO_OPEN_WINDOW"\n'
        "    return execute active tab of front window javascript jsCode\n"
        "  end tell\n"
        "end run"
    )


def _get_active_tab_url(app_name: str, kind: str) -> str | None:
    if kind == "safari":
        script = (
            f'tell application "{app_name}"\n'
            "  if (count of documents) = 0 then return \"\"\n"
            "  return URL of current tab of front window\n"
            "end tell"
        )
    else:
        script = (
            f'tell application "{app_name}"\n'
            "  if (count of windows) = 0 then return \"\"\n"
            "  return URL of active tab of front window\n"
            "end tell"
        )
    res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if res.returncode != 0:
        return None
    url = res.stdout.strip()
    return url if is_http_url(url) else None


def _js_permission_hint(app_name: str, kind: str) -> str:
    if kind == "safari":
        return "macOS 顶部菜单栏：Safari 设置 -> 高级 -> 勾选“显示网页开发者功能”，再点顶部菜单 开发 -> 允许来自 Apple 事件的 JavaScript"
    if app_name == "Microsoft Edge":
        return "macOS 屏幕最顶部菜单栏：视图 -> 开发人员 -> 允许 Apple 活动中的 JavaScript（英文：View -> Developer -> Allow JavaScript from Apple Events）"
    return f"macOS 屏幕最顶部菜单栏（非浏览器右上角三点菜单）：查看 -> 开发者 -> 允许 Apple 事件中的 JavaScript（英文：View -> Developer -> Allow JavaScript from Apple Events）"


def fetch_active_tab(browser: str | None = None) -> WebDocument:
    """通过 macOS AppleScript 从当前活跃浏览器标签页抓取渲染后 DOM（优先抓取鼠标选区）。"""
    app_name, kind = _detect_target_browser(browser)
    script = _build_tab_applescript(app_name, kind)

    res = subprocess.run(
        ["osascript", "-e", script, _TAB_CAPTURE_JS],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        err = res.stderr.strip()
        if "NO_OPEN_WINDOW" in err:
            raise RuntimeError(f"{app_name} 当前没有打开的标签页。")
        if "AppleScript" in err or "Apple Events" in err or "not authorized" in err.lower():
            hint = _js_permission_hint(app_name, kind)
            tab_url = _get_active_tab_url(app_name, kind)
            if tab_url is not None:
                fallback_doc = fetch_url(tab_url)
                return WebDocument(
                    html=fallback_doc.html,
                    base_url=fallback_doc.base_url,
                    title=fallback_doc.title,
                    is_selection=False,
                    source_label=fallback_doc.source_label,
                    warnings=(
                        f"{app_name} 尚未开启 AppleScript JS 注入，已自动退回按公开 URL 抓取：{tab_url}\n"
                        f"  （若需抓取登录态页面或鼠标选区，请在 {hint}）",
                    ),
                )
            raise RuntimeError(f"无法向 {app_name} 注入脚本，请先开启权限：\n{hint}\n原始错误：{err}")
        raise RuntimeError(f"读取 {app_name} 当前标签页失败：{err}")

    raw_output = res.stdout.strip()
    if not raw_output:
        raise RuntimeError(f"{app_name} 未返回页面内容（请确认当前标签页不是浏览器内置设置页）。")

    try:
        payload = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"解析浏览器返回数据失败：{exc}") from exc

    return WebDocument(
        html=str(payload.get("html") or ""),
        base_url=str(payload.get("url") or ""),
        title=str(payload.get("title") or ""),
        is_selection=bool(payload.get("isSelection")),
        source_label=app_name,
    )


def _dump_dom_with_chrome(url: str, timeout: int = 25) -> str:
    chrome_bin = find_chrome()
    res = subprocess.run(
        [
            chrome_bin,
            "--headless",
            "--disable-gpu",
            "--virtual-time-budget=5000",
            "--dump-dom",
            url,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"无头浏览器渲染失败：{res.stderr.strip() or '空输出'}")
    return res.stdout


def _looks_like_empty_spa_shell(html_text: str) -> bool:
    visible = html_lib.unescape(_TAG_STRIP_RE.sub(" ", html_text))
    compact = re.sub(r"\s+", " ", visible).strip()
    return len(compact) < 150


def fetch_url(url: str, *, use_js: bool = False, timeout: int = 20) -> WebDocument:
    """抓取公开网页 HTML；静态请求疑似 SPA 空壳时自动回退至无头 Chromium --dump-dom。"""
    if use_js:
        dom = _dump_dom_with_chrome(url, timeout=max(timeout, 25))
        return WebDocument(html=dom, base_url=url, source_label="headless-chromium")

    req = Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl() or url
            raw_bytes = resp.read()
            content_type = resp.headers.get("Content-Type", "")
    except (HTTPError, URLError, TimeoutError) as exc:
        raise RuntimeError(f"抓取网页失败 ({url})：{exc}") from exc

    charset_match = _CHARSET_META_RE.search(content_type)
    if not charset_match:
        charset_match = _CHARSET_META_RE.search(raw_bytes[:2048].decode("ascii", errors="ignore"))
    encoding = charset_match.group(1) if charset_match else "utf-8"
    try:
        html_text = raw_bytes.decode(encoding, errors="replace")
    except LookupError:
        html_text = raw_bytes.decode("utf-8", errors="replace")

    if _looks_like_empty_spa_shell(html_text):
        try:
            dom = _dump_dom_with_chrome(final_url, timeout=max(timeout, 25))
            return WebDocument(html=dom, base_url=final_url, source_label="headless-chromium")
        except RuntimeError:
            pass

    return WebDocument(html=html_text, base_url=final_url, source_label="http")
