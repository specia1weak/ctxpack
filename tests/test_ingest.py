import json
from pathlib import Path
import subprocess

import pytest

from ctxpack import cli, ingest
from ctxpack.ingest import WebDocument, fetch_active_tab, fetch_url, is_http_url
from ctxpack.outputs import text_output


def test_is_http_url() -> None:
    assert is_http_url("https://example.com/a") is True
    assert is_http_url("HTTP://localhost:8000") is True
    assert is_http_url("./local.md") is False


def test_fetch_active_tab_detects_frontmost_or_running_browser_and_parses_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], capture_output: bool, text: bool):
        calls.append(cmd)
        if len(calls) == 1:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout="Terminal\nFinder|Terminal|Arc|Safari\n",
                stderr="",
            )
        payload = {
            "url": "https://example.com/doc",
            "title": "Doc Page",
            "isSelection": True,
            "html": "<main><p>Selected text</p></main>",
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(ingest.subprocess, "run", fake_run)

    doc = fetch_active_tab()
    assert doc.base_url == "https://example.com/doc"
    assert doc.title == "Doc Page"
    assert doc.is_selection is True
    assert doc.source_label == "Arc"
    assert 'tell application "Arc"' in calls[1][2]
    assert "execute active tab of front window javascript" in calls[1][2]


def test_fetch_active_tab_safari_permission_error_and_url_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_safari_perm_err(cmd: list[str], capture_output: bool, text: bool):
        script = cmd[2]
        if "URL of current tab" in script:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        assert 'tell application "Safari"' in script
        assert "do JavaScript jsCode in current tab of front window" in script
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="Safari got an error: Executing JavaScript through AppleScript is turned off.",
        )

    monkeypatch.setattr(ingest.subprocess, "run", fake_safari_perm_err)
    with pytest.raises(RuntimeError, match="允许来自 Apple 事件的 JavaScript"):
        fetch_active_tab(browser="safari")

    # 若能读到 http(s) URL，则自动退回公开 URL 抓取并附带提示告警
    def fake_chrome_fallback(cmd: list[str], capture_output: bool, text: bool):
        script = cmd[2]
        if "URL of active tab" in script:
            return subprocess.CompletedProcess(cmd, 0, stdout="https://example.com/fallback\n", stderr="")
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout="",
            stderr="通过 AppleScript 执行 JavaScript 的功能已关闭。",
        )

    monkeypatch.setattr(ingest.subprocess, "run", fake_chrome_fallback)
    monkeypatch.setattr(
        ingest,
        "fetch_url",
        lambda url, use_js=False: WebDocument(
            html="<html><body><main><p>Fallback body</p></main></body></html>",
            base_url=url,
            source_label="http",
        ),
    )

    doc = fetch_active_tab(browser="chrome")
    assert doc.base_url == "https://example.com/fallback"
    assert "Fallback body" in doc.html
    assert doc.warnings and "自动退回按公开 URL 抓取" in doc.warnings[0]


def test_fetch_active_tab_no_running_browser_and_no_open_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ingest.subprocess,
        "run",
        lambda cmd, capture_output, text: subprocess.CompletedProcess(
            cmd, 0, stdout="Terminal\nFinder|Terminal\n", stderr=""
        ),
    )
    with pytest.raises(RuntimeError, match="未检测到正在运行的受支持浏览器"):
        fetch_active_tab()

    monkeypatch.setattr(
        ingest.subprocess,
        "run",
        lambda cmd, capture_output, text: subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="NO_OPEN_WINDOW"
        ),
    )
    with pytest.raises(RuntimeError, match="当前没有打开的标签页"):
        fetch_active_tab(browser="chrome")


def test_fetch_url_static_and_spa_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeResp:
        def __init__(self, body: bytes, url: str = "https://example.com/post") -> None:
            self._body = body
            self._url = url
            self.headers = {"Content-Type": "text/html; charset=utf-8"}

        def read(self) -> bytes:
            return self._body

        def geturl(self) -> str:
            return self._url

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    long_html = (
        "<html><head><title>Article</title></head><body><article>"
        + ("<p>Enough static body text for testing url fetch. </p>" * 8)
        + "</article></body></html>"
    ).encode("utf-8")
    monkeypatch.setattr(ingest, "urlopen", lambda req, timeout=20: _FakeResp(long_html))

    static_doc = fetch_url("https://example.com/post")
    assert static_doc.source_label == "http"
    assert "Enough static body text" in static_doc.html

    # 空壳 SPA 自动回退无头 Chromium --dump-dom
    spa_shell = b"<html><body><div id='root'></div></body></html>"
    monkeypatch.setattr(
        ingest,
        "urlopen",
        lambda req, timeout=20: _FakeResp(spa_shell, url=req.full_url),
    )
    monkeypatch.setattr(
        ingest,
        "_dump_dom_with_chrome",
        lambda url, timeout=25: f"<html><body><main>Rendered {url}</main></body></html>",
    )

    spa_doc = fetch_url("https://spa.example.com/")
    assert spa_doc.source_label == "headless-chromium"
    assert "Rendered https://spa.example.com/" in spa_doc.html


def test_cli_tab_and_url_modes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 缺少 target 与 --tab 报参数错误
    with pytest.raises(SystemExit) as exc1:
        cli.main([])
    assert exc1.value.code == 2

    # --tab 与 target 互斥
    with pytest.raises(SystemExit) as exc2:
        cli.main(["./README.md", "--tab"])
    assert exc2.value.code == 2

    copied_texts: list[str] = []
    monkeypatch.setattr(text_output, "copy_text", copied_texts.append)
    monkeypatch.setattr(
        cli,
        "fetch_active_tab",
        lambda browser=None: WebDocument(
            html="<html><head><title>Tab Title</title></head><body><main><p>Tab Body</p></main></body></html>",
            base_url="https://internal.example.com/page",
            title="Tab Title",
            is_selection=True,
            source_label="Google Chrome",
        ),
    )

    cli.main(["--tab", "--browser", "chrome"])
    assert "Tab Body" in copied_texts[-1]
    assert "来源: https://internal.example.com/page" in copied_texts[-1]

    cli.main(["tab"])
    assert "Tab Body" in copied_texts[-1]

    monkeypatch.setattr(
        cli,
        "fetch_url",
        lambda url, use_js=False: WebDocument(
            html="<html><head><title>Web</title></head><body><main><p>Web Content</p></main></body></html>",
            base_url=url,
            title="Web",
            source_label="http",
        ),
    )
    cli.main(["https://example.com/docs"])
    assert "Web Content" in copied_texts[-1]
    assert "上下文统计：" in capsys.readouterr().out
