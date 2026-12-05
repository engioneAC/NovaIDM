(() => {
  const host = document.createElement("nova-idm-overlay");
  const shadow = host.attachShadow({mode: "closed"});
  const panel = document.createElement("section");
  panel.className = "nova-panel";
  panel.hidden = true;
  panel.setAttribute("aria-label", "NovaIDM 视频下载");
  panel.innerHTML = `
    <div class="nova-bar" title="NovaIDM · 拖动调整位置，双击手柄重置">
      <span class="nova-drag" role="button" tabindex="0" aria-label="拖动下载条，双击重置位置" title="拖动调整位置，双击重置默认位置"><svg viewBox="0 0 8 12" aria-hidden="true"><circle cx="2" cy="2" r="1.1"/><circle cx="6" cy="2" r="1.1"/><circle cx="2" cy="6" r="1.1"/><circle cx="6" cy="6" r="1.1"/><circle cx="2" cy="10" r="1.1"/><circle cx="6" cy="10" r="1.1"/></svg></span>
      <button class="nova-toggle" type="button" aria-expanded="false" aria-controls="nova-streams"></button>
      <button class="nova-close" type="button" aria-label="关闭本页下载条" title="关闭">×</button>
    </div>
    <div id="nova-streams" class="nova-dropdown" hidden>
      <div class="nova-actions">
        <button class="nova-all" type="button">⬇ 下载全部</button>
        <button class="nova-ai" type="button">✨ GPT 选最佳</button>
      </div>
      <div class="nova-status" role="status"></div>
      <ul class="nova-list"></ul>
    </div>`;
  shadow.append(panel);

  const bar = panel.querySelector(".nova-bar");
  const dragHandle = panel.querySelector(".nova-drag");
  const toggle = panel.querySelector(".nova-toggle");
  const close = panel.querySelector(".nova-close");
  const dropdown = panel.querySelector(".nova-dropdown");
  const downloadAll = panel.querySelector(".nova-all");
  const ai = panel.querySelector(".nova-ai");
  const status = panel.querySelector(".nova-status");
  const list = panel.querySelector(".nova-list");

  let enabled = false;
  let dismissed = false;
  let sniffed = [];
  let pageUrl = location.href;
  let titleHint = "";
  let mediaRevision = 0;
  let streams = [];
  let selected;
  let aiBusy = false;
  let batchBusy = false;
  let styled = false;
  let frame = 0;
  let customPos = null;
  let dragState = null;
  let suppressClickUntil = 0;
  const POSITION_STORAGE_KEY = "floatingBarPositions";
  const DRAG_THRESHOLD_PX = 4;
  const VIEWPORT_MARGIN_PX = 8;
  const videos = new Set();
  const adaptedSite = /(?:^|\.)(?:bilibili\.com|youtube\.com|douyin\.com|tiktok\.com|xiaohongshu\.com|weibo\.(?:com|cn)|x\.com|twitter\.com)$/.test(location.hostname);
  const resizeObserver = new ResizeObserver(scheduleUpdate);
  const formatAliases = new Map([
    ["video/x-flv", "FLV"], ["video/x-matroska", "MKV"], ["video/quicktime", "MOV"],
    ["video/x-msvideo", "AVI"], ["video/mp2t", "TS"], ["video/3gpp", "3GP"],
    ["audio/mpeg", "MP3"], ["audio/mp4", "M4A"], ["audio/x-m4a", "M4A"], ["audio/x-wav", "WAV"]
  ]);

  async function send(type, data = {}) {
    const result = await chrome.runtime.sendMessage({type, ...data});
    if (!result?.ok) throw new Error(result?.error || "无法连接 NovaIDM");
    return result.data;
  }

  function requestPageMedia() {
    if (adaptedSite) window.postMessage({source: "NOVA_IDM_CONTENT", type: "REQUEST_PAGE_MEDIA"}, location.origin);
  }

  function handleNavigation() {
    if (location.href === pageUrl) return;
    const hashOnly = location.href.split("#")[0] === pageUrl.split("#")[0];
    pageUrl = location.href;
    if (hashOnly) return;
    titleHint = "";
    sniffed = [];
    mediaRevision += 1;
    selected = undefined;
    dismissed = false;
    requestPageMedia();
    const revision = mediaRevision;
    void send("GET_TAB_MEDIA").then((items) => {
      if (revision !== mediaRevision) return;
      sniffed = items;
      scheduleUpdate();
    }).catch(() => {});
    scheduleUpdate();
  }

  window.addEventListener("message", (event) => {
    const report = event.data;
    if (!adaptedSite || event.source !== window || event.origin !== location.origin || report?.source !== "NOVA_IDM_PAGE" ||
        !["PAGE_MEDIA", "PAGE_TITLE_HINT"].includes(report.type) || report.pageUrl !== location.href) return;
    handleNavigation();
    if (typeof report.pageTitle === "string" && report.pageTitle.trim()) titleHint = report.pageTitle.trim().slice(0, 300);
    void send("REPORT_PAGE_MEDIA", {
      pageUrl: report.pageUrl, pageTitle: report.pageTitle, site: report.site,
      media: report.media, youtubeMeta: report.youtubeMeta, douyinAwemeId: report.douyinAwemeId,
      douyinMeta: report.douyinMeta
    }).catch(() => {});
    scheduleUpdate();
  });

  function resolveUrl(value) {
    if (!value) return null;
    try {
      const url = new URL(value, document.baseURI);
      return ["http:", "https:"].includes(url.protocol) ? url : null;
    } catch {
      return null;
    }
  }

  function filename(url) {
    const name = url.pathname.split("/").pop();
    try {
      return decodeURIComponent(name);
    } catch {
      return name;
    }
  }

  function mediaFormat(item) {
    const mime = item.mime_type?.split(";")[0].trim().toLowerCase() || "";
    const ext = (item.ext || item.filename?.match(/\.(mp4|flv|webm|mkv|mov|avi|ts|3gp|m3u8|mpd|mp3|m4a|aac|ogg|flac|wav|opus)$/i)?.[1])?.toUpperCase();
    return item.format || (ext === "MPD" ? "DASH" : ext) || formatAliases.get(mime) ||
      (mime.endsWith("mpegurl") || item.kind === "hls" ? "M3U8" : "") ||
      (mime === "application/dash+xml" ? "DASH" : "") ||
      mime.match(/^(?:video|audio)\/(mp4|flv|webm|aac|ogg|flac|wav|opus)$/)?.[1].toUpperCase() || "";
  }

  function sizeLabel(size) {
    if (!(size > 0)) return "";
    if (size < 1024) return `${size} B`;
    if (size < 1024 ** 2) return `${(size / 1024).toFixed(2)} KB`;
    if (size < 1024 ** 3) return `${(size / 1024 ** 2).toFixed(2)} MB`;
    return `${(size / 1024 ** 3).toFixed(2)} GB`;
  }

  function collectLinks() {
    const links = new Map();
    for (const element of document.querySelectorAll("a[href], video, audio, source[src], img")) {
      const raw = element.tagName === "A" ? element.getAttribute("href") :
        element.currentSrc || element.getAttribute("src");
      const url = resolveUrl(raw);
      if (!url) continue;
      url.hash = "";
      if (links.has(url.href)) continue;
      const label = [element.textContent, element.getAttribute("alt"), element.title]
        .map((value) => value?.trim()).find(Boolean);
      links.set(url.href, {
        url: url.href, label: label?.slice(0, 200) || filename(url) || url.hostname
      });
    }
    return [...links.values()];
  }

  function videoStreams() {
    if (sniffed.some((item) => item.site === "douyin")) return sniffed;
    const items = new Map(sniffed.map((item) => [item.url, item]));
    for (const video of videos) {
      const sources = [video, ...video.querySelectorAll("source[src]")];
      for (const source of sources) {
        const url = resolveUrl(source.currentSrc || source.getAttribute("src"));
        if (!url || items.has(url.href)) continue;
        const name = filename(url) || "video";
        const mime_type = source.type || "";
        const kind = /\.m3u8$/i.test(name) || mime_type.includes("mpegurl") ? "hls" : "video";
        const ext = kind === "hls" ? "m3u8" :
          mediaFormat({filename: name, mime_type}).toLowerCase().replace(/^dash$/, "mpd");
        const title = titleHint && ext ? titleHint : "";
        const quality_label = source.currentSrc && video.videoHeight ? `${video.videoHeight}P` : "";
        items.set(url.href, {
          url: url.href, filename: title ? `${title}.${ext}` : name, display_title: title,
          mime_type, kind, ext, quality_label, referer: location.href, size: 0
        });
      }
    }
    return [...items.values()];
  }

  function activeVideoRect() {
    let best;
    let bestScore = 0;
    for (const video of videos) {
      const rect = video.getBoundingClientRect();
      const width = Math.min(rect.right, innerWidth) - Math.max(0, rect.left);
      const height = Math.min(rect.bottom, innerHeight) - Math.max(0, rect.top);
      if (width <= 0 || height <= 0 || getComputedStyle(video).visibility !== "visible") continue;
      const score = width * height + (video.paused ? 0 : innerWidth * innerHeight);
      if (score > bestScore) {
        best = rect;
        bestScore = score;
      }
    }
    return best;
  }

  function clampPosition(x, y) {
    const maxLeft = Math.max(VIEWPORT_MARGIN_PX, innerWidth - panel.offsetWidth - VIEWPORT_MARGIN_PX);
    const maxTop = Math.max(VIEWPORT_MARGIN_PX, innerHeight - panel.offsetHeight - VIEWPORT_MARGIN_PX);
    return {
      x: Math.round(Math.max(VIEWPORT_MARGIN_PX, Math.min(x, maxLeft))),
      y: Math.round(Math.max(VIEWPORT_MARGIN_PX, Math.min(y, maxTop)))
    };
  }

  function applyPosition(x, y) {
    const clamped = clampPosition(x, y);
    panel.style.left = `${clamped.x}px`;
    panel.style.top = `${clamped.y}px`;
    return clamped;
  }

  function persistCustomPosition(pos) {
    const hostKey = location.hostname || "_default";
    try {
      if (pos) sessionStorage.setItem("novaidm_floating_pos", JSON.stringify(pos));
      else sessionStorage.removeItem("novaidm_floating_pos");
    } catch {}
    if (!chrome.storage?.local) return;
    void chrome.storage.local.get({[POSITION_STORAGE_KEY]: {}}).then((stored) => {
      const map = {...(stored[POSITION_STORAGE_KEY] || {})};
      if (pos) {
        delete map[hostKey];
        map[hostKey] = pos;
        const keys = Object.keys(map);
        while (keys.length > 30) {
          delete map[keys.shift()];
        }
      } else {
        delete map[hostKey];
      }
      return chrome.storage.local.set({[POSITION_STORAGE_KEY]: map});
    }).catch(() => {});
  }

  function restoreCustomPosition() {
    try {
      const raw = sessionStorage.getItem("novaidm_floating_pos");
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Number.isFinite(parsed?.x) && Number.isFinite(parsed?.y)) {
          customPos = {x: parsed.x, y: parsed.y};
          return;
        }
      }
    } catch {}
    if (!chrome.storage?.local) return;
    const hostKey = location.hostname || "_default";
    void chrome.storage.local.get({[POSITION_STORAGE_KEY]: {}}).then((stored) => {
      if (customPos) return;
      const saved = stored[POSITION_STORAGE_KEY]?.[hostKey];
      if (Number.isFinite(saved?.x) && Number.isFinite(saved?.y)) {
        customPos = {x: saved.x, y: saved.y};
        scheduleUpdate();
      }
    }).catch(() => {});
  }

  function resetCustomPosition() {
    customPos = null;
    persistCustomPosition(null);
    scheduleUpdate();
  }

  function position() {
    if (panel.hidden) return;
    if (customPos) {
      applyPosition(customPos.x, customPos.y);
      return;
    }
    const rect = activeVideoRect();
    const right = rect ? Math.min(innerWidth - VIEWPORT_MARGIN_PX, rect.right - VIEWPORT_MARGIN_PX) : innerWidth - 16;
    const top = rect ? Math.max(VIEWPORT_MARGIN_PX, rect.top + VIEWPORT_MARGIN_PX) : 16;
    applyPosition(right - panel.offsetWidth, top);
  }

  function rowFor(item) {
    const row = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "nova-stream";
    const badges = document.createElement("span");
    badges.className = "nova-badges";
    const type = document.createElement("span");
    const format = mediaFormat(item);
    type.className = "nova-type";
    type.dataset.format = format;
    type.textContent = format || (item.kind === "audio" ? "音频" : "视频");
    badges.append(type);
    const qualityLabel = item.has_audio ? item.quality_label?.replace(/(?:^| )含音频$/, "") : item.quality_label;
    if (qualityLabel) {
      const quality = document.createElement("span");
      quality.className = "nova-type nova-quality";
      quality.textContent = qualityLabel;
      badges.append(quality);
    }
    const audioBadge = item.audio_url ? "含音频合并" : item.has_audio ? "含音频" :
      item.site === "douyin" && item.needs_mux ? "仅视频" : "";
    if (audioBadge) {
      const mux = document.createElement("span");
      mux.className = "nova-type nova-mux";
      mux.textContent = audioBadge;
      badges.append(mux);
    }
    if (item.is_active) {
      const stateTag = document.createElement("span");
      stateTag.className = "nova-type nova-active";
      stateTag.textContent = "当前播放";
      badges.append(stateTag);
    } else if (item.is_prefetched) {
      const stateTag = document.createElement("span");
      stateTag.className = "nova-type nova-prefetch";
      stateTag.textContent = "预加载";
      badges.append(stateTag);
    }
    const label = document.createElement("span");
    label.className = "nova-filename";
    const recommended = selected?.url === item.url;
    const title = item.display_title || item.filename?.replace(/\.[a-z0-9]{1,6}$/i, "") || item.url;
    const filename = (recommended && selected.filename) || item.filename;
    label.textContent = title;
    button.title = filename || item.url;
    button.classList.toggle("nova-recommended", recommended);
    const size = document.createElement("span");
    size.className = "nova-size";
    size.textContent = sizeLabel(item.size);
    button.append(label, size, badges);
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await send("SEND_DOWNLOAD", {item: {...item, filename}});
        status.textContent = "已发送至 NovaIDM";
      } catch (error) {
        status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    row.append(button);
    return row;
  }

  function renderStreams() {
    ai.disabled = aiBusy || !streams.length;
    downloadAll.disabled = batchBusy || !streams.length;
    list.replaceChildren(...streams.map(rowFor));
    if (!streams.length) {
      const hint = document.createElement("li");
      hint.className = "nova-status";
      hint.textContent = "播放视频后，检测到的媒体会显示在这里。";
      list.append(hint);
    }
  }

  function update() {
    frame = 0;
    if (!styled || !enabled || dismissed) {
      panel.hidden = true;
      return;
    }
    const next = videoStreams();
    const changed = next.length !== streams.length || next.some((item, index) =>
      item.url !== streams[index].url || item.size !== streams[index].size ||
      item.filename !== streams[index].filename || item.mime_type !== streams[index].mime_type ||
      item.format !== streams[index].format || item.ext !== streams[index].ext ||
      item.display_title !== streams[index].display_title || item.kind !== streams[index].kind ||
      item.quality_label !== streams[index].quality_label || item.audio_url !== streams[index].audio_url ||
      item.has_audio !== streams[index].has_audio || item.needs_mux !== streams[index].needs_mux ||
      item.is_active !== streams[index].is_active || item.is_prefetched !== streams[index].is_prefetched);
    streams = next;
    panel.hidden = !(videos.size || streams.length);
    toggle.textContent = streams.length ? `↓ 下载 ${streams.length}` : "↓ 下载";
    toggle.setAttribute("aria-label", `NovaIDM 下载视频 (${streams.length})`);
    if (changed && !dropdown.hidden) renderStreams();
    position();
  }

  function scheduleUpdate() {
    if (!frame) frame = requestAnimationFrame(update);
  }

  function scanVideos() {
    for (const video of videos) {
      if (video.isConnected) continue;
      resizeObserver.unobserve(video);
      videos.delete(video);
    }
    for (const video of document.querySelectorAll("video")) {
      if (videos.has(video)) continue;
      videos.add(video);
      resizeObserver.observe(video);
    }
  }

  function videoMutation(record) {
    if (record.type === "attributes") return record.target.matches("video, video source");
    return [...record.addedNodes, ...record.removedNodes].some((node) =>
      node instanceof Element && (node.matches("video, source") || node.querySelector("video")));
  }

  function setDropdown(open) {
    dropdown.hidden = !open;
    panel.classList.toggle("nova-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    if (open) renderStreams();
    scheduleUpdate();
  }

  function startDrag(event) {
    if (!event.isPrimary) return;
    if (event.pointerType === "mouse" && event.button !== 0) return;
    if (event.target instanceof Element && event.target.closest(".nova-close")) return;
    const rect = panel.getBoundingClientRect();
    dragState = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: rect.left,
      originY: rect.top,
      moved: false
    };
    window.addEventListener("pointermove", moveDrag, true);
    window.addEventListener("pointerup", endDrag, true);
    window.addEventListener("pointercancel", endDrag, true);
  }

  function moveDrag(event) {
    if (!dragState || event.pointerId !== dragState.pointerId) return;
    const dx = event.clientX - dragState.startX;
    const dy = event.clientY - dragState.startY;
    if (!dragState.moved) {
      if (Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) return;
      dragState.moved = true;
      panel.classList.add("nova-dragging");
      try {
        bar.setPointerCapture(event.pointerId);
      } catch {}
    }
    event.preventDefault();
    customPos = applyPosition(dragState.originX + dx, dragState.originY + dy);
  }

  function endDrag(event) {
    if (!dragState || event.pointerId !== dragState.pointerId) return;
    const wasMoved = dragState.moved;
    const pointerId = dragState.pointerId;
    dragState = null;
    window.removeEventListener("pointermove", moveDrag, true);
    window.removeEventListener("pointerup", endDrag, true);
    window.removeEventListener("pointercancel", endDrag, true);
    panel.classList.remove("nova-dragging");
    try {
      if (bar.hasPointerCapture?.(pointerId)) bar.releasePointerCapture(pointerId);
    } catch {}
    if (wasMoved && customPos) {
      suppressClickUntil = Date.now() + 250;
      persistCustomPosition(customPos);
    }
  }

  bar.addEventListener("pointerdown", startDrag);
  dragHandle.addEventListener("dblclick", (event) => {
    event.preventDefault();
    resetCustomPosition();
  });
  dragHandle.addEventListener("keydown", (event) => {
    const step = event.shiftKey ? 32 : 12;
    const moves = {
      ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step]
    };
    if (event.key === "Home" || event.key === "0") {
      event.preventDefault();
      resetCustomPosition();
      return;
    }
    const delta = moves[event.key];
    if (!delta) return;
    event.preventDefault();
    const rect = panel.getBoundingClientRect();
    customPos = applyPosition(rect.left + delta[0], rect.top + delta[1]);
    persistCustomPosition(customPos);
  });

  toggle.addEventListener("click", (event) => {
    if (Date.now() < suppressClickUntil) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    setDropdown(dropdown.hidden);
  });
  close.addEventListener("click", () => {
    dismissed = true;
    panel.hidden = true;
  });
  panel.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !dropdown.hidden) {
      setDropdown(false);
      toggle.focus();
    }
  });

  downloadAll.addEventListener("click", async () => {
    const items = streams.slice();
    batchBusy = true;
    downloadAll.disabled = true;
    status.textContent = "正在发送媒体…";
    try {
      await send("SEND_BATCH", {items});
      status.textContent = `已发送 ${items.length} 个媒体至 NovaIDM`;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      batchBusy = false;
      downloadAll.disabled = !streams.length;
      scheduleUpdate();
    }
  });

  ai.addEventListener("click", async () => {
    const candidates = streams.slice();
    aiBusy = true;
    ai.disabled = true;
    status.textContent = "GPT 正在分析媒体…";
    try {
      const result = await send("AI_RECOMMEND_MEDIA", {media: candidates});
      const item = candidates.find(({url}) => url === result.best_url) || candidates[result.best_index];
      if (!item) throw new Error("GPT 未返回可用的推荐");
      selected = {url: item.url, filename: result.suggested_filename};
      status.textContent = result.reason || "已高亮 GPT 推荐的媒体";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      aiBusy = false;
      renderStreams();
      scheduleUpdate();
    }
  });

  chrome.runtime.onMessage.addListener((message, _sender, respond) => {
    if (message.type === "COLLECT_PAGE_LINKS") respond(collectLinks());
    if (message.type === "MEDIA_DETECTED") {
      handleNavigation();
      if (message.pageUrl && message.pageUrl.split("#")[0] !== location.href.split("#")[0]) return;
      mediaRevision += 1;
      sniffed = message.media;
      scheduleUpdate();
    }
  });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.showFloatingBar) {
      enabled = changes.showFloatingBar.newValue ?? true;
      scheduleUpdate();
    }
  });

  restoreCustomPosition();
  document.documentElement.append(host);
  scanVideos();
  new MutationObserver((records) => {
    handleNavigation();
    if (!records.some(videoMutation)) return;
    scanVideos();
    scheduleUpdate();
  }).observe(document.documentElement, {
    childList: true, subtree: true, attributes: true, attributeFilter: ["src"]
  });
  for (const event of ["play", "pause", "loadedmetadata", "emptied"]) {
    document.addEventListener(event, scheduleUpdate, true);
  }
  window.addEventListener("scroll", scheduleUpdate, {capture: true, passive: true});
  window.addEventListener("resize", scheduleUpdate, {passive: true});
  window.navigation?.addEventListener("currententrychange", handleNavigation);
  window.addEventListener("popstate", handleNavigation);
  if (adaptedSite) {
    document.addEventListener("yt-navigate-finish", handleNavigation);
    if (!window.navigation) setInterval(handleNavigation, 750);
    requestPageMedia();
  }
  void fetch(chrome.runtime.getURL("content.css")).then(async (response) => {
    if (!response.ok) throw new Error("无法加载下载条样式");
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(await response.text());
    shadow.adoptedStyleSheets = [sheet];
    styled = true;
    scheduleUpdate();
  }).catch(() => {
    const style = document.createElement("link");
    style.rel = "stylesheet";
    style.href = chrome.runtime.getURL("content.css");
    style.addEventListener("load", () => {
      styled = true;
      scheduleUpdate();
    }, {once: true});
    shadow.append(style);
  });

  const initialRevision = mediaRevision;
  send("GET_TAB_MEDIA").then((items) => {
    if (initialRevision === mediaRevision) sniffed = items;
    scheduleUpdate();
  }).catch(() => {});
  send("GET_SETTINGS").then((settings) => {
    enabled = settings.showFloatingBar;
    scheduleUpdate();
  }).catch(() => {});
})();
