// ══════════════════════════════════════════════════
// FILE EXPLORER MODULE
// ══════════════════════════════════════════════════

const Explorer = (() => {
  // ─── State ──────────────────────────────────
  let currentPath = null;
  let historyStack = [];
  let historyIndex = -1;
  let viewMode = "grid"; // 'grid' | 'list'
  let selectedEntry = null;
  let currentEntries = [];
  let selectedPaths = new Set();
  let isSearchMode = false;
  let bookmarks = [];

  // ─── DOM refs ───────────────────────────────
  const el = (id) => document.getElementById(id);

  // ─── Init ───────────────────────────────────
  async function init() {
    await loadCommonFolders();
    await loadBookmarks();
    await loadRecentFolders();
    await navigate("~");
  }

  // ─── Navigation ─────────────────────────────
  async function navigate(path, addToHistory = true) {
    const expanded = path === "~" ? await getHomePath() : path;

    if (addToHistory) {
      // Trim forward history
      historyStack = historyStack.slice(0, historyIndex + 1);
      historyStack.push(expanded);
      historyIndex = historyStack.length - 1;
    }

    currentPath = expanded;
    updateNavButtons();
    updateBreadcrumb(expanded);
    isSearchMode = false;

    // Remove search banner if present
    const banner = document.querySelector(".search-results-banner");
    if (banner) banner.remove();

    await browseDirectory(expanded);
    await recordRecent(expanded);
    await loadRecentFolders();
    highlightActiveSidebarItem(expanded);
  }

  async function getHomePath() {
    try {
      const data = await apiFetch("/api/browse/common-folders");
      return data["Home"]?.path || "~";
    } catch {
      return "~";
    }
  }

  function goBack() {
    if (historyIndex > 0) {
      historyIndex--;
      navigate(historyStack[historyIndex], false);
    }
  }

  function goForward() {
    if (historyIndex < historyStack.length - 1) {
      historyIndex++;
      navigate(historyStack[historyIndex], false);
    }
  }

  function goUp() {
    if (!currentPath || currentPath === "/") return;
    const parts = currentPath.split("/").filter(Boolean);
    const parent = parts.length <= 1 ? "/" : "/" + parts.slice(0, -1).join("/");
    navigate(parent);
  }

  function updateNavButtons() {
    el("explorerBack").disabled = historyIndex <= 0;
    el("explorerForward").disabled = historyIndex >= historyStack.length - 1;
  }

  // ─── Breadcrumb ─────────────────────────────
  function updateBreadcrumb(path) {
    const crumb = el("explorerBreadcrumb");
    const parts = path.split("/").filter(Boolean);
    let html = `<span class="breadcrumb-item" data-path="/">/ root</span>`;
    let built = "";
    parts.forEach((part, i) => {
      built += "/" + part;
      const p = built;
      const isCurrent = i === parts.length - 1;
      html += `<span class="breadcrumb-sep">/</span>`;
      html += `<span class="breadcrumb-item ${isCurrent ? "current" : ""}" data-path="${escapeAttr(p)}">${escapeHtml(part)}</span>`;
    });
    crumb.innerHTML = html;
    crumb.querySelectorAll(".breadcrumb-item:not(.current)").forEach((item) => {
      item.addEventListener("click", () => navigate(item.dataset.path));
    });
    // Scroll to end
    crumb.scrollLeft = crumb.scrollWidth;
  }

  // ─── Browse ─────────────────────────────────
  async function browseDirectory(path) {
    showLoading();
    try {
      const showHidden = el("explorerShowHidden").checked;
      const sortBy = el("explorerSort").value;
      const params = new URLSearchParams({
        path,
        show_hidden: showHidden,
        sort_by: sortBy,
      });
      const data = await apiFetch(`/api/browse?${params}`);
      renderEntries(data.entries, data);
    } catch (err) {
      showError(`Cannot browse: ${err.message}`);
    }
  }

  function renderEntries(entries, meta = {}) {
    const container = el("explorerFiles");
    const status = el("explorerStatusText");
    currentEntries = entries || [];
    selectedPaths.clear();
    updateBulkBar();

    if (meta.path) {
      status.textContent = `${meta.dirs || 0} folders, ${meta.files || 0} files · ${meta.path}`;
    }

    if (!entries || entries.length === 0) {
      container.innerHTML = `<div class="explorer-empty">
                <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
                <p>This folder is empty</p>
            </div>`;
      return;
    }

    if (viewMode === "grid") renderGrid(entries, container);
    else renderList(entries, container);
  }

  function updateBulkBar() {
    const bar = el("explorerBulkBar");
    const countEl = el("explorerBulkCount");
    if (!bar) return;
    if (selectedPaths.size > 0) {
      bar.style.display = "flex";
      if (countEl) countEl.textContent = `${selectedPaths.size} selected`;
    } else {
      bar.style.display = "none";
    }
  }

  function togglePathSelection(path, checked, itemEl) {
    if (checked) selectedPaths.add(path);
    else selectedPaths.delete(path);
    if (itemEl) itemEl.classList.toggle("bulk-selected", checked);
    updateBulkBar();
  }

  function toggleSelectAll() {
    if (!currentEntries.length) return;
    const allSelected = selectedPaths.size === currentEntries.length;
    selectedPaths.clear();
    document.querySelectorAll(".file-select-check").forEach((cb) => {
      cb.checked = !allSelected;
      const row = cb.closest(".file-card, .file-list-row");
      if (row) row.classList.toggle("bulk-selected", !allSelected);
      if (!allSelected && cb.dataset.path) selectedPaths.add(cb.dataset.path);
    });
    updateBulkBar();
  }

  function clearSelection() {
    selectedPaths.clear();
    document.querySelectorAll(".file-select-check").forEach((cb) => {
      cb.checked = false;
      cb.closest(".file-card, .file-list-row")?.classList.remove("bulk-selected");
    });
    updateBulkBar();
  }

  async function bulkCompress() {
    if (!selectedPaths.size) return;
    const paths = Array.from(selectedPaths);
    const defaultOut = `${currentPath || "~"}/archive_${Date.now()}.zip`;
    const output = prompt("Output archive path:", defaultOut);
    if (!output) return;
    try {
      await apiFetch("/api/fileop/compress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: paths[0], sources: paths, output }),
      });
      showToast(`Compressed ${paths.length} item(s)`);
      clearSelection();
      browseDirectory(currentPath);
    } catch (e) {
      showToast(e.message || "Compress failed", "error");
    }
  }

  async function bulkMove() {
    if (!selectedPaths.size) return;
    const paths = Array.from(selectedPaths);
    const target = prompt("Move selected items to directory:", currentPath || "~");
    if (!target) return;
    try {
      const data = await apiFetch("/api/fileop/batch-move-paths", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths, target }),
      });
      showToast(data.message || `Moved ${paths.length} item(s)`);
      clearSelection();
      browseDirectory(currentPath);
    } catch (e) {
      showToast(e.message || "Move failed", "error");
    }
  }

  async function bulkTrash() {
    if (!selectedPaths.size) return;
    const paths = Array.from(selectedPaths);
    if (!confirm(`Move ${paths.length} selected item(s) to Trash?`)) return;
    try {
      const data = await apiFetch("/api/fileop/batch-trash", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths }),
      });
      showToast(data.message || `Trashed ${paths.length} item(s)`);
      clearSelection();
      browseDirectory(currentPath);
    } catch (e) {
      showToast(e.message || "Trash failed", "error");
    }
  }

  function renderGrid(entries, container) {
    const grid = document.createElement("div");
    grid.className = "files-grid";
    entries.forEach((entry) => {
      const card = document.createElement("div");
      card.className = `file-card ${entry.is_dir ? "dir-card" : ""}`;
      const icon = entry.is_dir ? "📁" : getFileIcon(entry.name);
      const size = entry.is_dir
        ? ""
        : `<div class="file-size">${escapeHtml(entry.size_formatted || formatSize(entry.size))}</div>`;
      card.innerHTML = `<input type="checkbox" class="file-select-check" data-path="${escapeAttr(entry.path)}" title="Select"><div class="file-icon">${icon}</div><div class="file-name">${escapeHtml(entry.name)}</div>${size}`;
      const cb = card.querySelector(".file-select-check");
      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", (e) => togglePathSelection(entry.path, e.target.checked, card));
      card.addEventListener("click", () => onEntryClick(entry, card));
      card.addEventListener("dblclick", () => onEntryDblClick(entry));
      grid.appendChild(card);
    });
    container.innerHTML = "";
    container.appendChild(grid);
  }

  function renderList(entries, container) {
    const wrap = document.createElement("div");
    wrap.className = "files-list";
    const header = document.createElement("div");
    header.className = "list-header";
    header.innerHTML = `<span></span><span>Name</span><span>Size</span><span>Modified</span><span>Permissions</span>`;
    wrap.appendChild(header);
    entries.forEach((entry) => {
      const row = document.createElement("div");
      row.className = "file-list-row";
      const icon = entry.is_dir ? "📁" : getFileIcon(entry.name);
      const size = entry.is_dir
        ? "—"
        : entry.size_formatted || formatSize(entry.size);
      const mod = entry.modified
        ? new Date(entry.modified).toLocaleDateString()
        : "—";
      const perms = entry.permissions || "";
      row.innerHTML = `
                <span class="row-icon"><input type="checkbox" class="file-select-check" data-path="${escapeAttr(entry.path)}" title="Select"> ${icon}</span>
                <span class="row-name">${escapeHtml(entry.name)}</span>
                <span class="row-size">${escapeHtml(size)}</span>
                <span class="row-modified">${escapeHtml(mod)}</span>
                <span class="row-perms">${escapeHtml(perms)}</span>`;
      const cb = row.querySelector(".file-select-check");
      cb.addEventListener("click", (e) => e.stopPropagation());
      cb.addEventListener("change", (e) => togglePathSelection(entry.path, e.target.checked, row));
      row.addEventListener("click", () => onEntryClick(entry, row));
      row.addEventListener("dblclick", () => onEntryDblClick(entry));
      wrap.appendChild(row);
    });
    container.innerHTML = "";
    container.appendChild(wrap);
  }

  function onEntryClick(entry, el_) {
    // Deselect all
    document
      .querySelectorAll(".file-card.selected, .file-list-row.selected")
      .forEach((e) => e.classList.remove("selected"));
    el_.classList.add("selected");
    selectedEntry = entry;
    if (isSearchMode) {
      // In search mode, single-click opens the file or navigates to directory
      onEntryDblClick(entry);
    } else {
      showInfoPanel(entry);
    }
  }

  function onEntryDblClick(entry) {
    if (entry.is_dir) {
      navigate(entry.path);
    } else {
      openFile(entry.path);
    }
  }

  // ─── Info Panel ─────────────────────────────
  function showInfoPanel(entry) {
    el("infoPanelEmpty").style.display = "none";
    el("infoPanelContent").style.display = "block";
    const icon = entry.is_dir ? "📁" : getFileIcon(entry.name);
    const rows = [
      ["Type", entry.is_dir ? "Directory" : entry.extension || "File"],
      [
        "Size",
        entry.is_dir ? "—" : entry.size_formatted || formatSize(entry.size),
      ],
      ["Owner", entry.owner || "—"],
      ["Perms", entry.permissions || "—"],
      [
        "Modified",
        entry.modified ? new Date(entry.modified).toLocaleString() : "—",
      ],
      [
        "Created",
        entry.created ? new Date(entry.created).toLocaleString() : "—",
      ],
      ["Path", entry.path],
    ];
    const tableRows = rows
      .map(
        ([k, v]) => `<tr><td>${k}</td><td>${escapeHtml(String(v))}</td></tr>`,
      )
      .join("");

    const safeAttrPath = escapeAttr(entry.path);
    const actions = entry.is_dir
      ? `<button class="info-action-btn" data-exp-action="navigate" data-exp-path="${safeAttrPath}">📂 Open</button>
               <button class="info-action-btn" data-exp-action="chat" data-exp-msg="${escapeAttr("Browse " + entry.path)}">💬 Chat</button>`
      : `<button class="info-action-btn" data-exp-action="open" data-exp-path="${safeAttrPath}">🚀 Open</button>
               <button class="info-action-btn" data-exp-action="preview" data-exp-path="${safeAttrPath}">👁️ Preview</button>
               <button class="info-action-btn" data-exp-action="chat" data-exp-msg="${escapeAttr("Show metadata for " + entry.path)}">ℹ️ Info</button>
               <button class="info-action-btn" data-exp-action="chat" data-exp-msg="${escapeAttr("Copy " + entry.path + " to ...")}">📋 Copy</button>
               <button class="info-action-btn danger" data-exp-action="chat" data-exp-msg="${escapeAttr("Delete " + entry.path)}">🗑️ Delete</button>`;

    el("infoPanelContent").innerHTML = `
            <div class="info-panel-icon">${icon}</div>
            <div class="info-panel-name">${escapeHtml(entry.name)}</div>
            <div class="info-panel-actions">${actions}</div>
            <table class="info-meta-table">${tableRows}</table>
            <div id="filePreviewArea"></div>`;
  }

  function hideInfoPanel() {
    el("infoPanelEmpty").style.display = "";
    el("infoPanelContent").style.display = "none";
    selectedEntry = null;
  }

  // ─── Quick access sidebar ────────────────────
  async function loadCommonFolders() {
    try {
      const data = await apiFetch("/api/browse/common-folders");
      const container = el("commonFolders");
      container.innerHTML = "";
      const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`;
      Object.entries(data).forEach(([name, info]) => {
        if (!info.exists) return;
        const item = document.createElement("div");
        item.className = "sidebar-folder-item";
        item.innerHTML = `${folderSvg}<span class="folder-name">${escapeHtml(name)}</span>`;
        item.dataset.path = info.path;
        item.addEventListener("click", () => navigate(info.path));
        container.appendChild(item);
      });
    } catch {}
  }

  async function loadBookmarks() {
    try {
      bookmarks = await apiFetch("/api/bookmarks");
      renderBookmarks();
    } catch {}
  }

  function renderBookmarks() {
    const container = el("bookmarkList");
    el("bookmarkCount").textContent = bookmarks.length;
    if (bookmarks.length === 0) {
      container.innerHTML = `<div style="padding:6px 14px;font-size:0.75rem;color:var(--text-muted)">No bookmarks yet</div>`;
      return;
    }
    const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/></svg>`;
    container.innerHTML = "";
    bookmarks.forEach((path) => {
      const name = path.split("/").pop() || path;
      const item = document.createElement("div");
      item.className = "sidebar-folder-item";
      item.innerHTML = `${folderSvg}<span class="folder-name" title="${escapeAttr(path)}">${escapeHtml(name)}</span>
                <button class="folder-remove" title="Remove bookmark">✕</button>`;
      item.addEventListener("click", (e) => {
        if (!e.target.classList.contains("folder-remove")) navigate(path);
      });
      item
        .querySelector(".folder-remove")
        .addEventListener("click", async (e) => {
          e.stopPropagation();
          await apiFetch(`/api/bookmarks?path=${encodeURIComponent(path)}`, {
            method: "DELETE",
          });
          await loadBookmarks();
        });
      container.appendChild(item);
    });
  }

  async function loadRecentFolders() {
    try {
      const recent = await apiFetch("/api/recent-folders");
      const container = el("recentFolders");
      if (recent.length === 0) {
        container.innerHTML = `<div style="padding:6px 14px;font-size:0.75rem;color:var(--text-muted)">No recent folders</div>`;
        return;
      }
      const folderSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>`;
      container.innerHTML = "";
      recent.slice(0, 8).forEach((path) => {
        const name = path.split("/").pop() || path;
        const item = document.createElement("div");
        item.className = "sidebar-folder-item";
        item.innerHTML = `${folderSvg}<span class="folder-name" title="${escapeAttr(path)}">${escapeHtml(name)}</span>`;
        item.addEventListener("click", () => navigate(path));
        container.appendChild(item);
      });
    } catch {}
  }

  async function recordRecent(path) {
    try {
      await apiFetch(`/api/recent-folders?path=${encodeURIComponent(path)}`, {
        method: "POST",
      });
    } catch {}
  }

  async function toggleBookmark() {
    if (!currentPath) return;
    const isBookmarked = bookmarks.includes(currentPath);
    if (isBookmarked) {
      await apiFetch(`/api/bookmarks?path=${encodeURIComponent(currentPath)}`, {
        method: "DELETE",
      });
    } else {
      await apiFetch(`/api/bookmarks?path=${encodeURIComponent(currentPath)}`, {
        method: "POST",
      });
    }
    await loadBookmarks();
    updateBookmarkBtn();
  }

  function updateBookmarkBtn() {
    const btn = el("explorerBookmark");
    const isBookmarked = bookmarks.includes(currentPath);
    btn.classList.toggle("active-btn", isBookmarked);
    btn.title = isBookmarked ? "Remove bookmark" : "Bookmark this folder";
  }

  function highlightActiveSidebarItem(path) {
    document.querySelectorAll(".sidebar-folder-item").forEach((item) => {
      item.classList.toggle("active-folder", item.dataset.path === path);
    });
    updateBookmarkBtn();
  }

  // ─── Search ─────────────────────────────────
  async function runSearch() {
    const query = el("explorerSearchInput").value.trim();
    const searchMode = el("filterSearchMode").value;

    if (!query && searchMode !== "filename") {
      showError("Please enter a search query");
      return;
    }

    showLoading();
    isSearchMode = true;

    try {
      let data;
      const basePath = currentPath || "~";

      switch (searchMode) {
        case "documents":
          data = await apiFetch("/api/search/documents", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              extensions: el("filterExt").value,
              case_sensitive: false,
              max_files: 50,
              max_results: 30,
              recursive: true,
            }),
          });
          data.results = data.results || [];
          break;

        case "semantic":
          data = await apiFetch("/api/search/semantic", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              extensions: el("filterExt").value,
              max_files: 50,
              max_results: 30,
              recursive: true,
            }),
          });
          data.results = data.results || [];
          break;

        case "code":
          data = await apiFetch("/api/search/code", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              language: el("filterLang").value,
              search_in: "all",
              max_results: 30,
              recursive: true,
              include_tests: true,
            }),
          });
          data.results = data.results || [];
          break;

        default: // filename
          data = await apiFetch("/api/search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              path: basePath,
              query,
              fuzzy: el("filterFuzzy").checked,
              regex: el("filterRegex").checked,
              extensions: el("filterExt").value,
              min_size: el("filterMinSize").value,
              max_size: el("filterMaxSize").value,
              modified_after: el("filterAfter").value,
              modified_before: el("filterBefore").value,
              created_after: el("filterCreatedAfter").value,
              created_before: el("filterCreatedBefore").value,
              owner: el("filterOwner").value,
              include_hidden: el("filterHidden").checked,
              include_dirs: el("filterDirs").checked,
              recursive: true,
            }),
          });
          data.results = data.results || [];
          break;
      }

      // Show banner
      const existingBanner = document.querySelector(".search-results-banner");
      if (existingBanner) existingBanner.remove();
      const banner = document.createElement("div");
      banner.className = "search-results-banner";
      const resultCount = data.total != null ? data.total : data.results.length;
      banner.innerHTML = `🔍 Found <strong>${resultCount}</strong> result${resultCount !== 1 ? "s" : ""} for "${escapeHtml(query || "(filters)")}${data.truncated ? " (truncated)" : ""}"
                <button onclick="Explorer.clearSearch()">✕ Clear</button>`;
      el("explorerMain")?.insertBefore(banner, el("explorerFiles")) ||
        el("explorerFiles").parentNode.insertBefore(
          banner,
          el("explorerFiles"),
        );

      renderEntries(data.results, { path: currentPath });
      el("explorerStatusText").textContent =
        `${data.results.length} results · ${searchMode} search in ${currentPath}`;
    } catch (err) {
      showError(`Search failed: ${err.message}`);
    }
  }

  function clearSearch() {
    el("explorerSearchInput").value = "";
    el("explorerSearchClear").style.display = "none";
    isSearchMode = false;
    const banner = document.querySelector(".search-results-banner");
    if (banner) banner.remove();
    browseDirectory(currentPath);
  }

  // ─── View mode ──────────────────────────────
  function setViewMode(mode) {
    viewMode = mode;
    el("viewGrid").classList.toggle("active", mode === "grid");
    el("viewList").classList.toggle("active", mode === "list");
    if (!isSearchMode) browseDirectory(currentPath);
  }

  // ─── Helpers ────────────────────────────────
  function showLoading() {
    el("explorerFiles").innerHTML =
      `<div class="explorer-loading"><div class="loading-spinner"></div><span>Loading...</span></div>`;
  }

  function showError(msg) {
    el("explorerFiles").innerHTML =
      `<div class="explorer-empty"><p>⚠️ ${escapeHtml(msg)}</p></div>`;
    el("explorerStatusText").textContent = "Error";
  }

  async function apiFetch(url, opts = {}) {
    const res = await fetch(`${API_BASE}${url}`, opts);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    return res.json();
  }

  // ─── Public API ─────────────────────────────
  function navigateTo(path) {
    navigate(path);
  }

  function sendToChat(text) {
    document
      .querySelectorAll(".nav-item")
      .forEach((b) => b.classList.remove("active"));
    document
      .querySelectorAll(".page")
      .forEach((p) => p.classList.remove("active"));
    document.getElementById("nav-chat").classList.add("active");
    document.getElementById("page-chat").classList.add("active");
    chatInput.value = text;
    chatInput.focus();
  }

  // ─── Wire up events ─────────────────────────
  function wireEvents() {
    el("explorerBack").addEventListener("click", goBack);
    el("explorerForward").addEventListener("click", goForward);
    el("explorerUp").addEventListener("click", goUp);
    el("explorerRefresh").addEventListener("click", () =>
      browseDirectory(currentPath),
    );
    el("explorerBookmark").addEventListener("click", toggleBookmark);
    el("explorerShowHidden").addEventListener("change", () =>
      browseDirectory(currentPath),
    );
    el("explorerSort").addEventListener("change", () =>
      browseDirectory(currentPath),
    );

    el("viewGrid").addEventListener("click", () => setViewMode("grid"));
    el("viewList").addEventListener("click", () => setViewMode("list"));
    el("explorerSelectAll")?.addEventListener("click", toggleSelectAll);

    el("explorerSearchToggleFilters").addEventListener("click", () => {
      const f = el("explorerFilters");
      f.style.display = f.style.display === "none" ? "block" : "none";
    });

    el("explorerSearchInput").addEventListener("input", (e) => {
      el("explorerSearchClear").style.display = e.target.value
        ? "flex"
        : "none";
    });

    el("explorerSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") runSearch();
      if (e.key === "Escape") clearSearch();
    });

    el("explorerSearchClear").addEventListener("click", clearSearch);
    el("runSearch").addEventListener("click", runSearch);
    el("clearFilters").addEventListener("click", () => {
      [
        "filterExt",
        "filterMinSize",
        "filterMaxSize",
        "filterAfter",
        "filterBefore",
        "filterCreatedAfter",
        "filterCreatedBefore",
        "filterOwner",
      ].forEach((id) => (el(id).value = ""));
      [
        "filterFuzzy",
        "filterRegex",
        "filterHidden",
        "filterDirs",
        "filterContent",
      ].forEach((id) => (el(id).checked = false));
      el("filterSearchMode").value = "filename";
      el("filterLang").value = "";
      updateFilterVisibility();
    });

    // Search mode toggle — show/hide relevant filters
    function updateFilterVisibility() {
      const mode = el("filterSearchMode").value;
      const isFilename = mode === "filename";
      const isCode = mode === "code";
      // Show filename/metadata filters only in filename mode
      [
        "filterFuzzyWrap",
        "filterRegexWrap",
        "filterHiddenWrap",
        "filterDirsWrap",
      ].forEach((id) => {
        el(id).style.display = isFilename ? "" : "none";
      });
      el("filterContentWrap").style.display = "none";
      // Show language filter only in code mode
      el("filterLangGroup").style.display = isCode ? "" : "none";
      // Show extension filter in filename and documents mode
      el("filterExt").closest(".filter-group").style.display =
        isFilename || mode === "documents" ? "" : "none";
      // Placeholder
      el("explorerSearchInput").placeholder = isCode
        ? "Search code (function, class, variable)..."
        : mode === "semantic"
          ? "Describe what you're looking for..."
          : mode === "documents"
            ? "Search inside documents..."
            : "Search files... (press / to focus)";
    }
    el("filterSearchMode").addEventListener("change", updateFilterVisibility);
    updateFilterVisibility();

    // Global Keyboard Shortcuts
    document.addEventListener("keydown", (e) => {
      // 1. Slash '/' key to focus explorer search when on explorer page
      if (
        e.key === "/" &&
        document.getElementById("page-explorer").classList.contains("active") &&
        document.activeElement.tagName !== "INPUT" &&
        document.activeElement.tagName !== "TEXTAREA"
      ) {
        e.preventDefault();
        el("explorerSearchInput").focus();
      }

      // 2. Ctrl+K or Cmd+K: Open global Command Palette
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openCommandPalette();
      }

      // 2b. Ctrl+B or Cmd+B: Toggle sidebar rail
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
        e.preventDefault();
        document.getElementById("sidebar")?.classList.toggle("collapsed");
      }

      // 3. Escape key: Close Command Palette, modals, popups or previews
      if (e.key === "Escape") {
        closeCommandPalette();
        document.querySelectorAll(".modal.active, .popup.active, .overlay.active").forEach((m) => {
          m.classList.remove("active");
        });
      }
    });

    // Init when explorer page is opened
    document.getElementById("nav-explorer").addEventListener("click", () => {
      if (!currentPath) init();
    });
  }

  wireEvents();

  // ─── Open file with system app ──────────────
  async function openFile(path) {
    try {
      const res = await fetch(
        `${API_BASE}/api/open?path=${encodeURIComponent(path)}`,
        {
          method: "POST",
        },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        showToast(err.detail || "Failed to open file", "error");
      } else {
        showToast(`Opened: ${path.split("/").pop()}`);
      }
    } catch (err) {
      showToast("Cannot connect to backend", "error");
    }
  }

  // ─── Preview file content inline ────────────
  async function previewFile(path) {
    const area = document.getElementById("filePreviewArea");
    if (!area) return;

    area.innerHTML = `<div class="file-preview-loading"><div class="loading-spinner" style="width:20px;height:20px;border-width:2px"></div> Loading preview...</div>`;

    try {
      const res = await fetch(
        `${API_BASE}/api/preview?path=${encodeURIComponent(path)}`,
      );
      const data = await res.json();

      if (!data.success) {
        // Binary or too large — show appropriate message
        if (data.data?.binary) {
          area.innerHTML = `<div class="file-preview-msg">
                        <p>🔒 Binary file (${escapeHtml(data.data.extension || "")})</p>
                        <button class="info-action-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open with system app</button>
                    </div>`;
        } else if (data.data?.too_large) {
          area.innerHTML = `<div class="file-preview-msg">
                        <p>📦 File too large for preview (${formatSize(data.data.size)})</p>
                        <button class="info-action-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open with system app</button>
                    </div>`;
        } else {
          area.innerHTML = `<div class="file-preview-msg"><p>⚠️ ${escapeHtml(data.message)}</p></div>`;
        }
        return;
      }

      const d = data.data;
      if (d.kind === "image" && d.image_base64) {
        const cleanB64 = safeBase64(d.image_base64);
        area.innerHTML = `
                <div class="file-preview-header">
                    <span>🖼️ Image · ${escapeHtml(d.extension || "")} · ${formatSize(d.size)}</span>
                    <button class="explorer-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open</button>
                </div>
                ${cleanB64 ? `<img class="file-preview-image" src="data:${escapeAttr(d.mime || "image/png")};base64,${cleanB64}" alt="Preview"/>` : `<p>Invalid image data</p>`}`;
        return;
      }

      if (d.kind === "media") {
        const dur = d.duration_seconds ? `${Math.floor(d.duration_seconds / 60)}:${String(Math.floor(d.duration_seconds % 60)).padStart(2, "0")}` : "?";
        area.innerHTML = `
                <div class="file-preview-header">
                    <span>🎵 Media · ${dur} · ${formatSize(d.size)}</span>
                    <button class="explorer-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open</button>
                </div>
                <div class="results-metadata" style="margin-top:8px">
                    <div><strong>Format:</strong> ${escapeHtml(d.format || d.extension || "?")}</div>
                    ${d.bitrate_kbps ? `<div><strong>Bitrate:</strong> ${d.bitrate_kbps} kbps</div>` : ""}
                </div>`;
        return;
      }

      const ext = d.extension || "";
      const lang =
        {
          ".py": "python",
          ".js": "javascript",
          ".ts": "typescript",
          ".html": "html",
          ".css": "css",
          ".json": "json",
          ".yaml": "yaml",
          ".yml": "yaml",
          ".md": "markdown",
          ".sh": "bash",
          ".rs": "rust",
          ".go": "go",
          ".c": "c",
          ".cpp": "cpp",
          ".java": "java",
          ".rb": "ruby",
          ".xml": "xml",
          ".sql": "sql",
          ".toml": "toml",
        }[ext] || "";

      area.innerHTML = `
                <div class="file-preview-header">
                    <span>📄 Preview · ${d.lines} lines${d.truncated ? " (truncated)" : ""} · ${formatSize(d.size)}</span>
                    <button class="explorer-btn" data-exp-action="open" data-exp-path="${escapeAttr(path)}">🚀 Open</button>
                </div>
                <pre class="file-preview-code" data-lang="${lang}"><code>${escapeHtml(d.content)}</code></pre>`;
    } catch (err) {
      area.innerHTML = `<div class="file-preview-msg"><p>⚠️ ${escapeHtml(err.message)}</p></div>`;
    }
  }

  async function pickNativeFolder() {
    if (!window.aegisDesktop?.pickFolder) return;
    const chosen = await window.aegisDesktop.pickFolder("Open Folder in NetRunner Explorer");
    if (chosen) navigate(chosen);
  }

  return {
    init,
    navigateTo,
    sendToChat,
    clearSearch,
    openFile,
    previewFile,
    pickNativeFolder,
    bulkCompress,
    bulkMove,
    bulkTrash,
    clearSelection,
  };
})();
