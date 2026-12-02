import csv
import html
import io
import json
import re
import subprocess
from pathlib import Path

from ctxpack.browser import find_chrome
from ctxpack.models import ContentUnit, ContextBundle
from ctxpack.outputs.artifacts import resolve_artifact_path
from ctxpack.outputs.serializer import format_unit, serialize

_FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$")
_PIPE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$")

_PREVIEW_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>ctxpack 预览 — __TITLE__</title>
<style>
  :root {
    --bg: #0d1117;
    --panel: #161b22;
    --sidebar-bg: #11161d;
    --border: #30363d;
    --text: #e6edf3;
    --muted: #8b949e;
    --accent: #58a6ff;
    --accent-solid: #1f6feb;
    --accent-bg: rgba(88, 166, 255, 0.14);
    --table-head: #1f2630;
    --table-stripe: rgba(255, 255, 255, 0.025);
    --note-bg: rgba(210, 153, 34, 0.12);
    --note-text: #e3b341;
    --sym-nl: #58a6ff;
    --sym-tab: #d2a8ff;
    --l0: #3fb950;
    --l1: #d29922;
    --l2: #58a6ff;
    --l3: #8b949e;
    --img-badge: #bc8cff;
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f6f8fa;
      --panel: #ffffff;
      --sidebar-bg: #f0f3f6;
      --border: #d0d7de;
      --text: #1f2328;
      --muted: #656d76;
      --accent: #0969da;
      --accent-solid: #0969da;
      --accent-bg: rgba(9, 105, 218, 0.1);
      --table-head: #eaeef2;
      --table-stripe: rgba(0, 0, 0, 0.025);
      --note-bg: rgba(154, 103, 0, 0.09);
      --note-text: #9a6700;
      --sym-nl: #0969da;
      --sym-tab: #8250df;
      --l0: #1a7f37;
      --l1: #9a6700;
      --l2: #0969da;
      --l3: #656d76;
      --img-badge: #8250df;
    }
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
    font-size: 13px;
    overflow: hidden;
  }
  .app-shell {
    display: flex;
    flex-direction: column;
    height: 100vh;
    width: 100vw;
  }
  .topbar {
    flex: 0 0 auto;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 9px 16px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  .meta {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .title {
    font-weight: 600;
    font-size: 14px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 28vw;
  }
  .stats {
    color: var(--muted);
    font-size: 12px;
    white-space: nowrap;
  }
  .controls {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .seg {
    display: inline-flex;
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
  }
  .seg button, .tool-btn {
    border: none;
    background: transparent;
    color: var(--muted);
    padding: 5px 10px;
    font-size: 12px;
    cursor: pointer;
    transition: background 0.15s, color 0.15s;
  }
  .seg button + button {
    border-left: 1px solid var(--border);
  }
  .seg button.active {
    background: var(--accent-bg);
    color: var(--accent);
    font-weight: 600;
  }
  .tool-btn {
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text);
  }
  .tool-btn:hover, .seg button:hover {
    background: var(--accent-bg);
    color: var(--accent);
  }
  .primary-btn {
    border: 1px solid var(--accent-solid);
    border-radius: 6px;
    background: var(--accent-solid);
    color: #ffffff;
    padding: 5px 13px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    transition: opacity 0.15s;
  }
  .primary-btn:hover { opacity: 0.9; }
  .workspace {
    flex: 1 1 auto;
    display: flex;
    min-height: 0;
    width: 100%;
  }
  .sidebar {
    flex: 0 0 300px;
    width: 300px;
    display: flex;
    flex-direction: column;
    background: var(--sidebar-bg);
    border-right: 1px solid var(--border);
    min-height: 0;
  }
  .sidebar.collapsed {
    display: none;
  }
  .side-controls {
    padding: 10px 10px 8px;
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .search-input {
    width: 100%;
    padding: 5px 8px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--panel);
    color: var(--text);
    font-size: 12px;
    outline: none;
  }
  .search-input:focus { border-color: var(--accent); }
  .filter-row {
    display: flex;
    gap: 4px;
    flex-wrap: wrap;
  }
  .chip {
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
    border-radius: 999px;
    padding: 2px 8px;
    font-size: 11px;
    cursor: pointer;
  }
  .chip.active {
    background: var(--accent-bg);
    border-color: var(--accent);
    color: var(--accent);
    font-weight: 600;
  }
  .bulk-row {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: var(--muted);
  }
  .bulk-row button {
    border: none;
    background: none;
    color: var(--accent);
    cursor: pointer;
    padding: 0;
    font-size: 11px;
  }
  .tree-scroll {
    flex: 1 1 auto;
    overflow-y: auto;
    padding: 6px 6px 20px;
  }
  .tree-dir-row, .tree-file-row {
    display: flex;
    align-items: center;
    gap: 5px;
    padding: 3px 6px;
    border-radius: 5px;
    cursor: pointer;
    user-select: none;
  }
  .tree-dir-row:hover, .tree-file-row:hover {
    background: var(--accent-bg);
  }
  .tree-children.hidden { display: none; }
  .caret {
    width: 12px;
    text-align: center;
    color: var(--muted);
    font-size: 10px;
    flex: 0 0 12px;
  }
  .tree-label {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 12px;
  }
  .tree-dir-name { font-weight: 600; }
  .tree-file-row.unchecked .tree-label {
    color: var(--muted);
    text-decoration: line-through;
  }
  .tree-file-row.filtered-out { display: none; }
  .badge {
    font-size: 10px;
    padding: 0 5px;
    border-radius: 4px;
    border: 1px solid currentColor;
    flex: 0 0 auto;
    line-height: 1.4;
  }
  .badge-L0 { color: var(--l0); }
  .badge-L1 { color: var(--l1); }
  .badge-L2 { color: var(--l2); }
  .badge-L3 { color: var(--l3); }
  .badge-IMG { color: var(--img-badge); }
  .tree-size {
    font-size: 10px;
    color: var(--muted);
    flex: 0 0 auto;
  }
  .canvas {
    flex: 1 1 auto;
    overflow-y: auto;
    padding: 16px 20px 44px;
    min-width: 0;
  }
  .view-panel {
    display: none;
    width: 100%;
  }
  .view-panel.active { display: block; }
  .unit-card {
    margin-bottom: 14px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel);
    overflow: hidden;
  }
  .unit-card.excluded { display: none; }
  .unit-card.flash {
    outline: 2px solid var(--accent);
  }
  .unit-card.collapsed .unit-body { display: none; }
  .unit-header {
    padding: 8px 14px;
    border-bottom: 1px solid var(--border);
    font-size: 12px;
    color: var(--muted);
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .unit-title-wrap {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .unit-title {
    color: var(--text);
    font-weight: 600;
  }
  .unit-actions {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .mini-btn {
    border: 1px solid var(--border);
    background: transparent;
    color: var(--muted);
    border-radius: 4px;
    padding: 2px 7px;
    font-size: 11px;
    cursor: pointer;
  }
  .mini-btn:hover {
    color: var(--accent);
    border-color: var(--accent);
  }
  .raw-pre {
    margin: 0;
    padding: 12px 14px;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 12.5px;
    line-height: 1.55;
    tab-size: 4;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .code-block-pre {
    background: var(--table-stripe);
    border-top: 1px solid var(--border);
    border-bottom: 1px solid var(--border);
  }
  .table-wrap {
    width: 100%;
    overflow-x: auto;
    border-top: 1px solid var(--border);
    border-bottom: 1px solid var(--border);
  }
  table.data-table {
    width: max-content;
    min-width: 100%;
    border-collapse: collapse;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }
  table.data-table th,
  table.data-table td {
    border: 1px solid var(--border);
    padding: 5px 10px;
    text-align: left;
    vertical-align: top;
    white-space: pre-wrap;
    word-break: break-word;
    max-width: 420px;
  }
  table.data-table thead th {
    background: var(--table-head);
    font-weight: 600;
    position: sticky;
    top: 0;
  }
  table.data-table tbody tr:nth-child(even) {
    background: var(--table-stripe);
  }
  table.data-table tr.table-note td {
    background: var(--note-bg);
    color: var(--note-text);
    font-style: italic;
  }
  .media-preview {
    padding: 12px 14px;
  }
  .media-preview img {
    max-width: 100%;
    max-height: 520px;
    border-radius: 6px;
    border: 1px solid var(--border);
    display: block;
  }
  .compact-box {
    width: 100%;
    padding: 14px 16px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel);
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 12.5px;
    line-height: 1.65;
    white-space: normal;
    word-break: break-all;
  }
  .sym-nl, .sym-tab {
    display: inline-block;
    padding: 0 3px;
    margin: 0 2px;
    border-radius: 3px;
    font-size: 11px;
    user-select: none;
  }
  .sym-nl {
    color: var(--sym-nl);
    background: var(--accent-bg);
  }
  .sym-tab {
    color: var(--sym-tab);
    background: rgba(130, 80, 223, 0.14);
  }
  .empty-state {
    padding: 40px 20px;
    text-align: center;
    color: var(--muted);
    border: 1px dashed var(--border);
    border-radius: 8px;
  }
</style>
</head>
<body>
<div class="app-shell">
  <header class="topbar">
    <div class="meta">
      <button id="btn-sidebar" class="tool-btn" title="显示/隐藏目录侧栏">目录树</button>
      <span class="title">__TITLE__</span>
      <span id="live-stats" class="stats">__STATS__</span>
    </div>
    <div class="controls">
      <div class="seg" role="tablist" aria-label="预览模式">
        <button id="btn-raw" class="active" data-mode="raw" title="快捷键 1">1 原始样貌（表格对齐）</button>
        <button id="btn-compact" data-mode="compact" title="快捷键 2">2 紧凑压缩（替换换行与 Tab）</button>
        <button id="btn-plain" data-mode="plain" title="快捷键 3">3 原始纯文本</button>
      </div>
      <button id="btn-collapse-all" class="tool-btn">折叠全部</button>
      <button id="btn-copy" class="primary-btn">覆盖剪贴板</button>
    </div>
  </header>

  <div class="workspace">
    <aside id="sidebar" class="sidebar">
      <div class="side-controls">
        <input id="tree-search" class="search-input" type="search" placeholder="过滤文件路径..." />
        <div class="filter-row">
          <button class="chip active" data-filter="all">全部</button>
          <button class="chip" data-filter="table">表格</button>
          <button class="chip" data-filter="degraded">降级(L1-L3)</button>
          <button class="chip" data-filter="media">图片</button>
        </div>
        <div class="bulk-row">
          <span><button id="btn-select-all">全选</button> · <button id="btn-select-none">全不选</button></span>
          <span><button id="btn-expand-tree">展开</button> / <button id="btn-collapse-tree">收起</button></span>
        </div>
      </div>
      <div id="tree-root" class="tree-scroll"></div>
    </aside>

    <main id="canvas" class="canvas">
      <section id="panel-raw" class="view-panel active">__RAW_HTML__</section>
      <section id="panel-compact" class="view-panel"><div id="compact-box" class="compact-box"></div></section>
      <section id="panel-plain" class="view-panel"><div class="unit-card"><pre id="plain-pre" class="raw-pre"></pre></div></section>
      <div id="empty-state" class="empty-state" style="display:none;">当前未选中任何文本单元（请在左侧目录树勾选需要打包的文件）</div>
    </main>
  </div>
</div>

  <script id="raw-payload" type="application/json">__RAW_JSON__</script>
  <script id="preview-items" type="application/json">__ITEMS_JSON__</script>
  <script>
    const fullRawText = JSON.parse(document.getElementById("raw-payload").textContent || '""');
    const items = JSON.parse(document.getElementById("preview-items").textContent || "[]");
    const plainPre = document.getElementById("plain-pre");
    const compactBox = document.getElementById("compact-box");
    const liveStats = document.getElementById("live-stats");
    const emptyState = document.getElementById("empty-state");
    const btnCopy = document.getElementById("btn-copy");
    const sidebar = document.getElementById("sidebar");
    const treeRoot = document.getElementById("tree-root");
    const treeSearch = document.getElementById("tree-search");

    let currentMode = "raw";
    let currentFilter = "all";
    let searchQuery = "";
    let allCardsCollapsed = false;

    const selected = new Map(items.map((item) => [item.id, true]));
    const itemById = new Map(items.map((item) => [item.id, item]));

    function buildCompactText(text) {
      return text.replace(/\r\n|\r|\n/g, " ↵ ").replace(/\t/g, " ⇥ ");
    }

    function estimateTokens(text) {
      if (!text) return 0;
      let cjk = 0;
      for (let i = 0; i < text.length; i++) {
        const code = text.charCodeAt(i);
        if (code >= 0x4e00 && code <= 0x9fff) cjk++;
      }
      return Math.max(1, Math.round(cjk + (text.length - cjk) / 4));
    }

    function getActiveSerializedText() {
      const checkedUnits = items.filter((it) => it.kind === "unit" && selected.get(it.id));
      if (checkedUnits.length === 0) return "";
      if (checkedUnits.length === items.filter((it) => it.kind === "unit").length) {
        return fullRawText;
      }
      if (checkedUnits.length === 1 && !checkedUnits[0].summaryNote) {
        return checkedUnits[0].rawContent;
      }
      return checkedUnits.map((u) => u.serialized).join("\n\n---\n\n");
    }

    function renderCompactDom(text) {
      const frag = document.createDocumentFragment();
      const normalized = text.replace(/\r\n|\r/g, "\n");
      let buffer = "";
      const flush = () => {
        if (buffer) {
          frag.appendChild(document.createTextNode(buffer));
          buffer = "";
        }
      };
      for (let i = 0; i < normalized.length; i++) {
        const ch = normalized[i];
        if (ch === "\n") {
          flush();
          const span = document.createElement("span");
          span.className = "sym-nl";
          span.textContent = "↵";
          frag.appendChild(span);
          frag.appendChild(document.createTextNode(" "));
        } else if (ch === "\t") {
          flush();
          const span = document.createElement("span");
          span.className = "sym-tab";
          span.textContent = "⇥";
          frag.appendChild(span);
          frag.appendChild(document.createTextNode(" "));
        } else {
          buffer += ch;
        }
      }
      flush();
      compactBox.replaceChildren(frag);
    }

    function itemMatchesFilter(item) {
      if (searchQuery && !item.path.toLowerCase().includes(searchQuery)) return false;
      if (currentFilter === "table") return item.isTable;
      if (currentFilter === "degraded") return item.isDegraded;
      if (currentFilter === "media") return item.kind === "media";
      return true;
    }

    function formatShortSize(chars) {
      if (chars < 1000) return chars + "c";
      return (chars / 1000).toFixed(1) + "k";
    }

    function buildTreeModel() {
      const root = { dirs: new Map(), files: [] };
      for (const item of items) {
        const normPath = (item.path || item.title).replace(/^\/+/, "");
        const parts = normPath.split("/").filter(Boolean);
        if (parts.length <= 1) {
          root.files.push({ name: parts[0] || item.title, item });
        } else {
          let cursor = root;
          for (let i = 0; i < parts.length - 1; i++) {
            const seg = parts[i];
            if (!cursor.dirs.has(seg)) {
              cursor.dirs.set(seg, { dirs: new Map(), files: [] });
            }
            cursor = cursor.dirs.get(seg);
          }
          cursor.files.push({ name: parts[parts.length - 1], item });
        }
      }
      return root;
    }

    function collectDescendantIds(node) {
      const ids = node.files.map((f) => f.item.id);
      for (const child of node.dirs.values()) {
        ids.push(...collectDescendantIds(child));
      }
      return ids;
    }

    const dirCheckboxes = [];

    function renderTree() {
      dirCheckboxes.length = 0;
      const model = buildTreeModel();

      const buildNodeEl = (node, depth) => {
        const frag = document.createDocumentFragment();
        const sortedDirs = [...node.dirs.entries()].sort((a, b) => a[0].localeCompare(b[0]));
        for (const [dirName, childNode] of sortedDirs) {
          const descIds = collectDescendantIds(childNode);
          const dirWrap = document.createElement("div");
          const row = document.createElement("div");
          row.className = "tree-dir-row";
          row.style.paddingLeft = (6 + depth * 14) + "px";

          const caret = document.createElement("span");
          caret.className = "caret";
          caret.textContent = "▾";

          const cb = document.createElement("input");
          cb.type = "checkbox";
          dirCheckboxes.push({ cb, descIds });
          cb.addEventListener("click", (e) => e.stopPropagation());
          cb.addEventListener("change", () => {
            for (const id of descIds) selected.set(id, cb.checked);
            syncAllState();
          });

          const label = document.createElement("span");
          label.className = "tree-label tree-dir-name";
          label.textContent = dirName + "/";

          const childrenEl = document.createElement("div");
          childrenEl.className = "tree-children";
          childrenEl.appendChild(buildNodeEl(childNode, depth + 1));

          row.addEventListener("click", () => {
            const hidden = childrenEl.classList.toggle("hidden");
            caret.textContent = hidden ? "▸" : "▾";
          });

          row.append(caret, cb, label);
          dirWrap.append(row, childrenEl);
          frag.appendChild(dirWrap);
        }

        const sortedFiles = [...node.files].sort((a, b) => a.name.localeCompare(b.name));
        for (const entry of sortedFiles) {
          const { name, item } = entry;
          const row = document.createElement("div");
          row.className = "tree-file-row";
          row.dataset.itemId = item.id;
          row.style.paddingLeft = (6 + depth * 14) + "px";

          const spacer = document.createElement("span");
          spacer.className = "caret";
          spacer.textContent = "";

          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = !!selected.get(item.id);
          cb.addEventListener("click", (e) => e.stopPropagation());
          cb.addEventListener("change", () => {
            selected.set(item.id, cb.checked);
            syncAllState();
          });

          const label = document.createElement("span");
          label.className = "tree-label";
          label.title = item.path;
          label.textContent = name;

          const badge = document.createElement("span");
          const bKey = item.kind === "media" ? "IMG" : item.fidelity;
          badge.className = "badge badge-" + bKey;
          badge.textContent = bKey;

          const sz = document.createElement("span");
          sz.className = "tree-size";
          sz.textContent = item.kind === "media" ? "" : formatShortSize(item.chars);

          row.addEventListener("click", () => {
            if (!selected.get(item.id)) {
              selected.set(item.id, true);
              syncAllState();
            }
            if (currentMode !== "raw") setMode("raw");
            const card = document.getElementById("card-" + item.id);
            if (card) {
              card.classList.remove("collapsed");
              card.scrollIntoView({ behavior: "smooth", block: "start" });
              card.classList.add("flash");
              setTimeout(() => card.classList.remove("flash"), 900);
            }
          });

          row.append(spacer, cb, label, badge, sz);
          frag.appendChild(row);
        }
        return frag;
      };

      treeRoot.replaceChildren(buildNodeEl(model, 0));
    }

    function syncAllState() {
      for (const row of treeRoot.querySelectorAll(".tree-file-row")) {
        const id = row.dataset.itemId;
        const item = itemById.get(id);
        const isChecked = !!selected.get(id);
        row.querySelector("input[type=checkbox]").checked = isChecked;
        row.classList.toggle("unchecked", !isChecked);
        row.classList.toggle("filtered-out", item ? !itemMatchesFilter(item) : false);
      }

      for (const { cb, descIds } of dirCheckboxes) {
        const checkedCnt = descIds.filter((id) => selected.get(id)).length;
        cb.checked = checkedCnt === descIds.length && descIds.length > 0;
        cb.indeterminate = checkedCnt > 0 && checkedCnt < descIds.length;
      }

      for (const item of items) {
        const card = document.getElementById("card-" + item.id);
        if (!card) continue;
        const visible = !!selected.get(item.id) && itemMatchesFilter(item);
        card.classList.toggle("excluded", !visible);
      }

      const activeText = getActiveSerializedText();
      plainPre.textContent = activeText;
      renderCompactDom(activeText);

      const checkedCount = items.filter((it) => selected.get(it.id)).length;
      const checkedUnits = items.filter((it) => it.kind === "unit" && selected.get(it.id)).length;
      emptyState.style.display = checkedUnits === 0 && currentMode !== "raw" ? "block" : "none";

      liveStats.textContent =
        `已选 ${checkedCount}/${items.length} 项 · ${activeText.length.toLocaleString()} 字符 · 约 ${estimateTokens(activeText).toLocaleString()} tokens`;
    }

    function setMode(mode) {
      currentMode = mode;
      for (const id of ["raw", "compact", "plain"]) {
        document.getElementById("panel-" + id).classList.toggle("active", id === mode);
        document.getElementById("btn-" + id).classList.toggle("active", id === mode);
      }
      syncAllState();
    }

    renderTree();
    syncAllState();

    for (const btn of document.querySelectorAll(".seg button")) {
      btn.addEventListener("click", () => setMode(btn.dataset.mode));
    }

    for (const chip of document.querySelectorAll(".chip")) {
      chip.addEventListener("click", () => {
        currentFilter = chip.dataset.filter;
        for (const c of document.querySelectorAll(".chip")) c.classList.toggle("active", c === chip);
        syncAllState();
      });
    }

    treeSearch.addEventListener("input", () => {
      searchQuery = treeSearch.value.trim().toLowerCase();
      syncAllState();
    });

    document.getElementById("btn-sidebar").addEventListener("click", () => {
      sidebar.classList.toggle("collapsed");
    });

    document.getElementById("btn-select-all").addEventListener("click", () => {
      for (const item of items) selected.set(item.id, true);
      syncAllState();
    });

    document.getElementById("btn-select-none").addEventListener("click", () => {
      for (const item of items) selected.set(item.id, false);
      syncAllState();
    });

    document.getElementById("btn-expand-tree").addEventListener("click", () => {
      for (const el of treeRoot.querySelectorAll(".tree-children")) el.classList.remove("hidden");
      for (const c of treeRoot.querySelectorAll(".tree-dir-row .caret")) c.textContent = "▾";
    });

    document.getElementById("btn-collapse-tree").addEventListener("click", () => {
      for (const el of treeRoot.querySelectorAll(".tree-children")) el.classList.add("hidden");
      for (const c of treeRoot.querySelectorAll(".tree-dir-row .caret")) c.textContent = "▸";
    });

    document.getElementById("btn-collapse-all").addEventListener("click", (e) => {
      allCardsCollapsed = !allCardsCollapsed;
      for (const card of document.querySelectorAll("#panel-raw .unit-card")) {
        card.classList.toggle("collapsed", allCardsCollapsed);
      }
      e.target.textContent = allCardsCollapsed ? "展开全部" : "折叠全部";
    });

    for (const btn of document.querySelectorAll("[data-toggle-card]")) {
      btn.addEventListener("click", () => {
        const card = document.getElementById("card-" + btn.dataset.toggleCard);
        if (card) card.classList.toggle("collapsed");
      });
    }

    for (const btn of document.querySelectorAll("[data-exclude-card]")) {
      btn.addEventListener("click", () => {
        selected.set(btn.dataset.excludeCard, false);
        syncAllState();
      });
    }

    document.addEventListener("keydown", (e) => {
      if (document.activeElement === treeSearch) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "1") setMode("raw");
      else if (e.key === "2") setMode("compact");
      else if (e.key === "3") setMode("plain");
      else if (e.key === "Escape") window.close();
    });

    async function copyToClipboardWithFallback(text) {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        try {
          await navigator.clipboard.writeText(text);
          return true;
        } catch (_err) {
          // fallback below for restricted file:// contexts
        }
      }
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    }

    btnCopy.addEventListener("click", async () => {
      const baseText = getActiveSerializedText();
      const payload = currentMode === "compact" ? buildCompactText(baseText) : baseText;
      const orig = btnCopy.textContent;
      if (!payload) {
        btnCopy.textContent = "未选中文本";
        setTimeout(() => { btnCopy.textContent = orig; }, 1200);
        return;
      }
      const ok = await copyToClipboardWithFallback(payload);
      btnCopy.textContent = ok ? `✓ 已覆盖 (${payload.length.toLocaleString()}字)` : "复制失败";
      setTimeout(() => { btnCopy.textContent = orig; }, 1600);
    });
  </script>
</body>
</html>
"""


def _render_delimited_table_html(text: str, *, delimiter: str = ",") -> str:
    """将 CSV/TSV（含 # 省略注释行）渲染为列严格对齐的 HTML table。"""
    entries: list[tuple[str, list[str] | str]] = []
    chunk: list[str] = []

    def flush_chunk() -> None:
        if not chunk:
            return
        parsed = list(csv.reader(io.StringIO("\n".join(chunk), newline=""), delimiter=delimiter))
        for row in parsed:
            entries.append(("row", row))
        chunk.clear()

    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            flush_chunk()
            entries.append(("note", line))
        else:
            chunk.append(line)
    flush_chunk()

    data_rows = [item for kind, item in entries if kind == "row" and isinstance(item, list)]
    if not data_rows:
        return f'<pre class="raw-pre">{html.escape(text)}</pre>'

    max_cols = max((len(r) for r in data_rows), default=1)
    header_done = False
    head_html = ""
    body_rows: list[str] = []

    for kind, item in entries:
        if kind == "note":
            body_rows.append(
                f'<tr class="table-note"><td colspan="{max_cols}">{html.escape(str(item))}</td></tr>'
            )
            continue

        assert isinstance(item, list)
        padded = item + [""] * (max_cols - len(item))
        if not header_done:
            header_done = True
            ths = "".join(f"<th>{html.escape(c)}</th>" for c in padded)
            head_html = f"<thead><tr>{ths}</tr></thead>"
        else:
            tds = "".join(f"<td>{html.escape(c)}</td>" for c in padded)
            body_rows.append(f"<tr>{tds}</tr>")

    return (
        '<div class="table-wrap">'
        f'<table class="data-table">{head_html}<tbody>{"".join(body_rows)}</tbody></table>'
        "</div>"
    )


def _split_pipe_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _render_pipe_table_html(lines: list[str]) -> str:
    headers = _split_pipe_row(lines[0])
    rows = [_split_pipe_row(line) for line in lines[2:]]
    max_cols = max([len(headers), *(len(r) for r in rows)])
    headers += [""] * (max_cols - len(headers))
    ths = "".join(f"<th>{html.escape(c)}</th>" for c in headers)
    trs: list[str] = []
    for row in rows:
        padded = row + [""] * (max_cols - len(row))
        tds = "".join(f"<td>{html.escape(c)}</td>" for c in padded)
        trs.append(f"<tr>{tds}</tr>")
    return (
        '<div class="table-wrap">'
        f'<table class="data-table"><thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table>'
        "</div>"
    )


def _render_markdown_raw_html(content: str) -> str:
    """原始样貌下保留非表格 Markdown 原样，并将围栏 CSV/TSV 与管道表格渲染为对齐网格。"""
    lines = content.splitlines()
    segments: list[str] = []
    prose_buf: list[str] = []

    def flush_prose() -> None:
        if prose_buf:
            segments.append(f'<pre class="raw-pre">{html.escape("\n".join(prose_buf))}</pre>')
            prose_buf.clear()

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            flush_prose()
            fence_char = fence_match.group(1)[0]
            fence_len = len(fence_match.group(1))
            lang = fence_match.group(2).strip().split()[0].lower() if fence_match.group(2).strip() else ""
            code_lines: list[str] = []
            j = i + 1
            while j < n:
                close_match = _FENCE_OPEN_RE.match(lines[j])
                if (
                    close_match
                    and close_match.group(1)[0] == fence_char
                    and len(close_match.group(1)) >= fence_len
                    and not close_match.group(2).strip()
                ):
                    break
                code_lines.append(lines[j])
                j += 1

            inner = "\n".join(code_lines)
            if lang in ("csv", "tsv"):
                segments.append(_render_delimited_table_html(inner, delimiter="\t" if lang == "tsv" else ","))
            else:
                block = "\n".join(lines[i : min(n, j + 1)])
                segments.append(f'<pre class="raw-pre code-block-pre">{html.escape(block)}</pre>')
            i = j + 1
            continue

        if (
            "|" in line
            and i + 1 < n
            and _PIPE_SEP_RE.match(lines[i + 1])
            and "|" in lines[i + 1]
        ):
            flush_prose()
            tbl_lines = [line, lines[i + 1]]
            j = i + 2
            while j < n and "|" in lines[j] and lines[j].strip():
                tbl_lines.append(lines[j])
                j += 1
            segments.append(_render_pipe_table_html(tbl_lines))
            i = j
            continue

        prose_buf.append(line)
        i += 1

    flush_prose()
    return "".join(segments) if segments else '<pre class="raw-pre"></pre>'


def _unit_is_table(unit: ContentUnit) -> bool:
    if unit.code_lang in ("csv", "tsv"):
        return True
    if unit.source_path and unit.source_path.suffix.lower() in (".csv", ".tsv", ".xlsx", ".parquet"):
        return True
    if "```csv" in unit.content or "```tsv" in unit.content:
        return True
    return any(_PIPE_SEP_RE.match(line) for line in unit.content.splitlines())


def _render_unit_raw_card(unit: ContentUnit, item_id: str) -> str:
    if unit.format == "code" and unit.code_lang in ("csv", "tsv"):
        body_html = _render_delimited_table_html(
            unit.content,
            delimiter="\t" if unit.code_lang == "tsv" else ",",
        )
    elif unit.format == "markdown" or unit.code_lang == "markdown":
        body_html = _render_markdown_raw_html(unit.content)
    else:
        body_html = f'<pre class="raw-pre">{html.escape(unit.content)}</pre>'

    note_html = f"<span>{html.escape(unit.summary_note)}</span>" if unit.summary_note else ""
    badge_html = f'<span class="badge badge-{unit.fidelity}">{unit.fidelity}</span>'
    return (
        f'<div id="card-{item_id}" class="unit-card">'
        f'<div class="unit-header">'
        f'<div class="unit-title-wrap">{badge_html}<span class="unit-title">{html.escape(unit.title)}</span>{note_html}</div>'
        f'<div class="unit-actions">'
        f'<button class="mini-btn" data-toggle-card="{item_id}">折叠</button>'
        f'<button class="mini-btn" data-exclude-card="{item_id}">排除</button>'
        f"</div>"
        f"</div>"
        f'<div class="unit-body">{body_html}</div>'
        "</div>"
    )


def _render_media_card(item_id: str, rel_path: str, disk_path: Path) -> str:
    return (
        f'<div id="card-{item_id}" class="unit-card">'
        f'<div class="unit-header">'
        f'<div class="unit-title-wrap"><span class="badge badge-IMG">IMG</span><span class="unit-title">{html.escape(rel_path)}</span><span>{html.escape(str(disk_path))}</span></div>'
        f'<div class="unit-actions">'
        f'<button class="mini-btn" data-toggle-card="{item_id}">折叠</button>'
        f'<button class="mini-btn" data-exclude-card="{item_id}">排除</button>'
        f"</div>"
        f"</div>"
        f'<div class="unit-body media-preview"><img src="{html.escape(disk_path.as_uri())}" alt="{html.escape(rel_path)}" /></div>'
        "</div>"
    )


def render_preview_html(bundle: ContextBundle) -> str:
    raw_text = serialize(bundle)
    cards: list[str] = []
    preview_items: list[dict[str, object]] = []

    for idx, unit in enumerate(bundle.units):
        item_id = f"unit-{idx}"
        display_path = (
            "00_目录总览.md"
            if unit.relative_path == "."
            else (unit.relative_path or (unit.source_path.name if unit.source_path else unit.title))
        )
        cards.append(_render_unit_raw_card(unit, item_id))
        preview_items.append(
            {
                "id": item_id,
                "kind": "unit",
                "path": display_path,
                "title": unit.title,
                "role": unit.role,
                "fidelity": unit.fidelity,
                "chars": len(unit.content),
                "summaryNote": unit.summary_note,
                "rawContent": unit.content,
                "serialized": format_unit(unit),
                "isTable": _unit_is_table(unit),
                "isDegraded": unit.fidelity != "L0",
            }
        )

    seen_media: set[Path] = set()
    media_idx = 0
    for unit in bundle.units:
        for res in unit.resources:
            if res.kind != "media" or not res.exists or res.resolved_path in seen_media:
                continue
            seen_media.add(res.resolved_path)
            item_id = f"media-{media_idx}"
            media_idx += 1
            rel_path = res.raw_ref
            cards.append(_render_media_card(item_id, rel_path, res.resolved_path))
            preview_items.append(
                {
                    "id": item_id,
                    "kind": "media",
                    "path": rel_path,
                    "title": res.resolved_path.name,
                    "role": "media",
                    "fidelity": "IMG",
                    "chars": 0,
                    "summaryNote": "",
                    "rawContent": "",
                    "serialized": "",
                    "isTable": False,
                    "isDegraded": False,
                }
            )

    stats = bundle.metadata.get("stats") or {}
    est_tokens = stats.get("estimated_tokens", max(1, len(raw_text) // 4) if raw_text else 0)
    stats_text = f"已选 {len(preview_items)}/{len(preview_items)} 项 · {len(raw_text):,} 字符 · 约 {est_tokens:,} tokens"
    raw_json = json.dumps(raw_text, ensure_ascii=False).replace("</", "<\\/")
    items_json = json.dumps(preview_items, ensure_ascii=False).replace("</", "<\\/")

    return (
        _PREVIEW_TEMPLATE.replace("__TITLE__", html.escape(bundle.title))
        .replace("__STATS__", html.escape(stats_text))
        .replace("__RAW_HTML__", "".join(cards))
        .replace("__RAW_JSON__", raw_json)
        .replace("__ITEMS_JSON__", items_json)
    )


def open_preview_canvas(bundle: ContextBundle) -> Path:
    """生成交互式目录树预览工作台 HTML 并以独立全屏/大窗模式展示。"""
    preview_path = resolve_artifact_path(bundle, ".preview.html")
    preview_path.write_text(render_preview_html(bundle), encoding="utf-8")

    try:
        browser_bin = find_chrome()
        subprocess.Popen(
            [browser_bin, f"--app={preview_path.as_uri()}", "--start-maximized"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (RuntimeError, OSError):
        subprocess.run(["open", str(preview_path)], check=False)

    return preview_path
