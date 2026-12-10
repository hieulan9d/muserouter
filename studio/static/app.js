(() => {
  "use strict";

  // =========================================================================
  // Constants (Strict Muse-only)
  // =========================================================================
  const IMAGE_RESOLUTIONS = {
    "16:9": "1536×864",
    "9:16": "1152×2016",
    "1:1": "1024×1024",
  };

  const CANVAS_MIN_ZOOM = 0.25;
  const CANVAS_MAX_ZOOM = 2.0;

  // =========================================================================
  // State
  // =========================================================================
  const state = {
    theme: localStorage.getItem("muse_studio_theme") || "dark",
    tool: "select", // "select" | "hand"
    composerMode: "image", // "image" | "video"
    libraryTab: "refs", // "refs" | "images" | "videos"

    projects: [],
    activeProjectId: localStorage.getItem("muse_studio_last_project") || null,
    project: null, // ProjectDetail
    settings: null,
    mcpConfigText: "",

    // Composer attachments: array of { kind: "ref"|"image", id, url, label }
    composerRefs: [],
    // Chat attachments: array of ref IDs
    chatRefIds: [],

    // Infinite Canvas state
    canvas: {
      nodes: [],
      edges: [],
      viewport: { x: 80, y: 90, zoom: 1.0 },
    },
    selectedNodeIds: [],
    undoStack: [],
    redoStack: [],
    canvasDragging: false,
    canvasSaveTimer: null,

    // Chat state
    activeChatId: null,
    activeChat: null,
    isSendingChat: false,
    isGenerating: false,

    // Lightbox
    lightboxAsset: null, // { kind: "image"|"ref", id, url, prompt, size, resolution, filename, created_at }

    // SSE
    eventSource: null,
    sseReconnectTimer: null,
  };

  // =========================================================================
  // Helpers
  // =========================================================================
  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTime(iso) {
    if (!iso) return "";
    try {
      const d = new Date(iso);
      return d.toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit" }) +
        " " + d.toLocaleDateString("vi-VN", { day: "2-digit", month: "2-digit" });
    } catch {
      return "";
    }
  }

  function formatResolution(size, resolution) {
    if (resolution) return String(resolution).replace("x", "×");
    if (size && IMAGE_RESOLUTIONS[size]) return IMAGE_RESOLUTIONS[size];
    return size || "";
  }

  function showToast(message, type = "info", duration = 3200) {
    const container = $("toast-container");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast toast-${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.22s ease";
      setTimeout(() => el.remove(), 240);
    }, duration);
  }

  async function apiFetch(url, options = {}) {
    const opts = { ...options };
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body === "object") {
      opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(url, opts);
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const data = await res.json();
        if (data && data.detail) {
          detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
        }
      } catch {
        // ignore
      }
      throw new Error(detail);
    }
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res.text();
  }

  function renderMarkdown(rawText) {
    const escaped = escapeHtml(rawText || "");
    const codeBlocks = [];

    let text = escaped.replace(/```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g, (_, _lang, code) => {
      const idx = codeBlocks.length;
      codeBlocks.push(`<pre><code>${code.replace(/\n$/, "")}</code></pre>`);
      return `\u0000CODEBLOCK_${idx}\u0000`;
    });

    text = text
      .replace(/`([^`\n]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");

    const lines = text.split("\n");
    const htmlParts = [];
    let listType = null;
    const closeList = () => {
      if (listType) {
        htmlParts.push(`</${listType}>`);
        listType = null;
      }
    };

    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) { closeList(); continue; }
      if (/^\u0000CODEBLOCK_\d+\u0000$/.test(trimmed)) { closeList(); htmlParts.push(trimmed); continue; }
      const hMatch = trimmed.match(/^(#{1,3})\s+(.+)$/);
      if (hMatch) { closeList(); htmlParts.push(`<h${hMatch[1].length}>${hMatch[2]}</h${hMatch[1].length}>`); continue; }
      const ulMatch = trimmed.match(/^[-*•]\s+(.+)$/);
      if (ulMatch) {
        if (listType !== "ul") { closeList(); listType = "ul"; htmlParts.push("<ul>"); }
        htmlParts.push(`<li>${ulMatch[1]}</li>`);
        continue;
      }
      const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
      if (olMatch) {
        if (listType !== "ol") { closeList(); listType = "ol"; htmlParts.push("<ol>"); }
        htmlParts.push(`<li>${olMatch[1]}</li>`);
        continue;
      }
      closeList();
      htmlParts.push(`<p>${trimmed}</p>`);
    }
    closeList();

    let result = htmlParts.join("");
    codeBlocks.forEach((block, idx) => {
      result = result.replace(`\u0000CODEBLOCK_${idx}\u0000`, block);
    });
    return result;
  }

  // =========================================================================
  // Theme, Drawers & Modals
  // =========================================================================
  function applyTheme(theme) {
    state.theme = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", state.theme);
    localStorage.setItem("muse_studio_theme", state.theme);
    $("icon-sun").classList.toggle("hidden", state.theme !== "light");
    $("icon-moon").classList.toggle("hidden", state.theme === "light");
  }

  function openModal(id) {
    const el = $(id);
    if (el) el.classList.remove("hidden");
  }

  function closeModal(id) {
    const el = $(id);
    if (el) el.classList.add("hidden");
  }

  function toggleDrawer(drawerId) {
    const target = $(drawerId);
    const otherId = drawerId === "drawer-library" ? "drawer-chat" : "drawer-library";
    const other = $(otherId);
    const willOpen = target.classList.contains("hidden");
    other.classList.add("hidden");
    target.classList.toggle("hidden", !willOpen);

    $("btn-toggle-library").classList.toggle("active", !$("drawer-library").classList.contains("hidden"));
    $("btn-toggle-chat").classList.toggle("active", !$("drawer-chat").classList.contains("hidden"));
  }

  function setCanvasTool(tool) {
    state.tool = tool === "hand" ? "hand" : "select";
    $("tool-select").classList.toggle("active", state.tool === "select");
    $("tool-hand").classList.toggle("active", state.tool === "hand");
    $("canvas-viewport").classList.toggle("tool-hand", state.tool === "hand");
  }

  function setComposerMode(mode) {
    state.composerMode = mode === "video" ? "video" : "image";
    $("mode-image").classList.toggle("active", state.composerMode === "image");
    $("mode-video").classList.toggle("active", state.composerMode === "video");
    $("mode-image").setAttribute("aria-selected", state.composerMode === "image" ? "true" : "false");
    $("mode-video").setAttribute("aria-selected", state.composerMode === "video" ? "true" : "false");
    $("composer-image-opts").classList.toggle("hidden", state.composerMode !== "image");
    $("composer-video-opts").classList.toggle("hidden", state.composerMode !== "video");
    // In video mode, keep only the first attached image/ref as first frame
    if (state.composerMode === "video" && state.composerRefs.length > 1) {
      state.composerRefs = [state.composerRefs[0]];
      renderComposerRefs();
    }
  }

  // =========================================================================
  // Gateway Health, Settings & MCP Config
  // =========================================================================
  async function loadHealth(quiet = false) {
    const badge = $("gateway-status");
    const label = $("gateway-status-text");
    try {
      const data = await apiFetch("/api/health");
      const museCount = (Array.isArray(data.models) ? data.models : []).filter((m) => {
        const id = typeof m === "string" ? m : m?.id;
        return typeof id === "string" && id.toLowerCase().startsWith("muse-");
      }).length;

      badge.classList.remove("status-checking", "status-online", "status-offline");
      if (data.gateway_reachable) {
        badge.classList.add("status-online");
        label.textContent = "Online";
        badge.title = `Gateway kết nối (${data.gateway_url}) — ${museCount || 3} Muse models`;
      } else {
        badge.classList.add("status-offline");
        label.textContent = "Offline";
        badge.title = `Mất kết nối muserouter (${data.gateway_url || "127.0.0.1:18610"})`;
      }
    } catch (err) {
      badge.classList.remove("status-checking", "status-online");
      badge.classList.add("status-offline");
      label.textContent = "Lỗi";
      if (!quiet) showToast(`Lỗi kiểm tra Gateway: ${err.message}`, "error");
    }
  }

  async function loadMcpConfig() {
    const pre = $("mcp-config-pre");
    if (!pre) return;
    pre.textContent = "Đang tải cấu hình MCP...";
    try {
      const data = await apiFetch("/api/mcp-config");
      const jsonObj = data.mcp_servers_json || data;
      const formatted = typeof jsonObj === "string" ? jsonObj : JSON.stringify(jsonObj, null, 2);
      state.mcpConfigText = formatted;
      pre.textContent = formatted;
    } catch (err) {
      state.mcpConfigText = "";
      pre.textContent = `Không tải được cấu hình MCP: ${err.message}`;
    }
  }

  // =========================================================================
  // Projects
  // =========================================================================
  async function loadProjects() {
    try {
      state.projects = await apiFetch("/api/projects");
      renderProjectList();
      if (state.activeProjectId && state.projects.some((p) => p.id === state.activeProjectId)) {
        await selectProject(state.activeProjectId, { silent: true });
      } else if (state.projects.length > 0) {
        await selectProject(state.projects[0].id, { silent: true });
      } else {
        state.activeProjectId = null;
        state.project = null;
        renderEmptyVisibility();
      }
    } catch (err) {
      showToast(`Không tải được dự án: ${err.message}`, "error");
    }
  }

  async function refreshProjectListCounts() {
    try {
      state.projects = await apiFetch("/api/projects");
      renderProjectList();
    } catch {
      // ignore
    }
  }

  function renderProjectList() {
    const list = $("project-list");
    $("project-count-badge").textContent = String(state.projects.length);
    if (state.projects.length === 0) {
      list.innerHTML = `<div class="empty-mini">Chưa có dự án nào.</div>`;
      return;
    }

    list.innerHTML = state.projects.map((p) => {
      const active = p.id === state.activeProjectId;
      const c = p.counts || { references: 0, images: 0, videos: 0, chats: 0 };
      return `
        <div class="project-item ${active ? "active" : ""}" data-project-id="${escapeHtml(p.id)}">
          <div class="project-item-top">
            <span class="project-item-name" title="${escapeHtml(p.path || p.name)}">${escapeHtml(p.name)}</span>
            <div class="project-item-actions">
              <button class="icon-btn-sm" data-action="open-explorer" data-id="${escapeHtml(p.id)}" title="Mở Explorer">📂</button>
              <button class="icon-btn-sm" data-action="rename-project" data-id="${escapeHtml(p.id)}" title="Đổi tên">✎</button>
              <button class="icon-btn-sm danger" data-action="delete-project" data-id="${escapeHtml(p.id)}" title="Xóa">✕</button>
            </div>
          </div>
          <div class="project-item-counts">
            <span>${c.images} ảnh</span>
            <span>${c.videos} video</span>
            <span>${c.references} ref</span>
          </div>
        </div>
      `;
    }).join("");
  }

  function renderEmptyVisibility() {
    const hasProj = Boolean(state.project);
    $("no-project-state").classList.toggle("hidden", hasProj);
    $("active-project-name").textContent = hasProj ? state.project.name : "Chưa chọn dự án";
  }

  async function selectProject(projectId, opts = {}) {
    if (!projectId) return;
    const switched = state.activeProjectId !== projectId;
    try {
      const detail = await apiFetch(`/api/projects/${encodeURIComponent(projectId)}`);
      state.activeProjectId = detail.id;
      state.project = detail;
      localStorage.setItem("muse_studio_last_project", detail.id);

      if (switched) {
        state.composerRefs = [];
        state.chatRefIds = [];
        state.selectedNodeIds = [];
        state.undoStack = [];
        state.redoStack = [];
        state.activeChatId = null;
        state.activeChat = null;
      }

      $("project-popover").classList.add("hidden");
      renderEmptyVisibility();
      renderProjectList();
      renderComposerRefs();
      renderActiveJobsPill();
      renderLibrary();
      renderChatSessions();

      await loadCanvas(detail.id);

      if (detail.chats && detail.chats.length > 0) {
        const targetChatId = (state.activeChatId && detail.chats.some((c) => c.id === state.activeChatId))
          ? state.activeChatId
          : detail.chats[0].id;
        await loadChatSession(targetChatId);
      } else {
        state.activeChatId = null;
        state.activeChat = null;
        renderChatMessages();
      }
    } catch (err) {
      if (!opts.silent) showToast(`Lỗi tải dự án: ${err.message}`, "error");
    }
  }

  // =========================================================================
  // Infinite Canvas Engine
  // =========================================================================
  function cloneCanvasSnapshot() {
    return JSON.parse(JSON.stringify({ nodes: state.canvas.nodes, edges: state.canvas.edges }));
  }

  function pushUndoSnapshot() {
    state.undoStack.push(cloneCanvasSnapshot());
    if (state.undoStack.length > 40) state.undoStack.shift();
    state.redoStack = [];
    updateUndoRedoButtons();
  }

  function updateUndoRedoButtons() {
    $("btn-canvas-undo").disabled = state.undoStack.length === 0;
    $("btn-canvas-redo").disabled = state.redoStack.length === 0;
  }

  async function undoCanvas() {
    if (!state.activeProjectId || state.undoStack.length === 0) return;
    state.redoStack.push(cloneCanvasSnapshot());
    const prev = state.undoStack.pop();
    state.canvas.nodes = prev.nodes;
    state.canvas.edges = prev.edges;
    updateUndoRedoButtons();
    renderCanvas();
    await saveCanvasFull();
  }

  async function redoCanvas() {
    if (!state.activeProjectId || state.redoStack.length === 0) return;
    state.undoStack.push(cloneCanvasSnapshot());
    const next = state.redoStack.pop();
    state.canvas.nodes = next.nodes;
    state.canvas.edges = next.edges;
    updateUndoRedoButtons();
    renderCanvas();
    await saveCanvasFull();
  }

  async function loadCanvas(projectId) {
    if (!projectId) return;
    try {
      const data = await apiFetch(`/api/projects/${encodeURIComponent(projectId)}/canvas`);
      state.canvas.nodes = Array.isArray(data.nodes) ? data.nodes : [];
      state.canvas.edges = Array.isArray(data.edges) ? data.edges : [];
      if (data.viewport) {
        state.canvas.viewport = {
          x: Number(data.viewport.x) || 0,
          y: Number(data.viewport.y) || 0,
          zoom: Math.min(CANVAS_MAX_ZOOM, Math.max(CANVAS_MIN_ZOOM, Number(data.viewport.zoom) || 1)),
        };
      }
      const validIds = new Set(state.canvas.nodes.map((n) => n.id));
      state.selectedNodeIds = state.selectedNodeIds.filter((id) => validIds.has(id));
      updateUndoRedoButtons();
      renderCanvas();
    } catch {
      // ignore
    }
  }

  async function saveCanvasFull() {
    if (!state.activeProjectId) return;
    try {
      await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/canvas`, {
        method: "PUT",
        body: {
          nodes: state.canvas.nodes,
          edges: state.canvas.edges,
          viewport: state.canvas.viewport,
        },
      });
    } catch {
      // ignore
    }
  }

  function scheduleViewportSave() {
    clearTimeout(state.canvasSaveTimer);
    state.canvasSaveTimer = setTimeout(() => saveCanvasFull(), 600);
  }

  function screenToWorld(clientX, clientY) {
    const rect = $("canvas-viewport").getBoundingClientRect();
    const { x, y, zoom } = state.canvas.viewport;
    return {
      x: (clientX - rect.left - x) / zoom,
      y: (clientY - rect.top - y) / zoom,
    };
  }

  function applyCanvasTransform() {
    const world = $("canvas-world");
    const vpEl = $("canvas-viewport");
    const { x, y, zoom } = state.canvas.viewport;
    world.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
    const gridSize = 24 * zoom;
    vpEl.style.backgroundSize = `${gridSize}px ${gridSize}px`;
    vpEl.style.backgroundPosition = `${x}px ${y}px`;
    $("canvas-zoom-label").textContent = `${Math.round(zoom * 100)}%`;
    renderCanvasMinimap();
  }

  function zoomCanvasAt(newZoom, pivotClientX = null, pivotClientY = null) {
    const rect = $("canvas-viewport").getBoundingClientRect();
    const cx = pivotClientX !== null ? pivotClientX - rect.left : rect.width / 2;
    const cy = pivotClientY !== null ? pivotClientY - rect.top : rect.height / 2;
    const oldZoom = state.canvas.viewport.zoom;
    const clamped = Math.min(CANVAS_MAX_ZOOM, Math.max(CANVAS_MIN_ZOOM, newZoom));
    if (clamped === oldZoom) return;

    const wx = (cx - state.canvas.viewport.x) / oldZoom;
    const wy = (cy - state.canvas.viewport.y) / oldZoom;
    state.canvas.viewport.zoom = clamped;
    state.canvas.viewport.x = cx - wx * clamped;
    state.canvas.viewport.y = cy - wy * clamped;
    applyCanvasTransform();
    scheduleViewportSave();
  }

  function fitCanvasToView() {
    const rect = $("canvas-viewport").getBoundingClientRect();
    const nodes = state.canvas.nodes;
    if (nodes.length === 0) {
      state.canvas.viewport = { x: 80, y: 90, zoom: 1.0 };
      applyCanvasTransform();
      scheduleViewportSave();
      return;
    }

    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const n of nodes) {
      minX = Math.min(minX, n.x);
      minY = Math.min(minY, n.y);
      maxX = Math.max(maxX, n.x + (n.width || 268));
      maxY = Math.max(maxY, n.y + (n.height || 240));
    }

    const pad = 110;
    const availW = Math.max(320, rect.width - 120);
    const availH = Math.max(280, rect.height - 210);
    const zoom = Math.min(1.1, Math.max(CANVAS_MIN_ZOOM, Math.min(availW / (maxX - minX + pad * 2), availH / (maxY - minY + pad * 2))));

    state.canvas.viewport = {
      zoom,
      x: (rect.width - (maxX - minX) * zoom) / 2 - minX * zoom,
      y: (rect.height - 110 - (maxY - minY) * zoom) / 2 - minY * zoom + 24,
    };
    applyCanvasTransform();
    scheduleViewportSave();
  }

  function resolveCanvasNodeAsset(node) {
    const d = node.data || {};
    if (node.type === "reference") {
      const ref = (state.project?.references || []).find((r) => r.id === (d.ref_id || d.asset_id));
      return {
        url: d.url || ref?.url || "",
        label: d.label || ref?.label || ref?.filename || "Tham chiếu",
        tag: d.tag || ref?.tag || "",
        filename: ref?.filename || "reference.png",
        refId: d.ref_id || ref?.id || null,
      };
    }
    if (node.type === "image") {
      const img = (state.project?.images || []).find((i) => i.id === (d.image_id || d.asset_id));
      return {
        url: d.url || img?.url || "",
        prompt: d.prompt || img?.prompt || "",
        size: d.size || img?.size || "",
        resolution: d.resolution || img?.resolution || "",
        filename: img?.filename || "muse-image.png",
        created_at: img?.created_at || "",
        imageId: d.image_id || img?.id || null,
      };
    }
    if (node.type === "video") {
      const vid = (state.project?.videos || []).find((v) => v.id === (d.video_id || d.asset_id));
      const job = (state.project?.video_jobs || []).find((j) => j.id === d.job_id);
      return {
        url: d.url || vid?.url || job?.video?.url || "",
        prompt: d.prompt || vid?.prompt || job?.prompt || "",
        size: d.size || vid?.size || job?.size || "",
        duration: d.duration || vid?.duration || job?.duration || null,
        filename: vid?.filename || "muse-video.mp4",
        status: vid ? "succeeded" : (job?.status || d.status || "succeeded"),
        progress: job?.progress || 0,
        error: job?.error || d.error || "",
        videoId: d.video_id || vid?.id || null,
      };
    }
    return { text: d.text || d.prompt || "", title: d.title || "Ghi chú / Prompt" };
  }

  function renderCanvas() {
    applyCanvasTransform();
    renderCanvasNodes();
    renderCanvasEdges();
    renderCanvasMinimap();
  }

  function renderCanvasNodes() {
    const layer = $("canvas-nodes-layer");
    if (!layer) return;

    layer.innerHTML = state.canvas.nodes.map((node) => {
      const selected = state.selectedNodeIds.includes(node.id);
      const info = resolveCanvasNodeAsset(node);
      const hasIn = node.type === "image" || node.type === "video";
      const hasOut = true;

      let microBarHtml = "";
      let contentHtml = "";

      if (node.type === "reference") {
        microBarHtml = `
          <button class="micro-btn primary" data-node-act="use-ref" data-node-id="${escapeHtml(node.id)}">Dùng làm tham chiếu</button>
          <button class="micro-btn" data-node-act="to-video" data-node-id="${escapeHtml(node.id)}">Tạo Video</button>
          <button class="micro-btn" data-node-act="lightbox" data-node-id="${escapeHtml(node.id)}">Xem lớn</button>
          ${info.url ? `<a class="micro-btn" href="${escapeHtml(info.url)}" download="${escapeHtml(info.filename)}">Tải về</a>` : ""}
          <button class="micro-btn danger" data-node-act="delete" data-node-id="${escapeHtml(node.id)}">Xóa</button>
        `;
        contentHtml = `
          <div class="ic-node-media">
            ${info.url ? `<img src="${escapeHtml(info.url)}" alt="${escapeHtml(info.label)}" />` : ""}
            <div class="node-corner-badges">
              <span class="corner-pill ref">Tham chiếu</span>
              ${info.tag ? `<span class="corner-pill">#${escapeHtml(info.tag)}</span>` : ""}
            </div>
          </div>
          <div class="node-caption" title="${escapeHtml(info.label)}">${escapeHtml(info.label)}</div>
        `;
      } else if (node.type === "image") {
        const resLabel = formatResolution(info.size, info.resolution);
        microBarHtml = `
          <button class="micro-btn primary" data-node-act="use-ref" data-node-id="${escapeHtml(node.id)}">Dùng làm tham chiếu</button>
          <button class="micro-btn" data-node-act="to-video" data-node-id="${escapeHtml(node.id)}">Tạo Video (≤10s)</button>
          <button class="micro-btn" data-node-act="lightbox" data-node-id="${escapeHtml(node.id)}">Xem lớn</button>
          ${info.url ? `<a class="micro-btn" href="${escapeHtml(info.url)}" download="${escapeHtml(info.filename)}">Tải về</a>` : ""}
          <button class="micro-btn danger" data-node-act="delete" data-node-id="${escapeHtml(node.id)}">Xóa</button>
        `;
        contentHtml = `
          <div class="ic-node-media">
            ${info.url ? `<img src="${escapeHtml(info.url)}" alt="${escapeHtml(info.prompt)}" />` : ""}
            <div class="node-corner-badges">
              ${resLabel ? `<span class="corner-pill">${escapeHtml(resLabel)}</span>` : ""}
            </div>
          </div>
          ${info.prompt ? `<div class="node-caption" title="${escapeHtml(info.prompt)}">${escapeHtml(info.prompt)}</div>` : ""}
        `;
      } else if (node.type === "video") {
        const isPending = !info.url && (info.status === "queued" || info.status === "running");
        microBarHtml = `
          ${info.prompt ? `<button class="micro-btn" data-node-act="reuse-prompt" data-node-id="${escapeHtml(node.id)}">Dùng lại prompt</button>` : ""}
          ${info.url ? `<a class="micro-btn" href="${escapeHtml(info.url)}" download="${escapeHtml(info.filename)}">Tải về</a>` : ""}
          <button class="micro-btn danger" data-node-act="delete" data-node-id="${escapeHtml(node.id)}">Xóa</button>
        `;
        contentHtml = `
          <div class="ic-node-media">
            ${info.url
              ? `<video controls preload="metadata" src="${escapeHtml(info.url)}"></video>`
              : isPending
                ? `<div class="ic-video-loading">
                     <span class="btn-spinner"></span>
                     <span class="ic-video-loading-text">Đang tạo Video Muse AI... ${info.progress ? info.progress + "%" : ""}</span>
                   </div>`
                : `<div class="ic-video-error">${escapeHtml(info.error || "Video thất bại")}</div>`
            }
            <div class="node-corner-badges">
              ${info.duration ? `<span class="corner-pill vid">${escapeHtml(info.duration)}s</span>` : ""}
              ${info.size ? `<span class="corner-pill">${escapeHtml(info.size)}</span>` : ""}
            </div>
          </div>
          ${info.prompt ? `<div class="node-caption" title="${escapeHtml(info.prompt)}">${escapeHtml(info.prompt)}</div>` : ""}
        `;
      } else {
        microBarHtml = `
          <button class="micro-btn primary" data-node-act="use-note-prompt" data-node-id="${escapeHtml(node.id)}">Dùng làm prompt</button>
          <button class="micro-btn danger" data-node-act="delete" data-node-id="${escapeHtml(node.id)}">Xóa</button>
        `;
        contentHtml = `
          <div class="ic-note-header">
            <span>${escapeHtml(info.title)}</span>
          </div>
          <textarea class="ic-note-textarea" data-note-node-id="${escapeHtml(node.id)}" placeholder="Viết ý tưởng, kịch bản hoặc prompt...">${escapeHtml(info.text)}</textarea>
        `;
      }

      return `
        <div class="ic-node type-${escapeHtml(node.type)} ${selected ? "selected" : ""}"
             data-node-id="${escapeHtml(node.id)}"
             style="transform: translate(${Math.round(node.x)}px, ${Math.round(node.y)}px); width: ${Math.round(node.width || 268)}px;">
          <div class="node-micro-bar">${microBarHtml}</div>
          ${hasIn ? `<div class="ic-port port-in" data-port="in" data-node-id="${escapeHtml(node.id)}" title="Đầu vào"></div>` : ""}
          ${hasOut ? `<div class="ic-port port-out" data-port="out" data-node-id="${escapeHtml(node.id)}" title="Kéo để nối sang node khác"></div>` : ""}
          ${contentHtml}
        </div>
      `;
    }).join("");
  }

  function getNodePortCoords(nodeId, side) {
    const node = state.canvas.nodes.find((n) => n.id === nodeId);
    if (!node) return null;
    const el = $("canvas-nodes-layer")?.querySelector(`[data-node-id="${CSS.escape(nodeId)}"]`);
    const w = el ? el.offsetWidth : (node.width || 268);
    const h = el ? el.offsetHeight : (node.height || 220);
    return { x: side === "out" ? node.x + w : node.x, y: node.y + h / 2 };
  }

  function buildBezierPath(x1, y1, x2, y2) {
    const dx = Math.max(60, Math.abs(x2 - x1) * 0.46);
    return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
  }

  function renderCanvasEdges() {
    const g = $("canvas-edges-layer");
    if (!g) return;
    g.innerHTML = state.canvas.edges.map((edge) => {
      const p1 = getNodePortCoords(edge.source, "out");
      const p2 = getNodePortCoords(edge.target, "in");
      if (!p1 || !p2) return "";
      const d = buildBezierPath(p1.x, p1.y, p2.x, p2.y);
      const midX = (p1.x + p2.x) / 2;
      const midY = (p1.y + p2.y) / 2;
      return `
        <g class="ic-edge-group" data-edge-id="${escapeHtml(edge.id)}">
          <path class="ic-edge-path" d="${d}" marker-end="url(#edge-arrow)"></path>
          <g class="ic-edge-delete" data-edge-act="delete" data-edge-id="${escapeHtml(edge.id)}" transform="translate(${midX}, ${midY})">
            <circle r="10" fill="#ef4444"></circle>
            <text text-anchor="middle" dy="4" fill="#fff" font-size="13" font-weight="700">×</text>
          </g>
        </g>
      `;
    }).join("");
  }

  function renderCanvasMinimap() {
    const minimap = $("canvas-minimap");
    const svg = $("canvas-minimap-svg");
    if (!svg || !minimap || minimap.classList.contains("hidden")) return;

    const W = 176, H = 114;
    const rect = $("canvas-viewport").getBoundingClientRect();
    const { x, y, zoom } = state.canvas.viewport;
    const vpWorldX = -x / zoom;
    const vpWorldY = -y / zoom;
    const vpWorldW = (rect.width || 1000) / zoom;
    const vpWorldH = (rect.height || 700) / zoom;

    let minX = vpWorldX, minY = vpWorldY, maxX = vpWorldX + vpWorldW, maxY = vpWorldY + vpWorldH;
    for (const n of state.canvas.nodes) {
      minX = Math.min(minX, n.x);
      minY = Math.min(minY, n.y);
      maxX = Math.max(maxX, n.x + (n.width || 268));
      maxY = Math.max(maxY, n.y + (n.height || 220));
    }

    const pad = 120;
    minX -= pad; minY -= pad; maxX += pad; maxY += pad;
    const scale = Math.min(W / Math.max(1, maxX - minX), H / Math.max(1, maxY - minY));
    svg.dataset.minX = String(minX);
    svg.dataset.minY = String(minY);
    svg.dataset.scale = String(scale);

    const colorMap = { reference: "#22c55e", image: "#6366f1", video: "#22d3ee", note: "#f59e0b" };
    const nodesHtml = state.canvas.nodes.map((n) => {
      const rx = (n.x - minX) * scale;
      const ry = (n.y - minY) * scale;
      const rw = Math.max(6, (n.width || 268) * scale);
      const rh = Math.max(5, (n.height || 210) * scale);
      return `<rect x="${rx.toFixed(1)}" y="${ry.toFixed(1)}" width="${rw.toFixed(1)}" height="${rh.toFixed(1)}" rx="2" fill="${colorMap[n.type] || "#94a3b8"}" opacity="0.85"></rect>`;
    }).join("");

    const vx = (vpWorldX - minX) * scale;
    const vy = (vpWorldY - minY) * scale;
    const vw = Math.max(10, vpWorldW * scale);
    const vh = Math.max(8, vpWorldH * scale);

    svg.innerHTML = `${nodesHtml}<rect x="${vx.toFixed(1)}" y="${vy.toFixed(1)}" width="${vw.toFixed(1)}" height="${vh.toFixed(1)}" fill="rgba(99,102,241,0.16)" stroke="#818cf8" stroke-width="1.4" rx="2"></rect>`;
  }

  function getNextSpawnCoords() {
    if (state.selectedNodeIds.length > 0) {
      let maxRight = -Infinity, sumY = 0, count = 0;
      for (const id of state.selectedNodeIds) {
        const n = state.canvas.nodes.find((item) => item.id === id);
        if (n) {
          maxRight = Math.max(maxRight, n.x + (n.width || 268));
          sumY += n.y;
          count++;
        }
      }
      if (count > 0) return { x: Math.round(maxRight + 76), y: Math.round(sumY / count) };
    }
    const rect = $("canvas-viewport").getBoundingClientRect();
    const { x, y, zoom } = state.canvas.viewport;
    return {
      x: Math.round((rect.width / 2 - x) / zoom - 134),
      y: Math.round((rect.height / 2 - y) / zoom - 120),
    };
  }

  async function addCanvasNode(type, x, y, data = {}) {
    if (!state.activeProjectId) return null;
    pushUndoSnapshot();
    try {
      const node = await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/canvas/nodes`, {
        method: "POST",
        body: { type, x, y, width: 268, height: 240, data },
      });
      if (!state.canvas.nodes.some((n) => n.id === node.id)) {
        state.canvas.nodes.push(node);
      }
      renderCanvas();
      return node;
    } catch (err) {
      showToast(`Không thêm được node: ${err.message}`, "error");
      return null;
    }
  }

  async function deleteCanvasNode(nodeId) {
    if (!state.activeProjectId) return;
    pushUndoSnapshot();
    try {
      await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/canvas/nodes/${encodeURIComponent(nodeId)}`, {
        method: "DELETE",
      });
      state.canvas.nodes = state.canvas.nodes.filter((n) => n.id !== nodeId);
      state.canvas.edges = state.canvas.edges.filter((e) => e.source !== nodeId && e.target !== nodeId);
      state.selectedNodeIds = state.selectedNodeIds.filter((id) => id !== nodeId);
      renderCanvas();
    } catch (err) {
      showToast(`Xóa node thất bại: ${err.message}`, "error");
    }
  }

  async function connectCanvasNodes(sourceId, targetId) {
    if (!state.activeProjectId || !sourceId || !targetId || sourceId === targetId) return;
    if (state.canvas.edges.some((e) => e.source === sourceId && e.target === targetId)) return;
    pushUndoSnapshot();
    try {
      const edge = await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/canvas/edges`, {
        method: "POST",
        body: { source: sourceId, target: targetId, label: "" },
      });
      if (!state.canvas.edges.some((e) => e.id === edge.id)) {
        state.canvas.edges.push(edge);
      }
      renderCanvasEdges();
    } catch (err) {
      showToast(`Không nối được node: ${err.message}`, "error");
    }
  }

  async function deleteCanvasEdge(edgeId) {
    if (!state.activeProjectId) return;
    pushUndoSnapshot();
    try {
      await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/canvas/edges/${encodeURIComponent(edgeId)}`, {
        method: "DELETE",
      });
      state.canvas.edges = state.canvas.edges.filter((e) => e.id !== edgeId);
      renderCanvasEdges();
    } catch (err) {
      showToast(`Không xóa được đường nối: ${err.message}`, "error");
    }
  }

  // =========================================================================
  // Composer Dock (Create Image / Video directly onto Canvas)
  // =========================================================================
  function attachToComposer(item, replaceSingle = false) {
    if (!item || !item.id) return;
    if (replaceSingle || state.composerMode === "video") {
      state.composerRefs = [item];
    } else if (!state.composerRefs.some((r) => r.kind === item.kind && r.id === item.id)) {
      state.composerRefs.push(item);
    }
    renderComposerRefs();
  }

  function renderComposerRefs() {
    const strip = $("composer-attached-refs");
    if (!strip) return;
    strip.innerHTML = state.composerRefs.map((r, idx) => `
      <div class="attached-ref-chip">
        <img src="${escapeHtml(r.url)}" alt="${escapeHtml(r.label)}" />
        <span title="${escapeHtml(r.label)}">${escapeHtml(r.label)}</span>
        <button class="chip-remove" data-composer-remove="${idx}" title="Gỡ">&times;</button>
      </div>
    `).join("");
  }

  function renderActiveJobsPill() {
    const jobs = state.project?.video_jobs || [];
    const active = jobs.filter((j) => j.status === "queued" || j.status === "running");
    const pill = $("active-jobs-pill");
    if (active.length > 0) {
      pill.classList.remove("hidden");
      $("active-jobs-text").textContent = `${active.length} video đang tạo`;
    } else {
      pill.classList.add("hidden");
    }
  }

  async function submitComposer() {
    if (!state.activeProjectId || state.isGenerating) {
      if (!state.activeProjectId) showToast("Vui lòng tạo hoặc chọn một dự án trước.", "error");
      return;
    }

    let prompt = $("composer-prompt").value.trim();
    // If prompt is empty and a note node is selected, pull its text
    if (!prompt && state.selectedNodeIds.length > 0) {
      for (const id of state.selectedNodeIds) {
        const n = state.canvas.nodes.find((item) => item.id === id);
        if (n && n.type === "note" && n.data?.text) {
          prompt = n.data.text.trim();
          break;
        }
      }
    }
    if (!prompt) {
      showToast("Vui lòng nhập mô tả prompt.", "error");
      $("composer-prompt").focus();
      return;
    }

    const pos = getNextSpawnCoords();
    state.isGenerating = true;
    const btn = $("btn-composer-submit");
    btn.disabled = true;
    btn.querySelector(".btn-spinner").classList.remove("hidden");
    btn.querySelector(".btn-label").textContent = state.composerMode === "image" ? "Đang tạo..." : "Đang gửi...";

    try {
      if (state.composerMode === "image") {
        // Resolve all composerRefs into reference_ids (promote generated images if needed)
        const refIds = [];
        for (const item of state.composerRefs) {
          if (item.kind === "ref") {
            refIds.push(item.id);
          } else if (item.kind === "image") {
            try {
              const promoted = await apiFetch(
                `/api/projects/${encodeURIComponent(state.activeProjectId)}/images/${encodeURIComponent(item.id)}/promote-ref`,
                { method: "POST", body: { label: "Từ Bảng Vẽ", tag: "Canvas" } }
              );
              if (promoted?.id) refIds.push(promoted.id);
            } catch {
              // ignore
            }
          }
        }

        const img = await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/images/generate`, {
          method: "POST",
          body: {
            prompt,
            model: "muse-image",
            size: $("composer-image-size").value || "16:9",
            reference_ids: [...new Set(refIds)],
            canvas_x: pos.x,
            canvas_y: pos.y,
          },
        });
        if (state.project && !state.project.images.some((i) => i.id === img.id)) {
          state.project.images.unshift(img);
        }
        renderLibrary();
        await loadCanvas(state.activeProjectId);
        refreshProjectListCounts();
        showToast("Đã tạo ảnh Muse AI lên Bảng Vẽ!", "success");
      } else {
        const duration = Math.min(10, Math.max(1, parseInt($("composer-video-duration").value, 10) || 5));
        const payload = {
          prompt,
          model: "muse-video",
          size: $("composer-video-size").value || "16:9",
          duration,
          canvas_x: pos.x,
          canvas_y: pos.y,
        };
        const first = state.composerRefs[0];
        if (first) {
          if (first.kind === "ref") payload.reference_id = first.id;
          else if (first.kind === "image") payload.image_id = first.id;
        }

        const job = await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/videos/generate`, {
          method: "POST",
          body: payload,
        });
        if (state.project) {
          const idx = state.project.video_jobs.findIndex((j) => j.id === job.id);
          if (idx >= 0) state.project.video_jobs[idx] = job;
          else state.project.video_jobs.unshift(job);
        }
        renderActiveJobsPill();
        await loadCanvas(state.activeProjectId);
        showToast(`Đã gửi yêu cầu tạo Video (${duration}s) lên Bảng Vẽ!`, "info");
      }
    } catch (err) {
      showToast(`Tạo thất bại: ${err.message}`, "error", 5000);
    } finally {
      state.isGenerating = false;
      btn.disabled = false;
      btn.querySelector(".btn-spinner").classList.add("hidden");
      btn.querySelector(".btn-label").textContent = "Tạo";
    }
  }

  // =========================================================================
  // Reference Uploads & Library Drawer
  // =========================================================================
  async function uploadReferenceFiles(fileList, opts = {}) {
    if (!state.activeProjectId) {
      showToast("Vui lòng tạo hoặc chọn dự án trước.", "error");
      return [];
    }
    const files = Array.from(fileList || []).filter((f) => f.type.startsWith("image/"));
    if (files.length === 0) {
      showToast("Vui lòng chọn tệp hình ảnh hợp lệ.", "error");
      return [];
    }

    const uploaded = [];
    let offset = 0;
    for (const file of files) {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("label", file.name.replace(/\.[^.]+$/, ""));
      if (opts.canvasPt) {
        fd.append("canvas_x", String(Math.round(opts.canvasPt.x + offset)));
        fd.append("canvas_y", String(Math.round(opts.canvasPt.y + offset)));
        offset += 36;
      }
      try {
        const ref = await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/references`, {
          method: "POST",
          body: fd,
        });
        uploaded.push(ref);
        if (state.project && !state.project.references.some((r) => r.id === ref.id)) {
          state.project.references.unshift(ref);
        }
        if (opts.attachToComposer) {
          attachToComposer({ kind: "ref", id: ref.id, url: ref.url, label: ref.label || ref.filename });
        }
        if (opts.attachToChat && !state.chatRefIds.includes(ref.id)) {
          state.chatRefIds.push(ref.id);
        }
      } catch (err) {
        showToast(`Lỗi tải ảnh ${file.name}: ${err.message}`, "error");
      }
    }

    if (uploaded.length > 0) {
      renderLibrary();
      renderChatAttachedRefs();
      await loadCanvas(state.activeProjectId);
      refreshProjectListCounts();
      showToast(`Đã thêm ${uploaded.length} ảnh tham chiếu.`, "success");
    }
    return uploaded;
  }

  function renderLibrary() {
    const refs = state.project?.references || [];
    const images = state.project?.images || [];
    const videos = state.project?.videos || [];

    $("lib-cnt-refs").textContent = String(refs.length);
    $("lib-cnt-images").textContent = String(images.length);
    $("lib-cnt-videos").textContent = String(videos.length);
    $("library-count-pill").textContent = String(refs.length + images.length + videos.length);

    const grid = $("library-grid");
    if (!state.project) {
      grid.innerHTML = `<div class="empty-mini">Chọn một dự án để xem tài nguyên.</div>`;
      return;
    }

    if (state.libraryTab === "refs") {
      if (refs.length === 0) {
        grid.innerHTML = `<div class="empty-mini">Chưa có ảnh tham chiếu.<br/>Kéo ảnh vào Bảng Vẽ hoặc nhấn "+ Thêm ảnh".</div>`;
        return;
      }
      grid.innerHTML = refs.map((r) => `
        <div class="lib-card" draggable="true" data-lib-kind="ref" data-lib-id="${escapeHtml(r.id)}">
          <div class="lib-card-media">
            <img src="${escapeHtml(r.url)}" alt="${escapeHtml(r.label || r.filename)}" loading="lazy" />
            <div class="lib-card-actions">
              <button class="icon-btn-sm" data-lib-act="edit-ref" data-id="${escapeHtml(r.id)}" title="Sửa nhãn">✎</button>
              <button class="icon-btn-sm danger" data-lib-act="delete-ref" data-id="${escapeHtml(r.id)}" title="Xóa">✕</button>
            </div>
          </div>
          <div class="lib-card-meta" title="${escapeHtml(r.label || r.filename)}">${escapeHtml(r.label || r.filename)}</div>
        </div>
      `).join("");
    } else if (state.libraryTab === "images") {
      if (images.length === 0) {
        grid.innerHTML = `<div class="empty-mini">Chưa có ảnh nào được tạo.</div>`;
        return;
      }
      const sorted = [...images].sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
      grid.innerHTML = sorted.map((img) => `
        <div class="lib-card" data-lib-kind="image" data-lib-id="${escapeHtml(img.id)}">
          <div class="lib-card-media">
            <img src="${escapeHtml(img.url)}" alt="${escapeHtml(img.prompt)}" loading="lazy" />
            <div class="lib-card-actions">
              <button class="icon-btn-sm" data-lib-act="promote-ref" data-id="${escapeHtml(img.id)}" title="Lưu tham chiếu">★</button>
              <button class="icon-btn-sm danger" data-lib-act="delete-image" data-id="${escapeHtml(img.id)}" title="Xóa">✕</button>
            </div>
          </div>
          <div class="lib-card-meta" title="${escapeHtml(img.prompt)}">${escapeHtml(img.prompt)}</div>
        </div>
      `).join("");
    } else {
      if (videos.length === 0) {
        grid.innerHTML = `<div class="empty-mini">Chưa có video nào được tạo.</div>`;
        return;
      }
      const sorted = [...videos].sort((a, b) => new Date(b.created_at || 0) - new Date(a.created_at || 0));
      grid.innerHTML = sorted.map((v) => `
        <div class="lib-card" data-lib-kind="video" data-lib-id="${escapeHtml(v.id)}">
          <div class="lib-card-media">
            <video preload="metadata" src="${escapeHtml(v.url)}"></video>
            <div class="lib-card-actions">
              <button class="icon-btn-sm danger" data-lib-act="delete-video" data-id="${escapeHtml(v.id)}" title="Xóa">✕</button>
            </div>
          </div>
          <div class="lib-card-meta" title="${escapeHtml(v.prompt)}">${escapeHtml(v.prompt)}</div>
        </div>
      `).join("");
    }
  }

  function openLightbox(asset) {
    if (!asset) return;
    state.lightboxAsset = asset;
    $("lightbox-img").src = asset.url;
    $("lightbox-prompt").textContent = asset.prompt || asset.label || "";
    const resLabel = formatResolution(asset.size, asset.resolution);
    $("lightbox-meta").innerHTML = [
      `<span class="model-lock-pill">${asset.kind === "ref" ? "Tham chiếu" : "muse-image"}</span>`,
      resLabel ? `<span class="model-lock-pill">${escapeHtml(resLabel)}</span>` : "",
      asset.created_at ? `<span class="model-lock-pill">${escapeHtml(formatTime(asset.created_at))}</span>` : "",
    ].join("");
    const dl = $("lb-btn-download");
    dl.href = asset.url;
    dl.download = asset.filename || "muse-image.png";
    openModal("modal-lightbox");
  }

  // =========================================================================
  // Right Slide-Over AI Assistant Drawer (Chat Muse AI)
  // =========================================================================
  function renderChatSessions() {
    const sel = $("chat-session-select");
    const delBtn = $("btn-delete-chat");
    const chats = state.project?.chats || [];
    if (chats.length === 0) {
      sel.innerHTML = `<option value="">Chưa có phiên chat</option>`;
      delBtn.classList.add("hidden");
      return;
    }
    sel.innerHTML = chats.map((c) => `
      <option value="${escapeHtml(c.id)}" ${c.id === state.activeChatId ? "selected" : ""}>
        ${escapeHtml(c.title || "Chat mới")} (${c.message_count || 0})
      </option>
    `).join("");
    delBtn.classList.toggle("hidden", !state.activeChatId);
  }

  function renderChatAttachedRefs() {
    const el = $("chat-attached-refs");
    if (!el) return;
    el.innerHTML = state.chatRefIds.map((id) => {
      const ref = (state.project?.references || []).find((r) => r.id === id);
      if (!ref) return "";
      const label = ref.label || ref.filename;
      return `
        <div class="attached-ref-chip">
          <img src="${escapeHtml(ref.url)}" alt="${escapeHtml(label)}" />
          <span>${escapeHtml(label)}</span>
          <button class="chip-remove" data-chat-remove-ref="${escapeHtml(id)}" title="Gỡ">&times;</button>
        </div>
      `;
    }).join("");
  }

  async function loadChatSession(chatId) {
    if (!state.activeProjectId || !chatId) return;
    try {
      const session = await apiFetch(
        `/api/projects/${encodeURIComponent(state.activeProjectId)}/chats/${encodeURIComponent(chatId)}`
      );
      state.activeChatId = session.id;
      state.activeChat = session;
      renderChatSessions();
      renderChatMessages();
    } catch {
      // ignore
    }
  }

  async function createNewChat(title = "Chat mới") {
    if (!state.activeProjectId) return null;
    try {
      const session = await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/chats`, {
        method: "POST",
        body: { title, model: "muse-chat" },
      });
      if (state.project) {
        state.project.chats.unshift({
          id: session.id,
          title: session.title,
          model: session.model,
          message_count: 0,
          created_at: session.created_at,
          updated_at: session.updated_at,
        });
      }
      state.activeChatId = session.id;
      state.activeChat = session;
      renderChatSessions();
      renderChatMessages();
      return session;
    } catch (err) {
      showToast(`Không tạo được phiên chat: ${err.message}`, "error");
      return null;
    }
  }

  function renderChatMessages() {
    const container = $("chat-messages");
    const msgs = state.activeChat?.messages || [];
    if (msgs.length === 0) {
      container.innerHTML = `
        <div class="chat-welcome">
          <h4>Trợ lý Canvas Muse AI</h4>
          <p>Lên ý tưởng prompt, phân tích ảnh đang chọn trên Bảng Vẽ hoặc đẩy thẳng prompt thành Ảnh/Video.</p>
        </div>
      `;
      return;
    }

    container.innerHTML = msgs.map((m, idx) => {
      const role = m.role === "user" ? "user" : "assistant";
      const attachmentsHtml = (m.attachments && m.attachments.length > 0)
        ? `<div class="chat-msg-refs">${m.attachments.filter((a) => a.url).map((a) => `<img src="${escapeHtml(a.url)}" alt="${escapeHtml(a.label || a.filename)}" />`).join("")}</div>`
        : "";
      const bodyHtml = role === "assistant"
        ? `<div class="md-content">${renderMarkdown(m.content || "")}</div>`
        : escapeHtml(m.content || "").replace(/\n/g, "<br/>");
      const actionsHtml = role === "assistant"
        ? `<div class="chat-msg-actions">
            <button class="btn btn-ghost btn-xs" data-chat-act="copy" data-idx="${idx}">Copy</button>
            <button class="btn btn-ghost btn-xs" data-chat-act="to-image" data-idx="${idx}">→ Tạo Ảnh lên Canvas</button>
            <button class="btn btn-ghost btn-xs" data-chat-act="to-video" data-idx="${idx}">→ Tạo Video lên Canvas</button>
          </div>`
        : "";

      return `
        <div class="chat-msg ${role}">
          ${attachmentsHtml}
          <div class="chat-bubble">${bodyHtml}</div>
          ${actionsHtml}
        </div>
      `;
    }).join("");
    container.scrollTop = container.scrollHeight;
  }

  async function sendChatMessage() {
    if (!state.activeProjectId || state.isSendingChat) return;
    const input = $("chat-input");
    const content = input.value.trim();
    if (!content) return;

    if (!state.activeChatId) {
      const created = await createNewChat(content.slice(0, 40) + (content.length > 40 ? "..." : ""));
      if (!created) return;
    }

    const attachedIds = [...state.chatRefIds];
    const attachmentsPreview = attachedIds
      .map((id) => (state.project?.references || []).find((r) => r.id === id))
      .filter(Boolean)
      .map((r) => ({ kind: "reference", ref_id: r.id, filename: r.filename, url: r.url, label: r.label }));

    input.value = "";
    state.chatRefIds = [];
    renderChatAttachedRefs();

    state.activeChat.messages.push({ id: "tmp-u-" + Date.now(), role: "user", content, attachments: attachmentsPreview });
    const assistantMsg = { id: "tmp-a-" + Date.now(), role: "assistant", content: "", attachments: [] };
    state.activeChat.messages.push(assistantMsg);
    renderChatMessages();

    const container = $("chat-messages");
    const lastBubble = container.querySelector(".chat-msg.assistant:last-child .chat-bubble");

    state.isSendingChat = true;
    const btn = $("btn-send-chat");
    btn.disabled = true;
    btn.querySelector(".btn-spinner").classList.remove("hidden");

    try {
      const res = await fetch(
        `/api/projects/${encodeURIComponent(state.activeProjectId)}/chats/${encodeURIComponent(state.activeChatId)}/messages`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content, reference_ids: attachedIds, model: "muse-chat", stream: true }),
        }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);

      const ct = res.headers.get("content-type") || "";
      if (ct.includes("text/event-stream") && res.body) {
        const reader = res.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() || "";
          for (const rawLine of lines) {
            const line = rawLine.trim();
            if (!line.startsWith("data:")) continue;
            const jsonStr = line.slice(5).trim();
            if (!jsonStr || jsonStr === "[DONE]") continue;
            try {
              const evt = JSON.parse(jsonStr);
              if (evt.delta) {
                assistantMsg.content += evt.delta;
                if (lastBubble) {
                  lastBubble.innerHTML = `<div class="md-content">${renderMarkdown(assistantMsg.content)}</div>`;
                  container.scrollTop = container.scrollHeight;
                }
              }
              if (evt.done && evt.message) {
                assistantMsg.content = evt.message.content ?? assistantMsg.content;
              }
            } catch {
              // ignore
            }
          }
        }
        renderChatMessages();
      } else {
        const data = await res.json();
        if (data.assistant_message) assistantMsg.content = data.assistant_message.content || "";
        renderChatMessages();
      }

      state.project.chats = await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/chats`);
      renderChatSessions();
    } catch (err) {
      assistantMsg.content = `⚠️ Lỗi: ${err.message}`;
      renderChatMessages();
      showToast(`Gửi tin nhắn thất bại: ${err.message}`, "error");
    } finally {
      state.isSendingChat = false;
      btn.disabled = false;
      btn.querySelector(".btn-spinner").classList.add("hidden");
    }
  }

  // =========================================================================
  // Realtime SSE Sync (/api/events)
  // =========================================================================
  function connectSSE() {
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }

    const es = new EventSource("/api/events");
    state.eventSource = es;

    es.onmessage = async (event) => {
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      const type = data.type;
      if (!type || type === "connected") return;

      const pid = data.project_id;
      const isCurrent = Boolean(pid && pid === state.activeProjectId);

      switch (type) {
        case "settings_updated":
          await loadHealth(true);
          break;
        case "project_created":
          await refreshProjectListCounts();
          if (!state.activeProjectId && data.project?.id) {
            await selectProject(data.project.id, { silent: true });
          }
          break;
        case "project_updated":
          await refreshProjectListCounts();
          if (isCurrent && data.project) {
            state.project.name = data.project.name || state.project.name;
            renderEmptyVisibility();
          }
          break;
        case "project_deleted":
          await refreshProjectListCounts();
          if (isCurrent) await loadProjects();
          break;
        case "canvas_updated":
          if (isCurrent && !state.canvasDragging) await loadCanvas(pid);
          break;
        case "ref_added":
        case "ref_updated":
        case "ref_deleted":
          await refreshProjectListCounts();
          if (isCurrent && state.project) {
            state.project.references = await apiFetch(`/api/projects/${encodeURIComponent(pid)}/references`);
            renderLibrary();
            if (!state.canvasDragging) await loadCanvas(pid);
          }
          break;
        case "image_created":
        case "image_deleted":
          await refreshProjectListCounts();
          if (isCurrent && state.project) {
            state.project.images = await apiFetch(`/api/projects/${encodeURIComponent(pid)}/images`);
            renderLibrary();
            if (!state.canvasDragging) await loadCanvas(pid);
            if (type === "image_created") showToast("Ảnh mới đã xuất hiện trên Bảng Vẽ!", "success");
          }
          break;
        case "video_job_updated":
        case "video_created":
        case "video_deleted":
          await refreshProjectListCounts();
          if (isCurrent && state.project) {
            const vData = await apiFetch(`/api/projects/${encodeURIComponent(pid)}/videos`);
            state.project.videos = vData.videos || [];
            state.project.video_jobs = vData.video_jobs || [];
            renderActiveJobsPill();
            renderLibrary();
            if (!state.canvasDragging) await loadCanvas(pid);
            if (type === "video_created") showToast("Video mới đã hoàn tất trên Bảng Vẽ!", "success");
          }
          break;
        case "chat_updated":
        case "chat_deleted":
          if (isCurrent && state.project) {
            state.project.chats = await apiFetch(`/api/projects/${encodeURIComponent(pid)}/chats`);
            renderChatSessions();
            if (!state.isSendingChat && data.chat_id && data.chat_id === state.activeChatId) {
              if (type === "chat_deleted") {
                state.activeChatId = null;
                state.activeChat = null;
                renderChatMessages();
              } else {
                await loadChatSession(state.activeChatId);
              }
            }
          }
          break;
        default:
          break;
      }
    };

    es.onerror = () => {
      es.close();
      state.eventSource = null;
      clearTimeout(state.sseReconnectTimer);
      state.sseReconnectTimer = setTimeout(connectSSE, 3500);
    };
  }

  // =========================================================================
  // Drag & Drop Helper
  // =========================================================================
  function bindDropZone(el, { onFiles, onMuseRef }) {
    if (!el) return;
    ["dragenter", "dragover"].forEach((evt) => {
      el.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.classList.add("drag-over");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      el.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        el.classList.remove("drag-over");
      });
    });
    el.addEventListener("drop", async (e) => {
      const refJson = e.dataTransfer?.getData("application/x-muse-ref");
      if (refJson && onMuseRef) {
        try {
          await onMuseRef(JSON.parse(refJson), e);
          return;
        } catch {
          // ignore
        }
      }
      const files = e.dataTransfer?.files;
      if (files && files.length > 0 && onFiles) {
        await onFiles(files, e);
      }
    });
  }

  // =========================================================================
  // Canvas Pointer & Keyboard Interactions
  // =========================================================================
  function bindCanvasInteractions() {
    const vpEl = $("canvas-viewport");
    const nodesLayer = $("canvas-nodes-layer");
    const edgesSvg = $("canvas-edges-svg");
    const tempEdge = $("canvas-temp-edge");

    let mode = null; // "pan" | "drag-node" | "connect"
    let spacePressed = false;
    let panStart = null;
    let dragNodeState = null;
    let connectState = null;

    window.addEventListener("keydown", (e) => {
      const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
      if (typing) return;

      if (e.code === "Space") {
        spacePressed = true;
        vpEl.classList.add("panning");
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) redoCanvas(); else undoCanvas();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
        e.preventDefault();
        redoCanvas();
      } else if (e.key.toLowerCase() === "v") {
        setCanvasTool("select");
      } else if (e.key.toLowerCase() === "h") {
        setCanvasTool("hand");
      } else if (e.key.toLowerCase() === "i") {
        if (state.activeProjectId) $("ref-file-input").click();
      } else if (e.key.toLowerCase() === "t") {
        const pos = getNextSpawnCoords();
        addCanvasNode("note", pos.x, pos.y, { title: "Ghi chú / Prompt", text: "" });
      } else if (e.key.toLowerCase() === "f") {
        fitCanvasToView();
      }
    });

    window.addEventListener("keyup", (e) => {
      if (e.code === "Space") {
        spacePressed = false;
        if (mode !== "pan") vpEl.classList.remove("panning");
      }
    });

    vpEl.addEventListener("wheel", (e) => {
      if (e.target.closest("textarea")) return;
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.1 : 0.9;
      zoomCanvasAt(state.canvas.viewport.zoom * factor, e.clientX, e.clientY);
    }, { passive: false });

    vpEl.addEventListener("pointerdown", (e) => {
      // Close project popover on canvas click
      $("project-popover").classList.add("hidden");

      const outPort = e.target.closest(".ic-port.port-out");
      if (outPort && !spacePressed && state.tool !== "hand") {
        e.stopPropagation();
        const sourceId = outPort.dataset.nodeId;
        const p1 = getNodePortCoords(sourceId, "out");
        if (!p1) return;
        mode = "connect";
        vpEl.classList.add("connecting");
        connectState = { sourceId, x1: p1.x, y1: p1.y };
        tempEdge.classList.remove("hidden");
        tempEdge.setAttribute("d", buildBezierPath(p1.x, p1.y, p1.x, p1.y));
        return;
      }

      const nodeEl = e.target.closest(".ic-node");
      if (nodeEl && !spacePressed && state.tool !== "hand") {
        if (e.target.closest(".node-micro-bar") || e.target.closest("textarea") || e.target.closest("video") || e.target.closest(".ic-port")) {
          return;
        }
        const nodeId = nodeEl.dataset.nodeId;
        if (e.shiftKey) {
          if (state.selectedNodeIds.includes(nodeId)) {
            state.selectedNodeIds = state.selectedNodeIds.filter((id) => id !== nodeId);
          } else {
            state.selectedNodeIds.push(nodeId);
          }
        } else if (!state.selectedNodeIds.includes(nodeId)) {
          state.selectedNodeIds = [nodeId];
        }
        nodesLayer.querySelectorAll(".ic-node").forEach((el) => {
          el.classList.toggle("selected", state.selectedNodeIds.includes(el.dataset.nodeId));
        });

        const node = state.canvas.nodes.find((n) => n.id === nodeId);
        if (!node) return;
        mode = "drag-node";
        state.canvasDragging = true;
        dragNodeState = {
          nodeId,
          startClientX: e.clientX,
          startClientY: e.clientY,
          origX: node.x,
          origY: node.y,
          moved: false,
          snapshotPushed: false,
        };
        return;
      }

      if (e.button === 0 || e.button === 1) {
        if (!e.shiftKey && !spacePressed && state.tool !== "hand") {
          state.selectedNodeIds = [];
          nodesLayer.querySelectorAll(".ic-node.selected").forEach((el) => el.classList.remove("selected"));
        }
        mode = "pan";
        vpEl.classList.add("panning");
        panStart = {
          clientX: e.clientX,
          clientY: e.clientY,
          origX: state.canvas.viewport.x,
          origY: state.canvas.viewport.y,
        };
      }
    });

    window.addEventListener("pointermove", (e) => {
      if (mode === "pan" && panStart) {
        state.canvas.viewport.x = panStart.origX + (e.clientX - panStart.clientX);
        state.canvas.viewport.y = panStart.origY + (e.clientY - panStart.clientY);
        applyCanvasTransform();
      } else if (mode === "drag-node" && dragNodeState) {
        const dx = (e.clientX - dragNodeState.startClientX) / state.canvas.viewport.zoom;
        const dy = (e.clientY - dragNodeState.startClientY) / state.canvas.viewport.zoom;
        if (!dragNodeState.moved && Math.hypot(dx, dy) > 3) {
          dragNodeState.moved = true;
          if (!dragNodeState.snapshotPushed) {
            pushUndoSnapshot();
            dragNodeState.snapshotPushed = true;
          }
        }
        if (dragNodeState.moved) {
          const node = state.canvas.nodes.find((n) => n.id === dragNodeState.nodeId);
          if (node) {
            node.x = Math.round(dragNodeState.origX + dx);
            node.y = Math.round(dragNodeState.origY + dy);
            const el = nodesLayer.querySelector(`[data-node-id="${CSS.escape(node.id)}"]`);
            if (el) el.style.transform = `translate(${node.x}px, ${node.y}px)`;
            renderCanvasEdges();
            renderCanvasMinimap();
          }
        }
      } else if (mode === "connect" && connectState) {
        const pt = screenToWorld(e.clientX, e.clientY);
        tempEdge.setAttribute("d", buildBezierPath(connectState.x1, connectState.y1, pt.x, pt.y));
      }
    });

    window.addEventListener("pointerup", async (e) => {
      if (mode === "pan") {
        mode = null;
        panStart = null;
        if (!spacePressed) vpEl.classList.remove("panning");
        scheduleViewportSave();
      } else if (mode === "drag-node" && dragNodeState) {
        const { nodeId, moved } = dragNodeState;
        mode = null;
        dragNodeState = null;
        state.canvasDragging = false;
        if (moved && state.activeProjectId) {
          const node = state.canvas.nodes.find((n) => n.id === nodeId);
          if (node) {
            try {
              await apiFetch(
                `/api/projects/${encodeURIComponent(state.activeProjectId)}/canvas/nodes/${encodeURIComponent(node.id)}`,
                { method: "PATCH", body: { x: node.x, y: node.y } }
              );
            } catch {
              // ignore
            }
          }
        }
      } else if (mode === "connect" && connectState) {
        tempEdge.classList.add("hidden");
        vpEl.classList.remove("connecting");
        const elAt = document.elementFromPoint(e.clientX, e.clientY);
        const targetId = elAt?.closest(".ic-port.port-in")?.dataset.nodeId || elAt?.closest(".ic-node")?.dataset.nodeId;
        const sourceId = connectState.sourceId;
        mode = null;
        connectState = null;
        if (targetId && targetId !== sourceId) {
          await connectCanvasNodes(sourceId, targetId);
        }
      }
    });

    // Edge delete click
    edgesSvg.addEventListener("click", async (e) => {
      const del = e.target.closest("[data-edge-act='delete']");
      if (del && del.dataset.edgeId) {
        e.stopPropagation();
        await deleteCanvasEdge(del.dataset.edgeId);
      }
    });

    // Node floating micro-toolbar actions
    nodesLayer.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-node-act]");
      if (!btn) return;
      e.stopPropagation();
      const act = btn.dataset.nodeAct;
      const nodeId = btn.dataset.nodeId;
      const node = state.canvas.nodes.find((n) => n.id === nodeId);
      if (!node) return;
      const info = resolveCanvasNodeAsset(node);

      if (act === "delete") {
        await deleteCanvasNode(nodeId);
      } else if (act === "use-ref") {
        if (node.type === "reference" && info.refId) {
          attachToComposer({ kind: "ref", id: info.refId, url: info.url, label: info.label });
          showToast("Đã đính kèm làm ảnh tham chiếu.", "info");
        } else if (node.type === "image" && info.imageId) {
          attachToComposer({ kind: "image", id: info.imageId, url: info.url, label: "Ảnh đã tạo" });
          showToast("Đã đính kèm ảnh vào thanh Tạo.", "info");
        }
        $("composer-prompt").focus();
      } else if (act === "to-video") {
        setComposerMode("video");
        if (node.type === "reference" && info.refId) {
          attachToComposer({ kind: "ref", id: info.refId, url: info.url, label: info.label }, true);
        } else if (node.type === "image" && info.imageId) {
          attachToComposer({ kind: "image", id: info.imageId, url: info.url, label: "Ảnh khung đầu" }, true);
        }
        $("composer-prompt").focus();
        showToast("Đã chuyển sang Tạo Video (≤10s) với ảnh này làm khung đầu.", "info");
      } else if (act === "lightbox") {
        openLightbox({
          kind: node.type === "reference" ? "ref" : "image",
          id: info.imageId || info.refId,
          url: info.url,
          prompt: info.prompt,
          label: info.label,
          size: info.size,
          resolution: info.resolution,
          filename: info.filename,
          created_at: info.created_at,
        });
      } else if (act === "reuse-prompt") {
        $("composer-prompt").value = info.prompt || "";
        $("composer-prompt").focus();
      } else if (act === "use-note-prompt") {
        $("composer-prompt").value = info.text || "";
        $("composer-prompt").focus();
        showToast("Đã đưa ghi chú vào ô Prompt.", "info");
      }
    });

    // Note inline save on change
    nodesLayer.addEventListener("change", async (e) => {
      const ta = e.target.closest(".ic-note-textarea");
      if (!ta || !state.activeProjectId) return;
      const nodeId = ta.dataset.noteNodeId;
      const node = state.canvas.nodes.find((n) => n.id === nodeId);
      if (!node) return;
      pushUndoSnapshot();
      node.data = { ...(node.data || {}), text: ta.value };
      try {
        await apiFetch(
          `/api/projects/${encodeURIComponent(state.activeProjectId)}/canvas/nodes/${encodeURIComponent(nodeId)}`,
          { method: "PATCH", body: { data: node.data } }
        );
      } catch {
        // ignore
      }
    });

    // Drop local files OR Library ref cards anywhere onto Canvas
    bindDropZone(vpEl, {
      onFiles: async (files, dropEvent) => {
        const pt = dropEvent ? screenToWorld(dropEvent.clientX, dropEvent.clientY) : getNextSpawnCoords();
        await uploadReferenceFiles(files, { canvasPt: pt });
      },
      onMuseRef: async (ref, dropEvent) => {
        if (!ref?.id) return;
        const pt = dropEvent ? screenToWorld(dropEvent.clientX, dropEvent.clientY) : getNextSpawnCoords();
        await addCanvasNode("reference", Math.round(pt.x), Math.round(pt.y), {
          ref_id: ref.id,
          url: ref.url,
          label: ref.label || "Tham chiếu",
        });
      },
    });

    // Minimap click to pan
    $("canvas-minimap").addEventListener("click", (e) => {
      const svg = $("canvas-minimap-svg");
      const rect = svg.getBoundingClientRect();
      const minX = parseFloat(svg.dataset.minX || "0");
      const minY = parseFloat(svg.dataset.minY || "0");
      const scale = parseFloat(svg.dataset.scale || "1");
      const worldX = minX + (e.clientX - rect.left) / scale;
      const worldY = minY + (e.clientY - rect.top) / scale;
      const vpRect = vpEl.getBoundingClientRect();
      const z = state.canvas.viewport.zoom;
      state.canvas.viewport.x = vpRect.width / 2 - worldX * z;
      state.canvas.viewport.y = vpRect.height / 2 - worldY * z;
      applyCanvasTransform();
      scheduleViewportSave();
    });
  }

  // =========================================================================
  // UI Event Bindings
  // =========================================================================
  function bindEvents() {
    // Theme
    $("btn-theme-toggle").addEventListener("click", () => {
      applyTheme(state.theme === "dark" ? "light" : "dark");
    });

    // Gateway refresh
    $("gateway-status").addEventListener("click", () => loadHealth(false));

    // Project switcher popover
    $("btn-project-switcher").addEventListener("click", (e) => {
      e.stopPropagation();
      $("project-popover").classList.toggle("hidden");
    });

    // Drawers
    $("btn-toggle-library").addEventListener("click", () => toggleDrawer("drawer-library"));
    $("btn-toggle-chat").addEventListener("click", () => toggleDrawer("drawer-chat"));
    document.querySelectorAll(".drawer-close").forEach((btn) => {
      btn.addEventListener("click", () => {
        $(btn.dataset.closeDrawer).classList.add("hidden");
        $("btn-toggle-library").classList.remove("active");
        $("btn-toggle-chat").classList.remove("active");
      });
    });

    // Left vertical tool dock
    $("tool-select").addEventListener("click", () => setCanvasTool("select"));
    $("tool-hand").addEventListener("click", () => setCanvasTool("hand"));
    $("tool-upload").addEventListener("click", () => {
      if (!state.activeProjectId) { showToast("Hãy chọn một dự án trước.", "error"); return; }
      $("ref-file-input").click();
    });
    $("btn-drawer-upload").addEventListener("click", () => {
      if (!state.activeProjectId) { showToast("Hãy chọn một dự án trước.", "error"); return; }
      $("ref-file-input").click();
    });
    $("ref-file-input").addEventListener("change", async (e) => {
      if (e.target.files && e.target.files.length > 0) {
        await uploadReferenceFiles(e.target.files, { canvasPt: getNextSpawnCoords() });
        e.target.value = "";
      }
    });
    $("tool-note").addEventListener("click", () => {
      const pos = getNextSpawnCoords();
      addCanvasNode("note", pos.x, pos.y, { title: "Ghi chú / Prompt", text: "" });
    });
    $("btn-canvas-fit").addEventListener("click", fitCanvasToView);
    $("btn-canvas-undo").addEventListener("click", undoCanvas);
    $("btn-canvas-redo").addEventListener("click", redoCanvas);

    // Bottom-left Zoom & Minimap
    $("btn-canvas-zoom-in").addEventListener("click", () => zoomCanvasAt(state.canvas.viewport.zoom + 0.15));
    $("btn-canvas-zoom-out").addEventListener("click", () => zoomCanvasAt(state.canvas.viewport.zoom - 0.15));
    $("btn-toggle-minimap").addEventListener("click", () => {
      $("canvas-minimap").classList.toggle("hidden");
      renderCanvasMinimap();
    });

    // Bottom-center Composer Dock
    $("mode-image").addEventListener("click", () => setComposerMode("image"));
    $("mode-video").addEventListener("click", () => setComposerMode("video"));
    $("btn-composer-submit").addEventListener("click", submitComposer);
    $("composer-prompt").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        submitComposer();
      }
    });
    $("composer-attached-refs").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-composer-remove]");
      if (!btn) return;
      const idx = parseInt(btn.dataset.composerRemove, 10);
      state.composerRefs.splice(idx, 1);
      renderComposerRefs();
    });
    bindDropZone($("composer-dock"), {
      onFiles: (files) => uploadReferenceFiles(files, { attachToComposer: true }),
      onMuseRef: (ref) => attachToComposer({ kind: "ref", id: ref.id, url: ref.url, label: ref.label || "Tham chiếu" }),
    });

    // Modals close
    document.querySelectorAll(".modal-close").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });
    document.querySelectorAll(".modal-backdrop").forEach((bd) => {
      bd.addEventListener("click", (e) => { if (e.target === bd) bd.classList.add("hidden"); });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        $("project-popover").classList.add("hidden");
        document.querySelectorAll(".modal-backdrop:not(.hidden)").forEach((m) => m.classList.add("hidden"));
      }
    });

    // Project CRUD
    const openNewProject = () => {
      $("project-popover").classList.add("hidden");
      $("form-new-project").reset();
      openModal("modal-new-project");
      setTimeout(() => $("new-proj-name").focus(), 40);
    };
    $("btn-new-project").addEventListener("click", openNewProject);
    $("btn-empty-new-project").addEventListener("click", openNewProject);

    $("form-new-project").addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = $("new-proj-name").value.trim();
      const folder_path = $("new-proj-folder").value.trim() || null;
      const description = $("new-proj-desc").value.trim();
      if (!name) return;
      try {
        const proj = await apiFetch("/api/projects", { method: "POST", body: { name, folder_path, description } });
        closeModal("modal-new-project");
        await refreshProjectListCounts();
        await selectProject(proj.id);
        showToast(`Đã tạo dự án "${proj.name}".`, "success");
      } catch (err) {
        showToast(`Tạo dự án thất bại: ${err.message}`, "error");
      }
    });

    const openFolderModal = () => {
      $("project-popover").classList.add("hidden");
      $("form-open-folder").reset();
      openModal("modal-open-folder");
      setTimeout(() => $("open-folder-path").focus(), 40);
    };
    $("btn-open-folder").addEventListener("click", openFolderModal);
    $("btn-empty-open-folder").addEventListener("click", openFolderModal);

    $("form-open-folder").addEventListener("submit", async (e) => {
      e.preventDefault();
      const folder_path = $("open-folder-path").value.trim();
      if (!folder_path) return;
      try {
        const proj = await apiFetch("/api/projects/open", { method: "POST", body: { folder_path } });
        closeModal("modal-open-folder");
        await refreshProjectListCounts();
        await selectProject(proj.id);
        showToast(`Đã mở thư mục "${proj.name}".`, "success");
      } catch (err) {
        showToast(`Không mở được thư mục: ${err.message}`, "error");
      }
    });

    $("project-list").addEventListener("click", async (e) => {
      const actionBtn = e.target.closest("[data-action]");
      if (actionBtn) {
        e.stopPropagation();
        const action = actionBtn.dataset.action;
        const id = actionBtn.dataset.id;
        const proj = state.projects.find((p) => p.id === id);
        if (action === "open-explorer") {
          try { await apiFetch(`/api/projects/${encodeURIComponent(id)}/open-folder`, { method: "POST" }); }
          catch (err) { showToast(`Không mở được Explorer: ${err.message}`, "error"); }
        } else if (action === "rename-project" && proj) {
          $("project-popover").classList.add("hidden");
          $("rename-proj-id").value = proj.id;
          $("rename-proj-name").value = proj.name;
          $("rename-proj-desc").value = proj.description || "";
          openModal("modal-rename-project");
        } else if (action === "delete-project" && proj) {
          $("project-popover").classList.add("hidden");
          $("delete-proj-id").value = proj.id;
          $("delete-proj-name").textContent = proj.name;
          $("delete-proj-files").checked = false;
          openModal("modal-delete-project");
        }
        return;
      }
      const item = e.target.closest(".project-item");
      if (item && item.dataset.projectId) await selectProject(item.dataset.projectId);
    });

    $("form-rename-project").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = $("rename-proj-id").value;
      const name = $("rename-proj-name").value.trim();
      const description = $("rename-proj-desc").value.trim();
      if (!id || !name) return;
      try {
        const updated = await apiFetch(`/api/projects/${encodeURIComponent(id)}`, { method: "PATCH", body: { name, description } });
        closeModal("modal-rename-project");
        await refreshProjectListCounts();
        if (state.activeProjectId === id && state.project) {
          state.project.name = updated.name;
          renderEmptyVisibility();
        }
        showToast("Đã đổi tên dự án.", "success");
      } catch (err) {
        showToast(`Đổi tên thất bại: ${err.message}`, "error");
      }
    });

    $("form-delete-project").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = $("delete-proj-id").value;
      const deleteFiles = $("delete-proj-files").checked;
      if (!id) return;
      try {
        await apiFetch(`/api/projects/${encodeURIComponent(id)}?delete_files=${deleteFiles ? "true" : "false"}`, { method: "DELETE" });
        closeModal("modal-delete-project");
        if (state.activeProjectId === id) {
          state.activeProjectId = null;
          state.project = null;
          localStorage.removeItem("muse_studio_last_project");
        }
        await loadProjects();
        showToast("Đã xóa dự án.", "success");
      } catch (err) {
        showToast(`Xóa dự án thất bại: ${err.message}`, "error");
      }
    });

    // Settings + MCP Config
    $("btn-open-settings").addEventListener("click", async () => {
      try {
        const s = await apiFetch("/api/settings");
        state.settings = s;
        $("set-gateway-url").value = s.gateway_url || "";
        $("set-api-key").value = s.api_key || "";
        $("set-projects-dir").value = s.default_projects_dir || "";
        openModal("modal-settings");
        loadMcpConfig();
      } catch (err) {
        showToast(`Không tải được cài đặt: ${err.message}`, "error");
      }
    });

    $("btn-copy-mcp-json").addEventListener("click", async () => {
      if (!state.mcpConfigText) return;
      try {
        await navigator.clipboard.writeText(state.mcpConfigText);
        showToast("Đã sao chép cấu hình MCP JSON!", "success");
      } catch {
        showToast("Không thể sao chép tự động.", "error");
      }
    });

    $("form-settings").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/api/settings", {
          method: "PUT",
          body: {
            gateway_url: $("set-gateway-url").value.trim(),
            api_key: $("set-api-key").value.trim(),
            default_projects_dir: $("set-projects-dir").value.trim(),
          },
        });
        closeModal("modal-settings");
        await loadHealth(true);
        showToast("Đã lưu cài đặt thành công.", "success");
      } catch (err) {
        showToast(`Lưu cài đặt thất bại: ${err.message}`, "error");
      }
    });

    // Library drawer filters & actions
    document.querySelectorAll("[data-lib-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.libraryTab = btn.dataset.libTab;
        document.querySelectorAll("[data-lib-tab]").forEach((b) => b.classList.toggle("active", b === btn));
        renderLibrary();
      });
    });

    $("library-grid").addEventListener("dragstart", (e) => {
      const card = e.target.closest(".lib-card[data-lib-kind='ref']");
      if (!card) return;
      const ref = (state.project?.references || []).find((r) => r.id === card.dataset.libId);
      if (!ref) return;
      e.dataTransfer.setData("application/x-muse-ref", JSON.stringify({ id: ref.id, url: ref.url, label: ref.label || ref.filename }));
    });

    $("library-grid").addEventListener("click", async (e) => {
      const actBtn = e.target.closest("[data-lib-act]");
      if (actBtn) {
        e.stopPropagation();
        const act = actBtn.dataset.libAct;
        const id = actBtn.dataset.id;
        if (act === "edit-ref") {
          const ref = (state.project?.references || []).find((r) => r.id === id);
          if (!ref) return;
          $("edit-ref-id").value = ref.id;
          $("edit-ref-label").value = ref.label || "";
          $("edit-ref-tag").value = ref.tag || "";
          openModal("modal-edit-ref");
        } else if (act === "delete-ref") {
          await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/references/${encodeURIComponent(id)}`, { method: "DELETE" });
          state.project.references = state.project.references.filter((r) => r.id !== id);
          renderLibrary();
          await loadCanvas(state.activeProjectId);
        } else if (act === "promote-ref") {
          await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/images/${encodeURIComponent(id)}/promote-ref`, {
            method: "POST",
            body: { label: "", tag: "Ảnh đã tạo" },
          });
          showToast("Đã lưu ảnh vào mục Tham chiếu.", "success");
        } else if (act === "delete-image") {
          await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/images/${encodeURIComponent(id)}`, { method: "DELETE" });
          state.project.images = state.project.images.filter((i) => i.id !== id);
          renderLibrary();
          await loadCanvas(state.activeProjectId);
        } else if (act === "delete-video") {
          await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/videos/${encodeURIComponent(id)}`, { method: "DELETE" });
          state.project.videos = state.project.videos.filter((v) => v.id !== id);
          renderLibrary();
          await loadCanvas(state.activeProjectId);
        }
        return;
      }

      const card = e.target.closest(".lib-card");
      if (!card) return;
      const kind = card.dataset.libKind;
      const id = card.dataset.libId;
      const pos = getNextSpawnCoords();
      if (kind === "ref") {
        const ref = (state.project?.references || []).find((r) => r.id === id);
        if (ref) {
          attachToComposer({ kind: "ref", id: ref.id, url: ref.url, label: ref.label || ref.filename });
          showToast("Đã đính kèm ảnh tham chiếu vào thanh Tạo.", "info");
        }
      } else if (kind === "image") {
        const img = (state.project?.images || []).find((i) => i.id === id);
        if (img) {
          await addCanvasNode("image", pos.x, pos.y, { image_id: img.id, url: img.url, prompt: img.prompt, size: img.size, resolution: img.resolution });
          showToast("Đã đưa ảnh lên Bảng Vẽ.", "info");
        }
      } else if (kind === "video") {
        const v = (state.project?.videos || []).find((item) => item.id === id);
        if (v) {
          await addCanvasNode("video", pos.x, pos.y, { video_id: v.id, url: v.url, prompt: v.prompt, size: v.size, duration: v.duration });
          showToast("Đã đưa video lên Bảng Vẽ.", "info");
        }
      }
    });

    $("form-edit-ref").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = $("edit-ref-id").value;
      const label = $("edit-ref-label").value.trim();
      const tag = $("edit-ref-tag").value.trim();
      if (!id || !state.activeProjectId) return;
      try {
        const updated = await apiFetch(
          `/api/projects/${encodeURIComponent(state.activeProjectId)}/references/${encodeURIComponent(id)}`,
          { method: "PATCH", body: { label, tag } }
        );
        const idx = state.project.references.findIndex((r) => r.id === id);
        if (idx >= 0) state.project.references[idx] = updated;
        closeModal("modal-edit-ref");
        renderLibrary();
        renderCanvasNodes();
        showToast("Đã cập nhật nhãn tham chiếu.", "success");
      } catch (err) {
        showToast(`Cập nhật thất bại: ${err.message}`, "error");
      }
    });

    // Lightbox buttons
    $("lb-btn-ref").addEventListener("click", () => {
      const a = state.lightboxAsset;
      if (!a) return;
      attachToComposer({ kind: a.kind, id: a.id, url: a.url, label: a.label || "Ảnh đã tạo" });
      closeModal("modal-lightbox");
      showToast("Đã đính kèm làm ảnh tham chiếu.", "info");
    });
    $("lb-btn-video").addEventListener("click", () => {
      const a = state.lightboxAsset;
      if (!a) return;
      setComposerMode("video");
      attachToComposer({ kind: a.kind, id: a.id, url: a.url, label: a.label || "Khung đầu" }, true);
      closeModal("modal-lightbox");
      $("composer-prompt").focus();
      showToast("Đã chuyển sang Tạo Video (≤10s).", "info");
    });
    $("lb-btn-reuse").addEventListener("click", () => {
      const a = state.lightboxAsset;
      if (!a) return;
      $("composer-prompt").value = a.prompt || "";
      closeModal("modal-lightbox");
      $("composer-prompt").focus();
    });

    // Chat Drawer
    $("btn-new-chat").addEventListener("click", () => createNewChat("Chat mới"));
    $("chat-session-select").addEventListener("change", (e) => { if (e.target.value) loadChatSession(e.target.value); });
    $("btn-delete-chat").addEventListener("click", async () => {
      if (!state.activeProjectId || !state.activeChatId) return;
      await apiFetch(`/api/projects/${encodeURIComponent(state.activeProjectId)}/chats/${encodeURIComponent(state.activeChatId)}`, { method: "DELETE" });
      state.project.chats = state.project.chats.filter((c) => c.id !== state.activeChatId);
      state.activeChatId = state.project.chats[0]?.id || null;
      if (state.activeChatId) await loadChatSession(state.activeChatId);
      else { state.activeChat = null; renderChatSessions(); renderChatMessages(); }
    });

    $("btn-chat-attach-selected").addEventListener("click", async () => {
      if (state.selectedNodeIds.length === 0) {
        showToast("Hãy chọn 1 hoặc nhiều node Ảnh / Tham chiếu trên Bảng Vẽ trước.", "info");
        return;
      }
      let added = 0;
      for (const id of state.selectedNodeIds) {
        const node = state.canvas.nodes.find((n) => n.id === id);
        if (!node) continue;
        const info = resolveCanvasNodeAsset(node);
        if (node.type === "reference" && info.refId && !state.chatRefIds.includes(info.refId)) {
          state.chatRefIds.push(info.refId);
          added++;
        } else if (node.type === "image" && info.imageId) {
          try {
            const promoted = await apiFetch(
              `/api/projects/${encodeURIComponent(state.activeProjectId)}/images/${encodeURIComponent(info.imageId)}/promote-ref`,
              { method: "POST", body: { label: "Ảnh phân tích", tag: "Chat" } }
            );
            if (promoted?.id && !state.chatRefIds.includes(promoted.id)) {
              state.chatRefIds.push(promoted.id);
              added++;
            }
          } catch {
            // ignore
          }
        }
      }
      renderChatAttachedRefs();
      if (added > 0) showToast(`Đã đính kèm ${added} ảnh vào Trợ lý AI.`, "success");
    });

    $("chat-attached-refs").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-chat-remove-ref]");
      if (!btn) return;
      state.chatRefIds = state.chatRefIds.filter((id) => id !== btn.dataset.chatRemoveRef);
      renderChatAttachedRefs();
    });

    bindDropZone($("chat-composer-dropzone"), {
      onFiles: (files) => uploadReferenceFiles(files, { attachToChat: true }),
      onMuseRef: (ref) => {
        if (ref.id && !state.chatRefIds.includes(ref.id)) {
          state.chatRefIds.push(ref.id);
          renderChatAttachedRefs();
        }
      },
    });

    $("btn-send-chat").addEventListener("click", sendChatMessage);
    $("chat-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendChatMessage();
      }
    });

    $("chat-messages").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-chat-act]");
      if (!btn) return;
      const act = btn.dataset.chatAct;
      const msg = state.activeChat?.messages?.[parseInt(btn.dataset.idx, 10)];
      if (!msg) return;
      if (act === "copy") {
        try { await navigator.clipboard.writeText(msg.content || ""); showToast("Đã sao chép.", "success"); }
        catch { showToast("Không thể sao chép.", "error"); }
      } else if (act === "to-image") {
        setComposerMode("image");
        $("composer-prompt").value = msg.content || "";
        $("composer-prompt").focus();
        showToast("Đã đẩy prompt sang Tạo Ảnh lên Canvas.", "info");
      } else if (act === "to-video") {
        setComposerMode("video");
        $("composer-prompt").value = msg.content || "";
        $("composer-prompt").focus();
        showToast("Đã đẩy prompt sang Tạo Video lên Canvas.", "info");
      }
    });

    bindCanvasInteractions();
  }

  // =========================================================================
  // Bootstrap
  // =========================================================================
  async function init() {
    applyTheme(state.theme);
    bindEvents();
    await loadHealth(true);
    await loadProjects();
    connectSSE();
    setInterval(() => loadHealth(true), 25000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
