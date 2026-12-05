const byId = (id) => document.getElementById(id);
const tabs = [...document.querySelectorAll('[role="tab"]')];
const notice = byId("notice");
const recommend = byId("recommend");
const downloadMedia = byId("download-media");
const mediaList = byId("media-list");
const taskList = byId("task-list");
const linkList = byId("links");
const selectMatches = byId("select-matches");
const sendBatch = byId("send-batch");

const taskStates = {
  downloading: "下载中", running: "下载中", active: "下载中", pending: "等待中",
  queued: "排队中", paused: "已暂停", completed: "已完成", complete: "已完成",
  finished: "已完成", error: "失败", failed: "失败", canceled: "已取消",
  cancelled: "已取消", merging: "合并中", probing: "正在探测", scheduled: "已计划"
};

let tabId;
let currentPanel = "media";
let media = [];
let links = [];
let visibleLinks = [];
let recommendation;
let recommendBusy = false;
let mediaBatchBusy = false;
let batchBusy = false;
let tasksRevision = 0;
let statusRevision = 0;
const selectedLinks = new Set();
const renames = new Map();
const renaming = new Set();
const taskActions = new Set();

async function send(type, data = {}) {
  const result = await chrome.runtime.sendMessage({type, tabId, ...data});
  if (!result?.ok) throw new Error(result?.error || "无法连接 NovaIDM");
  return result.data;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(text, onClick, className) {
  const node = element("button", className, text);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function showNotice(message, error = false) {
  notice.hidden = !message;
  notice.textContent = message || "";
  notice.classList.toggle("error", error);
}

async function run(control, action) {
  control.disabled = true;
  showNotice("");
  try {
    await action();
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    control.disabled = false;
  }
}

function formatSize(size, decimals = 1) {
  if (typeof size === "string" && size.trim() && !Number.isFinite(Number(size))) return size;
  const value = Number(size);
  if (!(value > 0)) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const scale = Math.max(0, Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1));
  return `${(value / 1024 ** scale).toFixed(scale ? decimals : 0)} ${units[scale]}`;
}

function formatSpeed(speed) {
  if (typeof speed === "string" && speed.trim() && !Number.isFinite(Number(speed))) return speed;
  return `${formatSize(speed)}/s`;
}

function formatProgress(task) {
  const progress = Number.parseFloat(task.progress);
  const calculated = Number(task.total_size) > 0 ?
    Number(task.downloaded_size) / Number(task.total_size) * 100 : 0;
  return Math.max(0, Math.min(100, (Number.isFinite(progress) ? progress : calculated) || 0));
}

function mediaFormat(item) {
  const ext = (item.ext || item.filename?.match(/\.(mp4|flv|webm|mkv|mov|avi|ts|3gp|m3u8|mpd|mp3|m4a|aac|ogg|flac|wav|opus)$/i)?.[1])?.toUpperCase();
  if (item.format) return item.format;
  if (ext === "MPD" || item.mime_type?.includes("dash+xml")) return "DASH";
  return ext || (item.kind === "hls" ? "M3U8" : "");
}

function downloadButton(item, filename, text = "下载") {
  const node = button(text, () => run(node, async () => {
    await send("SEND_DOWNLOAD", {item: {...item, filename}});
    showNotice("已发送至 NovaIDM");
  }), "primary");
  return node;
}

function renderRecommendation() {
  const box = byId("recommendation");
  const item = media.find(({url}) => url === recommendation?.item.url);
  box.hidden = !item;
  box.replaceChildren();
  if (!item) return;
  const {filename, reason} = recommendation;
  const heading = element("p", "file-name", filename || item.filename || item.url);
  const detail = element("p", "", reason || "GPT 已选出推荐媒体。");
  box.append(heading, detail, downloadButton(item, filename || item.filename, "下载推荐媒体"));
}

function renderMedia() {
  recommend.disabled = recommendBusy || !media.length;
  downloadMedia.disabled = mediaBatchBusy || !media.length;
  recommend.textContent = recommendBusy ? "GPT 正在分析媒体…" : "✨ GPT 推荐最佳视频";
  if (!media.length) {
    mediaList.replaceChildren(element("li", "empty", "当前标签页暂无媒体。播放视频或音频后再查看。"));
    return;
  }

  mediaList.replaceChildren(...media.map((item) => {
    const renamed = renames.get(item.url);
    const picked = recommendation?.item.url === item.url;
    const filename = renamed?.filename || (picked && recommendation.filename) || item.filename;
    const card = element("li", picked ? "card picked" : "card");
    const header = element("div", "file-head");
    const format = mediaFormat(item);
    const badge = element("span", "file-badge", format || (item.kind === "audio" ? "音频" : "视频"));
    badge.dataset.format = format;
    const title = item.display_title || item.filename?.replace(/\.[a-z0-9]{1,6}$/i, "") || item.url;
    const name = element("span", "file-name media-title", title);
    name.title = item.filename || filename || item.url;
    const size = item.size > 0 ? formatSize(item.size, 2) : "大小未知";
    header.append(name, element("span", "meta media-size", size));
    const badges = element("div", "media-badges");
    badges.append(badge);
    const qualityLabel = item.has_audio ? item.quality_label?.replace(/(?:^| )含音频$/, "") : item.quality_label;
    if (qualityLabel) badges.append(element("span", "file-badge media-quality", qualityLabel));
    const audioBadge = item.audio_url ? "含音频合并" : item.has_audio ? "含音频" :
      item.site === "douyin" && item.needs_mux ? "仅视频" : "";
    if (audioBadge) badges.append(element("span", "file-badge media-mux", audioBadge));
    if (item.is_active) badges.append(element("span", "file-badge media-active", "当前播放"));
    else if (item.is_prefetched) badges.append(element("span", "file-badge media-prefetch", "预加载"));
    card.append(header, badges);
    if (picked) card.append(element("div", "meta", "GPT 推荐"));
    if (renamed) {
      const details = [renamed.filename, renamed.category, renamed.risk_level, renamed.risk_note, renamed.reason].filter(Boolean);
      if (details.length) card.append(element("div", "detail", details.join(" · ")));
    }

    const actions = element("div", "actions file-actions");
    const rename = button(renaming.has(item.url) ? "重命名中…" : "AI重命名", async () => {
      if (renaming.has(item.url)) return;
      renaming.add(item.url);
      showNotice("");
      renderMedia();
      try {
        const result = await send("AI_RENAME", {item: {...item, filename}});
        if (!result.filename) throw new Error("GPT 未返回文件名");
        renames.set(item.url, result);
      } catch (error) {
        showNotice(error.message, true);
      } finally {
        renaming.delete(item.url);
        renderMedia();
      }
    });
    rename.disabled = renaming.has(item.url);
    actions.append(rename, downloadButton(item, filename));
    card.append(actions);
    return card;
  }));
}

async function refreshMedia() {
  const items = Number.isInteger(tabId) ? await send("GET_TAB_MEDIA") : [];
  const changed = items.length !== media.length || items.some((item, index) =>
    item.url !== media[index].url || item.filename !== media[index].filename ||
    item.size !== media[index].size || item.mime_type !== media[index].mime_type ||
    item.kind !== media[index].kind || item.ext !== media[index].ext ||
    item.format !== media[index].format || item.display_title !== media[index].display_title ||
    item.quality_label !== media[index].quality_label || item.audio_url !== media[index].audio_url ||
    item.has_audio !== media[index].has_audio || item.needs_mux !== media[index].needs_mux ||
    item.is_active !== media[index].is_active || item.is_prefetched !== media[index].is_prefetched);
  if (changed || !mediaList.childElementCount) {
    media = items;
    renderMedia();
    renderRecommendation();
  }
}

downloadMedia.addEventListener("click", async () => {
  const items = media.slice();
  mediaBatchBusy = true;
  await run(downloadMedia, async () => {
    await send("SEND_BATCH", {items});
    showNotice(`已发送 ${items.length} 个媒体至 NovaIDM`);
  });
  mediaBatchBusy = false;
  downloadMedia.disabled = !media.length;
});

recommend.addEventListener("click", async () => {
  const candidates = media.slice();
  recommendBusy = true;
  showNotice("");
  renderMedia();
  try {
    const result = await send("AI_RECOMMEND_MEDIA", {media: candidates});
    const item = candidates.find(({url}) => url === result.best_url) || candidates[result.best_index];
    if (!item) throw new Error("GPT 未返回可用的推荐");
    recommendation = {item, filename: result.suggested_filename, reason: result.reason};
    renderRecommendation();
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    recommendBusy = false;
    renderMedia();
  }
});

function taskCard(task) {
  const card = element("li", "card");
  const progress = formatProgress(task);
  const name = task.filename || `任务 ${task.id}`;
  const filename = element("div", "file-name", name);
  const meter = element("progress");
  meter.max = 100;
  meter.value = progress;
  meter.setAttribute("aria-label", `${name} 的下载进度`);
  const status = String(task.status || "").toLowerCase();
  const size = task.total_size ? ` · ${formatSize(task.downloaded_size)} / ${formatSize(task.total_size)}` : "";
  const details = element("div", "meta",
    `${taskStates[status] || task.status || "未知"} · ${progress.toFixed(1)}% · ${formatSpeed(task.speed)}${size}`);
  card.append(filename, meter, details);

  const canPause = ["downloading", "active", "running", "pending", "queued",
    "probing", "merging", "scheduled"].includes(status);
  const canResume = ["paused", "failed", "error"].includes(status);
  if (canPause || canResume) {
    const action = canPause ? "pause" : "resume";
    const actions = element("div", "actions file-actions");
    const control = button(canPause ? "暂停" : "继续", async () => {
      taskActions.add(task.id);
      await run(control, async () => {
        await send("TASK_ACTION", {id: task.id, action});
      });
      taskActions.delete(task.id);
      await refreshTasks();
    });
    control.dataset.taskId = task.id;
    control.disabled = taskActions.has(task.id);
    actions.append(control);
    card.append(actions);
  }
  return card;
}

async function refreshTasks() {
  const revision = ++tasksRevision;
  const speed = byId("task-speed");
  try {
    const data = await send("GET_TASKS");
    if (revision !== tasksRevision) return;
    speed.hidden = false;
    speed.textContent = `总速度 ${formatSpeed(data.total_speed)}`;
    const tasks = Array.isArray(data.tasks) ? data.tasks : [];
    const focused = taskList.contains(document.activeElement) ? document.activeElement.dataset.taskId : undefined;
    taskList.replaceChildren(...(tasks.length ? tasks.map(taskCard) :
      [element("li", "empty", "暂无下载任务。")]));
    if (focused) {
      const control = [...taskList.querySelectorAll("button")].find((button) => button.dataset.taskId === focused);
      control?.focus();
    }
  } catch (error) {
    if (revision !== tasksRevision) return;
    speed.hidden = true;
    taskList.replaceChildren(element("li", "empty", error.message || "无法获取下载任务"));
  }
}

function renderStatus(status) {
  const connection = byId("connection");
  connection.textContent = status.online ? "🟢 在线" : "🔴 离线";
  connection.classList.toggle("online", Boolean(status.online));
  connection.classList.toggle("offline", !status.online);
  const model = byId("model");
  model.hidden = !status.online || !status.gpt_configured;
  model.textContent = status.gpt_model || "GPT 已配置";
  model.title = model.textContent;
}

async function refreshStatus() {
  const revision = ++statusRevision;
  let status;
  try {
    status = await send("GET_STATUS");
  } catch {
    status = {online: false};
  }
  if (revision === statusRevision) renderStatus(status);
}

function updateSelection() {
  const chosen = visibleLinks.filter((item) => selectedLinks.has(item.url)).length;
  selectMatches.disabled = !visibleLinks.length;
  selectMatches.checked = chosen > 0 && chosen === visibleLinks.length;
  selectMatches.indeterminate = chosen > 0 && chosen < visibleLinks.length;
  byId("selection-count").textContent = `已选 ${selectedLinks.size} / ${links.length}`;
  sendBatch.disabled = batchBusy || !selectedLinks.size;
}

function renderLinks() {
  const filter = byId("link-filter").value.trim().toLowerCase();
  visibleLinks = links.filter((item) => `${item.label} ${item.url}`.toLowerCase().includes(filter));
  const fragment = document.createDocumentFragment();
  for (const item of visibleLinks) {
    const row = element("label", "check-row link-item");
    const check = element("input");
    check.type = "checkbox";
    check.checked = selectedLinks.has(item.url);
    check.addEventListener("change", () => {
      if (check.checked) selectedLinks.add(item.url);
      else selectedLinks.delete(item.url);
      updateSelection();
    });
    const contents = element("span", "link-label");
    const name = element("span", "file-name", item.label);
    const url = element("span", "meta", item.url);
    contents.append(name, document.createElement("br"), url);
    row.append(check, contents);
    fragment.append(row);
  }
  if (!visibleLinks.length) fragment.append(element("div", "empty", "没有符合条件的链接。"));
  linkList.replaceChildren(fragment);
  updateSelection();
}

function showLinks(items) {
  links = items;
  selectedLinks.clear();
  byId("link-filter").value = "";
  byId("grab-results").hidden = false;
  renderLinks();
}

byId("link-filter").addEventListener("input", renderLinks);
selectMatches.addEventListener("change", () => {
  for (const item of visibleLinks) {
    if (selectMatches.checked) selectedLinks.add(item.url);
    else selectedLinks.delete(item.url);
  }
  renderLinks();
});

const grab = byId("grab");
grab.addEventListener("click", () => run(grab, async () => {
  showLinks(await send("GRAB_PAGE_LINKS"));
}));

sendBatch.addEventListener("click", async () => {
  const items = links.filter((item) => selectedLinks.has(item.url));
  batchBusy = true;
  updateSelection();
  await run(sendBatch, async () => {
    await send("SEND_BATCH", {items});
    for (const item of items) selectedLinks.delete(item.url);
    renderLinks();
    showNotice(`已发送 ${items.length} 个链接至 NovaIDM`);
  });
  batchBusy = false;
  updateSelection();
});

const downloadForm = byId("download-form");
downloadForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const input = byId("download-url");
  const value = input.value.trim();
  void run(downloadForm.querySelector('button[type="submit"]'), async () => {
    await send("SEND_DOWNLOAD", {item: {url: value}});
    if (input.value.trim() === value) input.value = "";
    showNotice("已发送至 NovaIDM");
  });
});

function applySettings(settings) {
  byId("intercept").checked = settings.interceptDownloads;
  byId("floating").checked = settings.showFloatingBar;
  byId("server-url").value = settings.serverUrl;
  byId("token").value = settings.token;
  applyRuleSettings(settings);
}

function applyRuleSettings(settings) {
  byId("min-size").value = settings.minInterceptSizeMB;
  byId("show-dialog").checked = settings.showDialog;
  byId("extensions").value = settings.interceptExtensions.join(", ");
  byId("domains").value = settings.excludedDomains.join(", ");
}

for (const [id, setting] of [["intercept", "interceptDownloads"], ["floating", "showFloatingBar"]]) {
  const input = byId(id);
  input.addEventListener("change", async () => {
    const checked = input.checked;
    await run(input, async () => {
      try {
        const settings = await send("SAVE_SETTINGS", {settings: {[setting]: checked}});
        input.checked = settings[setting];
      } catch (error) {
        input.checked = !checked;
        throw error;
      }
    });
  });
}

function bridgeDraft() {
  return {serverUrl: byId("server-url").value.trim(), token: byId("token").value.trim()};
}

const settingsForm = byId("settings-form");
const syncRules = byId("sync-rules");
const splitList = (value) => value.split(/[,，\s]+/).filter(Boolean);
settingsForm.addEventListener("submit", (event) => {
  event.preventDefault();
  void run(settingsForm.querySelector('button[type="submit"]'), async () => {
    const settings = await send("SAVE_SETTINGS", {settings: {
      ...bridgeDraft(),
      minInterceptSizeMB: byId("min-size").valueAsNumber,
      showDialog: byId("show-dialog").checked,
      interceptExtensions: splitList(byId("extensions").value),
      excludedDomains: splitList(byId("domains").value)
    }});
    applySettings(settings);
    showNotice("设置已保存");
    await refreshStatus();
  });
});

const test = byId("test");
test.addEventListener("click", () => {
  if (!byId("server-url").reportValidity()) return;
  void run(test, async () => {
    const status = await send("GET_STATUS", {force: true, draft: bridgeDraft()});
    if (!status.online) throw new Error("连接失败，请检查服务地址、Token 及 NovaIDM 运行状态。");
    showNotice(status.version ? `连接成功 · NovaIDM ${status.version}` : "连接成功");
  });
});

syncRules.addEventListener("click", () => run(syncRules, async () => {
  applyRuleSettings(await send("SYNC_DESKTOP_RULES"));
  showNotice("已同步桌面端文件类型规则");
}));

function selectPanel(id) {
  currentPanel = id;
  showNotice("");
  for (const tab of tabs) {
    const target = tab.getAttribute("aria-controls");
    const active = target === id;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    byId(target).hidden = !active;
  }
  if (id === "tasks") void refreshTasks();
  if (id === "media") void refreshMedia().catch((error) => showNotice(error.message, true));
}

for (const [index, tab] of tabs.entries()) {
  tab.addEventListener("click", () => selectPanel(tab.getAttribute("aria-controls")));
  tab.addEventListener("keydown", (event) => {
    const next = {
      ArrowLeft: tabs[(index + tabs.length - 1) % tabs.length],
      ArrowRight: tabs[(index + 1) % tabs.length],
      Home: tabs[0],
      End: tabs[tabs.length - 1]
    }[event.key];
    if (!next) return;
    event.preventDefault();
    next.click();
    next.focus();
  });
}

async function initialize() {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  tabId = tab?.id;
  const settings = await send("GET_SETTINGS");
  applySettings(settings);
  byId("intercept").disabled = false;
  byId("floating").disabled = false;
  syncRules.disabled = false;
  await Promise.all([refreshStatus(), refreshMedia()]);
  if (Number.isInteger(tabId)) {
    const pending = await send("GRAB_PAGE_LINKS", {pendingOnly: true});
    if (pending) {
      selectPanel("add");
      showLinks(pending);
    }
  }
  setInterval(() => {
    void refreshStatus();
    if (currentPanel === "media") void refreshMedia().catch(() => {});
    if (currentPanel === "tasks" && !taskActions.size) void refreshTasks();
  }, 2500);
}

void initialize().catch((error) => showNotice(error.message, true));
