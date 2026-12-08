const defaults = {
  serverUrl: "http://127.0.0.1:17890",
  token: "",
  autoWakeDesktop: true,
  interceptDownloads: true,
  minInterceptSizeMB: 1,
  showFloatingBar: true,
  showDialog: true,
  interceptExtensions: [
    "zip", "rar", "7z", "tar", "gz", "exe", "msi", "dmg", "iso", "apk", "mp4", "mkv", "avi",
    "mov", "flv", "webm", "mp3", "flac", "wav", "pdf", "doc", "docx", "ppt", "pptx", "xls",
    "xlsx", "epub", "bin"
  ],
  excludedDomains: ["localhost", "127.0.0.1"]
};

const mediaTypes = {
  mp4: ["video/mp4"],
  flv: ["video/x-flv", "video/flv"],
  webm: ["video/webm", "audio/webm"],
  mkv: ["video/x-matroska"],
  mov: ["video/quicktime"],
  avi: ["video/x-msvideo"],
  ts: ["video/mp2t"],
  "3gp": ["video/3gpp"],
  m3u8: ["application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/mpegurl", "audio/x-mpegurl"],
  mpd: ["application/dash+xml"],
  mp3: ["audio/mpeg"],
  m4a: ["audio/mp4", "audio/x-m4a"],
  aac: ["audio/aac"],
  ogg: ["audio/ogg"],
  flac: ["audio/flac"],
  wav: ["audio/wav", "audio/x-wav"],
  opus: ["audio/opus"]
};
const extensionsByMime = new Map(Object.entries(mediaTypes)
  .flatMap(([ext, types]) => types.map((mime) => [mime, ext])));
const mediaQueryKeys = new Set(["mime_type", "mime", "content_type", "content-type",
  "format", "ext", "type", "vformat", "aformat"]);
const genericMediaNames = /^(?:media|video|audio|stream|playback|index|playlist|get|download)$/i;
const maxMedia = 50;
const mediaStateByTab = new Map();
const batchesByTab = new Map();
const mediaTabs = new Map();
const mediaReady = chrome.storage.session.get(null).then((entries) => {
  for (const [key, value] of Object.entries(entries)) {
    if (!key.startsWith("media:")) continue;
    const state = Array.isArray(value) ? {...newMediaState(), networkMedia: value} : value;
    mediaStateByTab.set(Number(key.slice(6)), state);
  }
}).catch(() => {});

let pingCache;

function httpUrl(value) {
  try {
    const url = new URL(value);
    if (["http:", "https:"].includes(url.protocol)) return url;
  } catch {}
  return null;
}

function mediaUrl(value) {
  const url = typeof value === "string" && value.length <= 16384 ? httpUrl(value) : null;
  return url && !url.username && !url.password ? url : null;
}

function filenameFromUrl(url) {
  const name = url.pathname.split("/").pop();
  try {
    return decodeURIComponent(name);
  } catch {
    return name;
  }
}

function suffix(filename) {
  return filename.match(/\.([\w]+)$/)?.[1].toLowerCase() || "";
}

function mediaBasename(url) {
  return filenameFromUrl({pathname: url.pathname.replace(/\/+$/, "")});
}

function mediaExtension(value) {
  return Object.hasOwn(mediaTypes, value) ? value : "";
}

function normalizeMime(value) {
  return value?.split(";")[0].trim().toLowerCase() || "";
}

function mediaQueryValues(url) {
  return [...url.searchParams].filter(([key]) => mediaQueryKeys.has(key.toLowerCase()))
    .map(([, value]) => normalizeMime(value).replace(/^(video|audio|application)_/, "$1/"));
}

function inferExtensionFromUrl(url) {
  const parsed = httpUrl(url);
  if (!parsed) return "";
  const fromPath = mediaExtension(suffix(mediaBasename(parsed)));
  if (fromPath) return fromPath;
  for (const value of mediaQueryValues(parsed)) {
    const ext = extensionsByMime.get(value) || mediaExtension(value.replace(/^(?:video\/|audio\/|\.)/, ""));
    if (ext) return ext;
  }
  return "";
}

function responseHeader(headers, name) {
  return headers?.find((entry) => entry.name.toLowerCase() === name)?.value;
}

function inferExtensionFromHeaders(headers) {
  const disposition = responseHeader(headers, "content-disposition") || "";
  const encoded = disposition.match(/(?:^|;)\s*filename\*\s*=\s*([^;]+)/i)?.[1];
  if (encoded) {
    try {
      const value = encoded.trim().replace(/^"|"$/g, "").replace(/^[^']*'[^']*'/, "");
      const ext = mediaExtension(suffix(decodeURIComponent(value)));
      if (ext) return ext;
    } catch {}
  }
  const filename = disposition.match(/(?:^|;)\s*filename\s*=\s*(?:"([^"]*)"|([^;]+))/i);
  return mediaExtension(suffix((filename?.[1] ?? filename?.[2] ?? "").trim())) ||
    extensionsByMime.get(normalizeMime(responseHeader(headers, "content-type"))) || "";
}

function sanitizeFilename(name, maxLength = 120) {
  const clean = name.replace(/[<>:"/\\|?*\x00-\x1f]/g, "").replace(/\s+/g, " ").trim()
    .slice(0, maxLength).replace(/[\uD800-\uDBFF]$/, "").replace(/[. ]+$/, "");
  return /^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)/i.test(clean) ?
    `_${clean.slice(0, maxLength - 1)}` : clean;
}

function mediaStem(name) {
  const ext = mediaExtension(suffix(name));
  return ext ? name.slice(0, -ext.length - 1) : name;
}

function mediaName(url, ext, title) {
  const basename = mediaBasename(url);
  const stem = mediaStem(basename);
  const generic = !basename || genericMediaNames.test(basename.replace(/\.[\w]+$/, "")) ||
    /^\d+$/.test(stem) ||
    (!suffix(basename) && /^[a-z0-9_-]{16,}$/i.test(basename));
  const name = (generic && title ? mediaStem(title.trim()) : stem) || stem;
  const display_title = sanitizeFilename(name, ext ? 119 - ext.length : 120) || "media";
  return {display_title, filename: ext ? `${display_title}.${ext}` : display_title};
}

function formatLabel(ext) {
  return ext === "mpd" ? "DASH" : ext.toUpperCase();
}

function getSettings() {
  return chrome.storage.local.get(defaults);
}

function bridgeAddress(value) {
  const url = httpUrl(value);
  if (!url || url.username || url.password || url.search || url.hash) {
    throw new Error("请输入有效的 HTTP 或 HTTPS 服务地址");
  }
  return url.href.replace(/\/+$/, "");
}

async function saveSettings(changes) {
  const clean = {};
  for (const key of ["interceptDownloads", "showFloatingBar", "showDialog", "autoWakeDesktop"]) {
    if (typeof changes[key] === "boolean") clean[key] = changes[key];
  }
  for (const key of ["interceptExtensions", "excludedDomains"]) {
    if (!Array.isArray(changes[key])) continue;
    clean[key] = [...new Set(changes[key].filter((value) => typeof value === "string")
      .map((value) => value.trim().toLowerCase().replace(/^\./, "")).filter(Boolean))];
  }
  if (typeof changes.token === "string") clean.token = changes.token.trim();
  if ("serverUrl" in changes) clean.serverUrl = bridgeAddress(changes.serverUrl);
  if ("minInterceptSizeMB" in changes) {
    const size = Number(changes.minInterceptSizeMB);
    if (!Number.isFinite(size) || size < 0) throw new Error("接管大小必须为非负数");
    clean.minInterceptSizeMB = size;
  }
  await chrome.storage.local.set(clean);
  pingCache = undefined;
  return getSettings();
}

async function request(settings, path, {method = "GET", body, timeout = 5000} = {}) {
  const headers = {"Content-Type": "application/json"};
  if (settings.token) headers["X-NovaIDM-Token"] = settings.token;
  const response = await fetch(settings.serverUrl.replace(/\/+$/, "") + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(timeout), cache: "no-store", redirect: "error", credentials: "omit"
  }).catch((error) => {
    throw new Error(error.name === "TimeoutError" ? "NovaIDM 请求超时" : "无法连接 NovaIDM");
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || data?.status === "error" || data?.success === false || data?.ok === false) {
    const message = data?.error || data?.message || data?.detail;
    const error = new Error(typeof message === "string" ? message : `NovaIDM 请求失败 (HTTP ${response.status})`);
    error.status = response.status;
    throw error;
  }
  return data ?? {};
}

async function syncDesktopRules(settings) {
  const rules = await request(settings, "/api/config/extension");
  const interceptExtensions = rules.interceptExtensions ?? rules.intercept_extensions;
  const excludedDomains = rules.excludedDomains ?? rules.excluded_domains;
  const minInterceptSizeMB = rules.minInterceptSizeMB ?? rules.min_intercept_size_mb;
  const showDialog = rules.showDialog ?? rules.show_dialog ?? rules.show_dialog_on_browser_capture;
  if (![interceptExtensions, excludedDomains].every((list) =>
    Array.isArray(list) && list.every((value) => typeof value === "string")) ||
    !Number.isFinite(minInterceptSizeMB) || minInterceptSizeMB < 0 || typeof showDialog !== "boolean") {
    throw new Error("NovaIDM 返回了无效的文件类型规则");
  }
  return saveSettings({interceptExtensions, excludedDomains, minInterceptSizeMB, showDialog});
}

function ping(settings, force = false) {
  const now = Date.now();
  if (!force && pingCache?.url === settings.serverUrl && pingCache.token === settings.token &&
      now < pingCache.expires) {
    return pingCache.promise;
  }
  const entry = {url: settings.serverUrl, token: settings.token, expires: now + 800};
  entry.promise = request(settings, "/api/ping", {timeout: 800}).then((data) => {
    if (data.status !== "ok" || data.app !== "NovaIDM") throw new Error("未收到 NovaIDM 响应");
    entry.expires = Date.now() + 800;
    return {...data, online: true};
  }).catch(() => ({online: false}));
  pingCache = entry;
  return entry.promise;
}

let wakeInFlight;

async function syncNativeConfig(settings, action) {
  const reply = await chrome.runtime.sendNativeMessage("com.novaidm.host", {action});
  if (!reply?.ok || !reply.serverUrl || !reply.token) {
    throw new Error(reply?.error || "桌面端自动唤醒不可用，请在 NovaIDM 中注册浏览器集成。");
  }
  const saved = await saveSettings({serverUrl: reply.serverUrl, token: reply.token});
  return {...settings, serverUrl: saved.serverUrl, token: saved.token};
}

function wakeDesktopApp(settings) {
  if (!wakeInFlight) {
    wakeInFlight = syncNativeConfig(settings, "ensure_running")
      .then(({serverUrl, token}) => ({serverUrl, token}))
      .finally(() => { wakeInFlight = undefined; });
  }
  return wakeInFlight.then((connection) => ({...settings, ...connection}));
}

async function postDownload(settings, path, body, timeout) {
  let connection = settings;
  let woke = false;
  if (settings.autoWakeDesktop && !(await ping(settings, true)).online) {
    connection = await wakeDesktopApp(settings);
    woke = true;
  }
  const options = {method: "POST", body, timeout};
  try {
    return await request(connection, path, options);
  } catch (error) {
    // An explicit authentication rejection guarantees the POST did not create a task.
    if (!settings.autoWakeDesktop || woke || error.status !== 401) throw error;
    return request(await wakeDesktopApp(settings), path, options);
  }
}

async function cookieHeader(url, storeId) {
  const cookies = await chrome.cookies.getAll({url, ...(storeId && {storeId})}).catch(() => []);
  return cookies.map(({name, value}) => `${name}=${value}`).join("; ");
}

async function cookieStoreFor(tab, incognito = false) {
  if (!tab?.incognito && !incognito) return undefined;
  const stores = await chrome.cookies.getAllCookieStores().catch(() => []);
  return stores.find((store) => store.tabIds.includes(tab?.id))?.id;
}

async function downloadPayload(item, tab, storeId, allowCookies = true) {
  const url = httpUrl(item.url);
  if (!url) throw new Error("仅支持 HTTP 或 HTTPS 下载链接");
  const referer = httpUrl(item.referer || tab?.url)?.href;
  const ext = mediaExtension(item.ext?.toLowerCase()) || (item.kind &&
    (extensionsByMime.get(normalizeMime(item.mime_type)) || inferExtensionFromUrl(url)));
  let filename = item.filename || filenameFromUrl(url) || undefined;
  if (ext) {
    const stem = sanitizeFilename(mediaStem(filename || ""), 119 - ext.length);
    filename = stem && (item.display_title || filename !== mediaBasename(url)) ?
      `${stem}.${ext}` : mediaName(url, ext, tab?.title).filename;
  }
  return {
    url: url.href,
    audio_url: mediaUrl(item.audio_url)?.href,
    quality_label: typeof item.quality_label === "string" ? item.quality_label.trim().slice(0, 80) || undefined : undefined,
    filename,
    mime_type: item.mime_type || undefined,
    ext: ext || undefined,
    referer,
    cookies: allowCookies ? await cookieHeader(url.href, storeId) : "",
    user_agent: navigator.userAgent,
    page_title: tab?.title || undefined
  };
}

async function sendDownload(settings, item, tab, storeId, allowCookies) {
  const body = await downloadPayload(item, tab, storeId, allowCookies);
  return postDownload(settings, "/api/downloads", {...body, show_dialog: settings.showDialog});
}

async function intercept(download) {
  const settings = await getSettings();
  const original = httpUrl(download.url);
  const url = httpUrl(download.finalUrl || download.url);
  if (!settings.interceptDownloads || !original || !url || download.state === "complete") return;
  if ([url, original].some(({hostname}) => settings.excludedDomains.some((domain) =>
    hostname === domain || hostname.endsWith("." + domain)))) return;

  const filename = download.filename?.split(/[\\/]/).pop() || filenameFromUrl(url);
  const size = download.fileSize >= 0 ? download.fileSize : download.totalBytes;
  const meetsSize = settings.minInterceptSizeMB > 0 && size >= settings.minInterceptSizeMB * 1024 ** 2;
  if (!meetsSize && ![filename, filenameFromUrl(url), filenameFromUrl(original)]
      .some((name) => settings.interceptExtensions.includes(suffix(name)))) return;
  if (!settings.autoWakeDesktop && !(await ping(settings)).online) return;
  const [current] = await chrome.downloads.search({id: download.id});
  if (current?.state !== "in_progress" || current.paused) return;

  await chrome.downloads.pause(download.id);
  try {
    const online = (await ping(settings)).online;
    if (!online && !settings.autoWakeDesktop) throw new Error("NovaIDM 离线");
    const connection = online ? settings : await wakeDesktopApp(settings);
    const referer = httpUrl(download.referrer)?.href;
    const tabs = referer ? await chrome.tabs.query({}).catch(() => []) : [];
    const tab = tabs.find((candidate) => candidate.url === referer &&
      Boolean(candidate.incognito) === Boolean(download.incognito));
    const storeId = await cookieStoreFor(tab, download.incognito);
    const body = await downloadPayload({url: url.href, filename, referer}, tab, storeId,
      !download.incognito || Boolean(storeId));
    await request(connection, "/api/downloads", {
      method: "POST", body: {...body, show_dialog: settings.showDialog},
    });
    await chrome.downloads.cancel(download.id);
  } catch (error) {
    await chrome.downloads.resume(download.id).catch(() => {});
    throw error;
  }
  await chrome.downloads.erase({id: download.id});
}

chrome.downloads.onCreated.addListener((download) => {
  void intercept(download).catch(() => {});
});

const youtubeItags = new Map();
for (const [encoder, ext, muxed, formats] of [
  ["AVC", "mp4", true, {18: [360], 22: [720], 37: [1080], 38: [3072], 59: [480], 78: [480]}],
  ["AVC", "mp4", false, {
    160: [144], 133: [240], 134: [360], 135: [480], 136: [720], 137: [1080],
    138: [2160], 264: [1440], 266: [2160], 298: [720, 60], 299: [1080, 60]
  }],
  ["VP8", "webm", true, {43: [360], 44: [480], 45: [720], 46: [1080]}],
  ["VP9", "webm", false, {
    278: [144], 242: [240], 243: [360], 244: [480], 245: [480], 246: [480],
    247: [720], 248: [1080], 271: [1440], 272: [2160], 302: [720, 60],
    303: [1080, 60], 308: [1440, 60], 313: [2160], 315: [2160, 60]
  }],
  ["VP9 HDR", "webm", false, {
    330: [144, 60], 331: [240, 60], 332: [360, 60], 333: [480, 60], 334: [720, 60],
    335: [1080, 60], 336: [1440, 60], 337: [2160, 60]
  }],
  ["AV1", "mp4", false, {
    394: [144], 395: [240], 396: [360], 397: [480], 398: [720], 399: [1080],
    400: [1440], 401: [2160], 402: [4320], 694: [144, 60], 695: [240, 60],
    696: [360, 60], 697: [480, 60], 698: [720, 60], 699: [1080, 60],
    700: [1440, 60], 701: [2160, 60], 702: [4320, 60]
  }]
]) {
  for (const [itag, [height, fps]] of Object.entries(formats)) {
    youtubeItags.set(itag, {encoder, ext, needs_mux: !muxed, height, fps, mime: "video/" + ext});
  }
}
for (const [itag, ext, bitrate] of [
  ["139", "m4a", 48000], ["140", "m4a", 128000], ["141", "m4a", 256000],
  ["171", "webm", 128000], ["172", "webm", 256000],
  ["249", "webm", 50000], ["250", "webm", 70000], ["251", "webm", 160000]
]) {
  youtubeItags.set(itag, {ext, mime: ext === "m4a" ? "audio/mp4" : "audio/webm", bitrate});
}

const biliQualities = new Map([
  [127, ["8K", 4320]], [126, ["杜比视界", 2160]], [125, ["HDR", 2160]], [120, ["4K", 2160]],
  [116, ["1080P60", 1080]], [112, ["1080P+", 1080]], [80, ["1080P", 1080]],
  [64, ["720P", 720]], [32, ["480P", 480]], [16, ["360P", 360]]
]);
const biliAudioRanks = ["30216", "30232", "30280", "30250", "30251"];
const youtubeChunks = /^(?:range|rn|rbuf|ump|srfvp)(?:=|$)/;
const biliChunks = /^range(?:=|$)/;
const douyinChunks = /^(?:range|rn|rbuf|start|end)(?:=|$)/i;

function domainIs(host, domain) {
  return host === domain || host.endsWith("." + domain);
}

function mediaSite(url) {
  if (!url) return undefined;
  const domains = [
    ["youtube", "youtube.com"], ["bilibili", "bilibili.com"],
    ["douyin", "douyin.com"], ["tiktok", "tiktok.com"], ["xiaohongshu", "xiaohongshu.com"],
    ["weibo", "weibo.com"], ["weibo", "weibo.cn"], ["x", "x.com"], ["x", "twitter.com"]
  ];
  return domains.find(([, domain]) => domainIs(url.hostname, domain))?.[0];
}

function youtubeVideoId(url) {
  return url?.searchParams.get("v") || url?.pathname.match(/^\/(?:shorts|embed|live)\/([^/]+)/)?.[1];
}

function douyinAwemeId(value) {
  return /^\d+$/.test(String(value)) ? String(value) : "";
}

function douyinPageId(url) {
  return douyinAwemeId(url?.searchParams.get("modal_id")) ||
    url?.pathname.match(/^\/video\/(\d+)(?:\/|$)/)?.[1] || "";
}

function pageKey(value) {
  const url = httpUrl(value);
  if (!url) return "";
  const site = mediaSite(url);
  if (site === "youtube") {
    const id = youtubeVideoId(url);
    if (id) return "youtube:" + id;
  }
  if (site === "bilibili") {
    return "bilibili:" + url.pathname.replace(/\/$/, "") + ":" + (url.searchParams.get("p") || "1");
  }
  url.hash = "";
  return url.href;
}

function newMediaState(key = "", startedAt = 0) {
  return {key, startedAt, networkMedia: [], pageMedia: [], youtubeMeta: null, douyinMeta: null, titleHint: ""};
}

function cleanText(value, length = 300) {
  return typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, length) : "";
}

function positiveNumber(value) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : 0;
}

function namedStream(title, ext, quality) {
  const label = quality ? " [" + sanitizeFilename(quality, 60) + "]" : "";
  const display_title = cleanText(title) || "media";
  const stem = sanitizeFilename(display_title, 119 - ext.length - label.length) || "media";
  return {display_title, filename: stem + label + "." + ext};
}

function douyinTitle(...titles) {
  return titles.map((title) => cleanText(title)).find((title) => title && !/^\d+$/.test(title)) || "抖音视频";
}

function withoutChunks(url, chunks) {
  // Keep untouched signed query fields byte-for-byte, including their original encoding.
  const parts = url.search.slice(1).split("&");
  const kept = parts.filter((part) => !chunks.test(part));
  return kept.length === parts.length ? url.href :
    url.origin + url.pathname + (kept.length ? "?" + kept.join("&") : "") + url.hash;
}

function isYouTubePlayback(url) {
  return domainIs(url.hostname, "googlevideo.com") && url.pathname === "/videoplayback";
}

function isBilibiliTrack(url, site) {
  return /\.m4s$/i.test(url.pathname) && (
    domainIs(url.hostname, "bilivideo.com") || domainIs(url.hostname, "bilivideo.cn") ||
    (domainIs(url.hostname, "akamaized.net") && (site === "bilibili" || /\/upgcxcode\//i.test(url.pathname)))
  );
}

function isDouyinCdn(url) {
  return ["douyinvod.com", "zjcdn.com", "bytegoofy.com", "ibytedtos.com", "snssdk.com", "douyin.com"]
    .some((domain) => domainIs(url.hostname, domain));
}

function douyinMediaHint(url, kind) {
  const prefix = new RegExp(`^${kind}(?:[/_]|$)`, "i");
  return ["mime_type", "media_type", "file_type", "type"].some((key) =>
    prefix.test(url.searchParams.get(key) || ""));
}

function douyinTrackUrl(url) {
  return domainIs(url.hostname, "douyinvod.com") ? withoutChunks(url, douyinChunks) : url.href;
}

function douyinUnsignedWebid(url) {
  return url.searchParams.get("tk") === "webid" && !url.searchParams.get("webid");
}

function douyinAssetKeys(url) {
  const keys = [];
  const tosMatch = url.pathname.match(/\/tos-[^/]+\/([^/]+)(?:\/|$)/i) ||
    url.pathname.match(/\/([^/]+)\/media-(?:video|audio)/i);
  if (tosMatch?.[1] && tosMatch[1].length >= 12) keys.push("tos:" + tosMatch[1]);
  const sig = url.searchParams.get("signature");
  if (sig && sig.length >= 12) keys.push("sig:" + sig);
  return keys;
}

function douyinWebidGroup(url) {
  const webid = url.searchParams.get("webid");
  if (webid) {
    const tail = webid.split("-").pop();
    return "webid:" + (tail && tail.length >= 16 ? tail : webid);
  }
  const btag = url.searchParams.get("btag");
  const expire = url.searchParams.get("expire");
  if (btag && expire) return "be:" + btag + ":" + expire;
  return "";
}

function douyinPathCodec(url) {
  const match = url.pathname.match(/\/media-video-([a-z0-9]+)/i)?.[1]?.toLowerCase();
  if (!match) return "";
  if (/hvc1|hev1|hevc|265/.test(match)) return "HEVC";
  if (/av01|av1/.test(match)) return "AV1";
  if (/avc1|264/.test(match)) return "AVC";
  return "";
}

function douyinLookupMeta(meta, assetKeys) {
  const byAsset = meta?.byAsset;
  if (!byAsset || !Array.isArray(assetKeys)) return null;
  for (const key of assetKeys) {
    if (byAsset[key]) return byAsset[key];
  }
  return null;
}

function douyinStream(url, mime, ext, isAudio, pageUrl, title, size, activeId, timeStamp) {
  const params = url.searchParams;
  const queryMimes = mediaQueryValues(url);
  const pathIsAudio = /\/media-audio(?:[-/]|$)|\/audio\//i.test(url.pathname);
  const pathIsVideo = /\/media-video(?:[-/]|$)/i.test(url.pathname);
  const finalAudio = pathIsAudio || (isAudio && !pathIsVideo);
  const audioMime = mime.startsWith("audio/") ? mime : queryMimes
    .find((value) => value.startsWith("audio/") && extensionsByMime.has(value));
  const audioFromExt = mediaTypes[inferExtensionFromUrl(url)]?.find((value) => value.startsWith("audio/"));
  const audioType = audioMime || audioFromExt || "audio/mp4";
  const extension = finalAudio ? extensionsByMime.get(audioType) || "m4a" : ext || "mp4";
  const mime_type = finalAudio ? audioType : mime && mime !== "application/octet-stream" ? mime : mediaTypes[extension][0];
  const kind = finalAudio ? "audio" : extension === "m3u8" ? "hls" : "video";
  const needs_mux = kind === "video" && extension === "mp4" &&
    (pathIsVideo || /(?:\/dash\/|\.m4s$)/i.test(url.pathname));
  const videoHint = douyinMediaHint(url, "video");
  const dash_candidate = kind === "video" && extension === "mp4" && (needs_mux || /\/media(?:\/|$)/i.test(url.pathname) ||
    queryMimes.includes("video/mp4") || (videoHint && ["br", "bt", "media_type"].some((key) => params.has(key))));
  const video_id = params.get("video_id") || params.get("vid") || params.get("v0") || "";
  const webidGroup = douyinWebidGroup(url);
  const codec = douyinPathCodec(url);
  const quality_label = finalAudio ? "纯音频" : codec;
  return {
    url: douyinTrackUrl(url), ...namedStream(douyinTitle(title), extension, quality_label),
    site: "douyin", ext: extension, format: formatLabel(extension), mime_type, kind, quality_label,
    size, needs_mux, dash_candidate, aweme_id: douyinAwemeId(params.get("aweme_id")) || douyinPageId(httpUrl(pageUrl)),
    stream_group: webidGroup || params.get("stream_group") || video_id,
    webid_group: webidGroup,
    asset_keys: douyinAssetKeys(url),
    captured_title: douyinTitle(title),
    video_id,
    active_aweme_id: activeId, observed_at: timeStamp, bitrate: positiveNumber(params.get("br") || params.get("bt")),
    referer: pageUrl
  };
}

function biliTrackInfo(url) {
  const filename = mediaBasename(url);
  const representation = filename.match(/(?:^|[-_])(30\d{3})(?=[._-]|$)/)?.[1];
  const group = filename.match(/^(\d+)[-_]/)?.[1] || url.pathname.match(/\/upgcxcode\/\d+\/\d+\/(\d+)\//)?.[1];
  return {representation, group};
}

function youtubeStream(url, mime, meta, pageUrl, title) {
  const itag = url.searchParams.get("itag");
  if (!/^\d+$/.test(itag || "")) return null;
  const known = youtubeItags.get(itag);
  const exact = meta?.tracks?.[itag];
  const mime_type = normalizeMime(exact?.mimeType) || normalizeMime(url.searchParams.get("mime")) ||
    known?.mime || mime;
  const kind = mime_type.startsWith("audio/") ? "audio" : "video";
  const ext = extensionsByMime.get(mime_type) || known?.ext || "mp4";
  const height = exact?.height || known?.height || 0;
  const fps = exact?.fps || known?.fps || 0;
  const resolution = {2160: "4K", 4320: "8K"}[height] || (height ? height + "P" : "");
  const quality_label = exact?.qualityLabel || (kind === "audio" ? "纯音频" :
    [fps >= 50 && resolution ? resolution + fps : resolution, known?.encoder].filter(Boolean).join(" "));
  const page = httpUrl(pageUrl);
  const video_id = meta?.videoId || (mediaSite(page) === "youtube" && youtubeVideoId(page)) || undefined;
  const playback_id = url.searchParams.get("id") || url.searchParams.get("ei");
  return {
    url: withoutChunks(url, youtubeChunks),
    ...namedStream(meta?.title || title?.replace(/\s+-\s+YouTube\s*$/i, "") || "YouTube", ext, quality_label),
    site: "youtube", itag, video_id, playback_id, ext, mime_type, quality_label, kind, height, fps,
    format: formatLabel(ext), bitrate: exact?.bitrate || known?.bitrate || 0,
    size: exact?.contentLength || positiveNumber(url.searchParams.get("clen")),
    needs_mux: kind === "video" && (exact?.needsMux ?? known?.needs_mux ?? !exact?.isAudio),
    referer: pageUrl
  };
}

function biliStream(url, mime, pageUrl, title, size) {
  const {representation, group} = biliTrackInfo(url);
  const audioRank = biliAudioRanks.indexOf(representation) + 1;
  const isAudio = mime.startsWith("audio/") || audioRank > 0;
  const ext = isAudio ? "m4a" : "mp4";
  const [quality, height] = biliQualities.get(Number(representation) % 1000) || [""];
  const quality_label = isAudio ? "纯音频" : quality;
  return {
    url: withoutChunks(url, biliChunks),
    ...namedStream(title?.replace(/_哔哩哔哩_bilibili\s*$/i, "") || "Bilibili", ext, quality_label),
    site: "bilibili", track_id: representation, stream_group: group, audio_rank: audioRank,
    ext, format: formatLabel(ext), mime_type: isAudio ? "audio/mp4" : "video/mp4",
    kind: isAudio ? "audio" : "video", quality_label, height, needs_mux: !isAudio, size, referer: pageUrl
  };
}

function mediaKey(item) {
  const url = httpUrl(item.url);
  if (item.site === "youtube" && item.itag && url) {
    return "yt:" + (item.video_id || item.playback_id || url.hostname) + ":" + item.itag;
  }
  if (item.site === "bilibili" && url && isBilibiliTrack(url, item.site)) {
    const info = biliTrackInfo(url);
    return info.group && info.representation ? "bili:" + info.group + ":" + info.representation :
      withoutChunks(url, biliChunks);
  }
  if (item.site === "douyin" && url) return douyinTrackUrl(url);
  return item.url;
}

function pairTracks(items) {
  const audio = items.filter((item) => item.kind === "audio");
  return items.map((item) => {
    if (item.site === "douyin") {
      if (item.kind !== "video" || item.ext !== "mp4" || item.has_audio || item.audio_url) return item;
      const sameWebid = (track) => Boolean(item.webid_group && item.webid_group === track.webid_group);
      const sameGroup = (track) => Boolean(
        sameWebid(track) ||
        (item.stream_group && item.stream_group === track.stream_group) ||
        (item.video_id && item.video_id === track.video_id)
      );
      const sameAweme = (track) => Boolean(item.aweme_id && item.aweme_id === track.aweme_id);
      const compatible = audio.filter((track) => {
        if (track.site !== "douyin") return false;
        // Strict group match prevents cross-pairing a prefetched next video with the active video's audio!
        if (item.webid_group && track.webid_group && !sameWebid(track)) return false;
        if (item.aweme_id && track.aweme_id && !sameAweme(track)) return false;
        if (sameWebid(track) || sameAweme(track) || sameGroup(track)) {
          return item.needs_mux || item.dash_candidate || sameWebid(track) || sameGroup(track);
        }
        return false;
      });
      compatible.sort((a, b) => Number(sameWebid(b)) - Number(sameWebid(a)) ||
        Number(sameAweme(b)) - Number(sameAweme(a)) ||
        Number(sameGroup(b)) - Number(sameGroup(a)) ||
        (b.bitrate || 0) - (a.bitrate || 0) || (b.size || 0) - (a.size || 0));
      const best = compatible[0];
      return best ? {...item, needs_mux: true, audio_url: best.url} : item;
    }
    if (!item.needs_mux || !item.site) return item;
    const compatible = audio.filter((track) => {
      if (track.site !== item.site) return false;
      if (item.site === "youtube") {
        if (item.video_id || track.video_id) return item.video_id === track.video_id;
        return item.playback_id && item.playback_id === track.playback_id;
      }
      return !item.stream_group || !track.stream_group || item.stream_group === track.stream_group;
    });
    const rank = (track) => item.site === "youtube" ?
      item.ext === "webm" ? ({"251": 2, "140": 1}[track.itag] || 0) : Number(track.itag === "140") :
      track.audio_rank || 0;
    const samePlayback = (track) => Number(Boolean(item.playback_id && track.playback_id === item.playback_id));
    compatible.sort((a, b) => samePlayback(b) - samePlayback(a) || rank(b) - rank(a) ||
      (b.bitrate || 0) - (a.bitrate || 0));
    const best = compatible[0]?.url;
    const audio_url = item.site === "bilibili" ? item.audio_url || best : best || item.audio_url;
    return audio_url ? {...item, audio_url} : item;
  });
}

function combinedMedia(state, pageUrl, tabTitle) {
  const combined = new Map();
  for (const raw of state.networkMedia) {
    const url = httpUrl(raw.url);
    if (!url) continue;
    let item = raw;
    if (isYouTubePlayback(url) && raw.site === "youtube") {
      item = youtubeStream(url, raw.mime_type, state.youtubeMeta, pageUrl, tabTitle) || raw;
    } else if (raw.site === "douyin" && raw.ext) {
      const activeId = state.douyinAwemeId || state.douyinMeta?.activeAwemeId || "";
      const meta = douyinLookupMeta(state.douyinMeta, raw.asset_keys || douyinAssetKeys(url));
      const awemeId = meta?.awemeId || raw.aweme_id || "";
      const isActive = Boolean(activeId && awemeId && awemeId === activeId);
      const isPrefetched = Boolean(activeId && awemeId && awemeId !== activeId);
      const resolvedQuality = raw.kind === "audio" ? "纯音频" : (meta?.qualityLabel || raw.quality_label);
      const resolvedTitle = meta?.title ||
        (isActive ? douyinTitle(state.titleHint, raw.captured_title, tabTitle) :
          douyinTitle(raw.captured_title, raw.display_title, state.titleHint, tabTitle));
      item = {
        ...raw,
        ...namedStream(resolvedTitle, raw.ext, resolvedQuality),
        aweme_id: awemeId,
        height: meta?.height || raw.height || 0,
        quality_label: resolvedQuality,
        has_audio: Boolean(meta?.isMuxed && !raw.needs_mux && raw.kind === "video"),
        is_active: isActive,
        is_prefetched: isPrefetched
      };
    } else if (state.titleHint && raw.ext && raw.site === "bilibili" && mediaSite(httpUrl(pageUrl)) === "bilibili") {
      item = {...raw, ...namedStream(state.titleHint, raw.ext, raw.quality_label)};
    } else if (raw.ext && (raw.title_hint || state.titleHint && raw.site && raw.site !== "youtube" && raw.site !== "bilibili")) {
      item = {...raw, ...namedStream(raw.title_hint || state.titleHint, raw.ext, raw.quality_label)};
    } else if (!raw.display_title) {
      const ext = raw.ext || extensionsByMime.get(normalizeMime(raw.mime_type)) || inferExtensionFromUrl(url);
      item = {...raw, ...mediaName(url, ext, tabTitle), ext, format: formatLabel(ext)};
    }
    combined.set(mediaKey(item), item);
  }
  const douyinPageRank = new Map();
  for (const pageItem of state.pageMedia) {
    const key = mediaKey(pageItem);
    const sniffed = combined.get(key);
    combined.set(key, {...sniffed, ...pageItem, size: pageItem.size || sniffed?.size || 0});
    if (pageItem.site === "douyin") {
      douyinPageRank.set(pageItem.url, pageItem.has_audio ? 2 : Number(Boolean(pageItem.audio_url)));
    }
  }
  const unique = [...new Map([...combined.values()].map((item) => [item.url, item])).values()];
  return pairTracks(unique).sort((a, b) =>
    Number(a.kind === "audio") - Number(b.kind === "audio") ||
    Number(Boolean(b.is_active)) - Number(Boolean(a.is_active)) ||
    Number(Boolean(a.is_prefetched)) - Number(Boolean(b.is_prefetched)) ||
    (douyinPageRank.get(b.url) || 0) - (douyinPageRank.get(a.url) || 0) ||
    (a.site === "douyin" && b.site === "douyin" ?
      Number(Boolean(b.has_audio || b.audio_url)) - Number(Boolean(a.has_audio || a.audio_url)) : 0) ||
    (b.height || 0) - (a.height || 0) ||
    Number(!b.needs_mux || Boolean(b.audio_url)) - Number(!a.needs_mux || Boolean(a.audio_url)) ||
    (b.fps || 0) - (a.fps || 0) ||
    (b.size || 0) - (a.size || 0)).slice(0, maxMedia);
}

function publishMedia(tabId, state, tab) {
  const media = combinedMedia(state, tab?.url, tab?.title);
  void chrome.storage.session.set({["media:" + tabId]: state}).catch(() => {});
  setBadge(tabId, media.length);
  notifyMedia(tabId, media, tab?.url);
}

function stateForPage(tabId, url, startedAt = 0) {
  const key = pageKey(url);
  const previous = mediaStateByTab.get(tabId);
  if (previous && (!key || previous.key === key)) return previous;
  if (previous && !previous.key) {
    previous.key = key;
    return previous;
  }
  clearBatch(tabId);
  const state = newMediaState(key, startedAt);
  mediaStateByTab.set(tabId, state);
  return state;
}

function cleanYouTubeMeta(value, pageUrl) {
  const id = pageKey(pageUrl).match(/^youtube:([\w-]+)$/)?.[1];
  if (!id || value?.videoId !== id) return null;
  const tracks = {};
  for (const [itag, track] of Object.entries(value.tracks || {}).slice(0, 100)) {
    if (!/^\d{1,5}$/.test(itag) || !track || typeof track !== "object") continue;
    tracks[itag] = {
      qualityLabel: cleanText(track.qualityLabel, 80), contentLength: positiveNumber(track.contentLength),
      mimeType: cleanText(track.mimeType, 120), isAudio: track.isAudio === true, isVideo: track.isVideo === true,
      bitrate: positiveNumber(track.bitrate), fps: positiveNumber(track.fps), height: positiveNumber(track.height),
      needsMux: typeof track.needsMux === "boolean" ? track.needsMux : undefined
    };
  }
  return {videoId: id, title: cleanText(value.title), tracks};
}

function cleanPageMedia(items, site, pageUrl, title) {
  if (!Array.isArray(items)) return [];
  return items.slice(0, maxMedia).flatMap((entry) => {
    const url = mediaUrl(entry?.url);
    if (!url) return [];
    const mime_type = normalizeMime(cleanText(entry.mime_type, 120));
    const ext = mediaExtension(cleanText(entry.ext, 12).toLowerCase()) || extensionsByMime.get(mime_type);
    if (!ext) return [];
    const quality_label = cleanText(entry.quality_label, 80);
    const kind = mime_type.startsWith("audio/") ? "audio" : ext === "m3u8" ? "hls" : "video";
    const audio = kind === "video" && entry.needs_mux === true ? mediaUrl(entry.audio_url) : null;
    const audio_url = audio && (isYouTubePlayback(audio) ? withoutChunks(audio, youtubeChunks) :
      isBilibiliTrack(audio, site) ? withoutChunks(audio, biliChunks) :
      site === "douyin" ? douyinTrackUrl(audio) : audio.href) || undefined;
    const item = {
      url: url.href, ...namedStream(site === "douyin" ? douyinTitle(title, entry.display_title) : title, ext, quality_label),
      site, ext, format: formatLabel(ext),
      mime_type, kind, quality_label, audio_url, needs_mux: entry.needs_mux === true, referer: pageUrl,
      size: positiveNumber(entry.size), height: positiveNumber(entry.height), fps: positiveNumber(entry.fps),
      bitrate: positiveNumber(entry.bitrate)
    };
    if (site === "youtube" && /^\d{1,5}$/.test(entry.itag)) {
      item.itag = String(entry.itag);
      item.video_id = pageKey(pageUrl).slice(8);
      if (isYouTubePlayback(url)) {
        item.url = withoutChunks(url, youtubeChunks);
        item.playback_id = url.searchParams.get("id") || url.searchParams.get("ei");
      }
    } else if (site === "bilibili" && isBilibiliTrack(url, site)) {
      const {group, representation} = biliTrackInfo(url);
      item.url = withoutChunks(url, biliChunks);
      item.stream_group = group;
      item.audio_rank = biliAudioRanks.indexOf(representation) + 1;
    } else if (site === "douyin") {
      if (douyinUnsignedWebid(url)) return [];
      if (audio && douyinUnsignedWebid(audio)) return [];
      item.url = douyinTrackUrl(url);
      item.aweme_id = douyinAwemeId(entry.aweme_id) || douyinPageId(httpUrl(pageUrl));
      item.has_audio = kind === "video" && ext === "mp4" && !item.needs_mux && entry.has_audio === true &&
        !/\/media-video(?:[-/]|$)/i.test(url.pathname);
      item.is_active = true;
    }
    return [item];
  });
}

function mergeDouyinMeta(previous, incoming) {
  if (!incoming || typeof incoming !== "object") return previous || null;
  const byAsset = {...(previous?.byAsset || {})};
  for (const [key, entry] of Object.entries(incoming.byAsset || {})) {
    if (!key || !entry || typeof entry !== "object") continue;
    byAsset[key] = {
      awemeId: douyinAwemeId(entry.awemeId),
      title: cleanText(entry.title, 200),
      qualityLabel: cleanText(entry.qualityLabel, 60),
      height: positiveNumber(entry.height),
      isAudio: entry.isAudio === true,
      isVideo: entry.isVideo === true,
      isMuxed: entry.isMuxed === true,
      bitrate: positiveNumber(entry.bitrate),
      size: positiveNumber(entry.size)
    };
  }
  const keys = Object.keys(byAsset);
  if (keys.length > 800) {
    for (const oldKey of keys.slice(0, keys.length - 800)) delete byAsset[oldKey];
  }
  return {
    activeAwemeId: douyinAwemeId(incoming.activeAwemeId) || previous?.activeAwemeId || "",
    activeTitle: cleanText(incoming.activeTitle, 200) || previous?.activeTitle || "",
    byAsset
  };
}

function reportPageMedia(message, tab) {
  const page = mediaUrl(message.pageUrl);
  const current = httpUrl(tab?.url);
  const site = page && mediaSite(page);
  if (!site || message.site !== site || !current || page.origin !== current.origin ||
      pageKey(page.href) !== pageKey(current.href)) return;
  const state = stateForPage(tab.id, current.href);
  const title = cleanText(message.pageTitle);
  const douyinId = site === "douyin" ? douyinPageId(page) || douyinAwemeId(message.douyinAwemeId) : undefined;
  const douyinMeta = site === "douyin" ? mergeDouyinMeta(state.douyinMeta, message.douyinMeta) : state.douyinMeta;
  const meta = site === "youtube" ? cleanYouTubeMeta(message.youtubeMeta, page.href) : null;
  const items = cleanPageMedia(message.media, site, page.href, title || tab.title);
  const titleHint = site === "douyin" ?
    douyinTitle(title, items[0]?.display_title, douyinId === state.douyinAwemeId ? state.titleHint : "", tab.title) :
    meta?.title || state.youtubeMeta?.title || title || state.titleHint;
  const youtubeMeta = meta || state.youtubeMeta;
  const pageMedia = items.length || !["youtube", "bilibili"].includes(site) ? items : state.pageMedia;
  if (titleHint === state.titleHint && douyinId === state.douyinAwemeId &&
      JSON.stringify(youtubeMeta) === JSON.stringify(state.youtubeMeta) &&
      JSON.stringify(douyinMeta) === JSON.stringify(state.douyinMeta) &&
      JSON.stringify(pageMedia) === JSON.stringify(state.pageMedia)) return;
  Object.assign(state, {titleHint, youtubeMeta, douyinMeta, pageMedia, douyinAwemeId: douyinId});
  publishMedia(tab.id, state, tab);
}

function setBadge(tabId, count) {
  void chrome.action.setBadgeBackgroundColor({tabId, color: "#4f46e5"}).catch(() => {});
  void chrome.action.setBadgeText({tabId, text: count ? String(count) : ""}).catch(() => {});
}

function notifyMedia(tabId, media, pageUrl) {
  void chrome.tabs.sendMessage(tabId, {type: "MEDIA_DETECTED", media, pageUrl}).catch(() => {});
}

function clearBatch(tabId) {
  const batch = batchesByTab.get(tabId);
  if (batch) clearTimeout(batch.timer);
  batchesByTab.delete(tabId);
}

async function resetMedia(tabId, removed = false, url, timeStamp) {
  mediaTabs.delete(tabId);
  await mediaReady;
  clearBatch(tabId);
  if (removed) mediaStateByTab.delete(tabId);
  else mediaStateByTab.set(tabId, newMediaState(pageKey(url), timeStamp));
  void chrome.storage.session.remove([`media:${tabId}`, `grab:${tabId}`]).catch(() => {});
  if (!removed) {
    setBadge(tabId, 0);
    notifyMedia(tabId, [], url);
  }
}

function appendMediaReport(tabId, item) {
  const batch = batchesByTab.get(tabId);
  if (batch) {
    batch.items.set(mediaKey(item), item);
    return;
  }
  const pending = {items: new Map([[mediaKey(item), item]])};
  pending.timer = setTimeout(async () => {
    try {
      const state = mediaStateByTab.get(tabId);
      const [settings, tab] = await Promise.all([getSettings(), chrome.tabs.get(tabId)]);
      const storeId = await cookieStoreFor(tab);
      if (batchesByTab.get(tabId) !== pending) return;
      batchesByTab.delete(tabId);
      const media = await Promise.all([...pending.items.values()].map(async (entry) => ({
        ...entry,
        referer: pageReferer(entry.referer, tab.url),
        cookies: tab.incognito && !storeId ? "" : await cookieHeader(entry.url, storeId),
        user_agent: navigator.userAgent
      })));
      if (mediaStateByTab.get(tabId) !== state) return;
      await request(settings, "/api/media/sniff", {
        method: "POST",
        body: {tab_id: tabId, page_url: tab.url, page_title: tab.title, media}
      });
    } catch {
      if (batchesByTab.get(tabId) === pending) batchesByTab.delete(tabId);
    }
  }, 400);
  batchesByTab.set(tabId, pending);
}

function pageReferer(referer, pageUrl) {
  const source = httpUrl(referer);
  const page = httpUrl(pageUrl);
  return source && page && source.origin !== page.origin ? source.href : page?.href || source?.href;
}

async function detectMedia(details, readHeaders) {
  if (details.tabId < 0 || details.type === "main_frame") return;
  const url = httpUrl(details.url);
  if (!url) return;
  const youtube = isYouTubePlayback(url);
  if (details.method !== "GET" && !(youtube && details.method === "POST")) return;
  if (readHeaders && (details.statusCode < 200 || details.statusCode >= 300)) return;

  const headers = readHeaders ? details.responseHeaders : undefined;
  const declaredMime = normalizeMime(responseHeader(headers, "content-type"));
  const bilibili = isBilibiliTrack(url, mediaSite(httpUrl(details.initiator)));
  const douyinCdn = isDouyinCdn(url);
  const douyinPathAudio = /\/media-audio(?:[-/]|$)|\/audio\/|audio[_-]/i.test(url.pathname);
  const douyinPathVideo = /\/media-video(?:[-/]|$)|\.m4s$/i.test(url.pathname);
  const douyinAudio = douyinCdn && (douyinPathAudio || (!douyinPathVideo && (declaredMime.startsWith("audio/") ||
    douyinMediaHint(url, "audio"))));
  const douyinVideo = douyinCdn && !douyinAudio && (douyinPathVideo || douyinMediaHint(url, "video"));
  const headerExt = inferExtensionFromHeaders(headers);
  const urlExt = inferExtensionFromUrl(url);
  const inferredExt = headerExt || urlExt;
  const isMediaMime = extensionsByMime.has(declaredMime) || /^(?:video|audio)\//.test(declaredMime);
  if (!youtube && !bilibili && !douyinAudio && !douyinVideo && !inferredExt && !isMediaMime &&
      declaredMime !== "application/octet-stream") return;
  const length = Number(responseHeader(headers, "content-length")) || 0;
  const rangeSize = Number(responseHeader(headers, "content-range")?.match(/\/(\d+)\s*$/)?.[1]) || 0;
  const size = rangeSize || length;
  const queryMedia = !inferredExt && !isMediaMime && mediaQueryValues(url)
    .find((value) => /^(?:video|audio)(?:\/|$)/.test(value));
  if (!youtube && !bilibili && !douyinAudio && !douyinVideo && !inferredExt && !isMediaMime && !queryMedia &&
      !(size >= 200 * 1024 && /\/(?:video|audio|media|stream|play)(?:\/|$)/i.test(url.pathname))) return;
  if (inferredExt === "ts" && size < 200 * 1024) return;

  const tabId = details.tabId;
  let cached = mediaTabs.get(tabId);
  if (!cached) {
    cached = {expires: 0};
    mediaTabs.set(tabId, cached);
  }
  if (Date.now() >= cached.expires) {
    cached.promise = chrome.tabs.get(tabId).catch(() => null);
    cached.expires = Date.now() + 500;
  }
  const [, tab] = await Promise.all([mediaReady, cached.promise]);
  if (!tab || mediaTabs.get(tabId) !== cached) return;
  const state = stateForPage(tabId, tab.url, details.timeStamp);
  if (details.timeStamp < state.startedAt) return;
  const site = mediaSite(httpUrl(tab.url));
  const title = state.titleHint || tab.title;
  const douyin = site === "douyin" && douyinCdn;
  if (!douyin && (douyinAudio || douyinVideo) && !inferredExt && !isMediaMime && !queryMedia) return;
  const completeSize = rangeSize || (details.statusCode === 206 ? 0 : size);
  const specialized = youtube ? youtubeStream(url, declaredMime, state.youtubeMeta, tab.url, title) :
    bilibili ? biliStream(url, declaredMime, tab.url, title, completeSize) : null;
  const items = state.networkMedia;
  const key = douyin ? douyinTrackUrl(url) : specialized ? mediaKey(specialized) : url.href;
  const index = items.findIndex((item) => mediaKey(item) === key);
  const previous = items[index];
  if (previous && !readHeaders && (!specialized || previous.url === specialized.url)) return;
  const ext = headerExt || previous?.ext || urlExt;
  const mime = isMediaMime ? declaredMime : previous?.mime_type || mediaTypes[ext]?.[0] || declaredMime;
  const isAudio = mime.startsWith("audio/") || mediaTypes[ext]?.[0].startsWith("audio/") ||
    /^audio(?:\/|$)/.test(queryMedia || "");
  const kind = ext === "m3u8" ? "hls" : isAudio ? "audio" : "video";
  const item = specialized || (douyin ? douyinStream(url, mime, ext, douyinAudio || isAudio || previous?.kind === "audio",
    tab.url, title, completeSize || previous?.size || 0, previous?.active_aweme_id || state.douyinAwemeId,
    previous?.observed_at || details.timeStamp) : {
    url: url.href,
    ...mediaName(url, ext, tab?.title),
    ext,
    format: formatLabel(ext),
    mime_type: mime,
    size: (details.statusCode === 206 && !rangeSize ? Math.max(size, previous?.size || 0) : size) ||
      previous?.size || 0,
    kind,
    site,
    title_hint: previous?.title_hint || (site !== "youtube" && site !== "bilibili" ? state.titleHint : ""),
    referer: httpUrl(details.initiator)?.href || previous?.referer || httpUrl(tab?.url)?.href || ""
  });
  if (specialized && previous) {
    item.size ||= previous.size;
    if (previous.kind === "audio" && item.kind !== "audio" && bilibili && !declaredMime) return;
  }
  if (previous && Object.keys(item).every((key) => item[key] === previous[key])) return;
  if (index < 0) items.unshift(item);
  else items[index] = item;
  if (items.length > maxMedia) items.length = maxMedia;
  publishMedia(tabId, state, tab);
  appendMediaReport(tabId, item);
}

chrome.webRequest.onBeforeRequest.addListener((details) => {
  if (details.type === "main_frame" && details.tabId >= 0) {
    void resetMedia(details.tabId, false, details.url, details.timeStamp);
  } else {
    void detectMedia(details, false);
  }
}, {urls: ["<all_urls>"]});

chrome.webRequest.onHeadersReceived.addListener((details) => {
  void detectMedia(details, true);
}, {urls: ["<all_urls>"]}, ["responseHeaders"]);

chrome.tabs.onRemoved.addListener((tabId) => void resetMedia(tabId, true));

chrome.tabs.onUpdated.addListener((tabId, changes, tab) => {
  if (!changes.url) return;
  mediaTabs.delete(tabId);
  const changedAt = Date.now();
  void mediaReady.then(() => {
    const before = mediaStateByTab.get(tabId);
    const state = stateForPage(tabId, changes.url, changedAt);
    if (before !== state) publishMedia(tabId, state, tab);
  });
});

async function pageLinks(tabId) {
  try {
    return await chrome.tabs.sendMessage(tabId, {type: "COLLECT_PAGE_LINKS"});
  } catch {
    throw new Error("无法抓取此页面。请打开普通网页，必要时刷新后重试。");
  }
}

function notification(message) {
  return chrome.notifications.create({
    type: "basic", iconUrl: "icons/icon128.png", title: "NovaIDM", message
  });
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    for (const [id, title, contexts] of [
      ["link", "使用 NovaIDM 下载链接", ["link"]],
      ["media", "使用 NovaIDM 下载此媒体", ["video", "audio", "image"]],
      ["grab", "使用 NovaIDM 抓取本页全部链接", ["page"]]
    ]) {
      chrome.contextMenus.create({id, title, contexts}, () => void chrome.runtime.lastError);
    }
  });
});

chrome.runtime.onStartup?.addListener(async () => {
  const settings = await getSettings();
  if (settings.autoWakeDesktop && !settings.token) {
    await syncNativeConfig(settings, "get_config").catch(() => {});
  }
});

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  try {
    if (info.menuItemId === "grab") {
      const links = await pageLinks(tab.id);
      await chrome.storage.session.set({[`grab:${tab.id}`]: links});
      try {
        await chrome.action.openPopup({windowId: tab.windowId});
      } catch {
        await notification(`已抓取 ${links.length} 个链接，打开 NovaIDM 扩展即可选择下载。`);
      }
      return;
    }
    const storeId = await cookieStoreFor(tab);
    await sendDownload(await getSettings(), {
      url: info.linkUrl || info.srcUrl,
      referer: info.frameUrl || info.pageUrl
    }, tab, storeId, !tab?.incognito || Boolean(storeId));
  } catch (error) {
    await notification(error.message || "请求失败，请检查 NovaIDM 是否在线。").catch(() => {});
  }
});

async function handleMessage(message, sender) {
  const fromPage = Boolean(sender.tab);
  const tabId = sender.tab?.id ?? message.tabId;
  const settings = await getSettings();
  const tab = sender.tab || (Number.isInteger(tabId) ? await chrome.tabs.get(tabId).catch(() => null) : null);
  const post = (path, body, timeout) => request(settings, path, {method: "POST", body, timeout});

  switch (message.type) {
    case "GET_STATUS":
      if (!fromPage && message.draft) {
        return ping({serverUrl: bridgeAddress(message.draft.serverUrl), token: message.draft.token}, true);
      }
      return ping(settings, message.force);
    case "GET_TAB_MEDIA":
      await mediaReady;
      return Number.isInteger(tabId) ? combinedMedia(stateForPage(tabId, tab?.url), tab?.url, tab?.title) : [];
    case "REPORT_PAGE_MEDIA":
      if (!fromPage || sender.frameId !== 0) break;
      await mediaReady;
      return reportPageMedia(message, await chrome.tabs.get(tabId).catch(() => null));
    case "GET_SETTINGS":
      return fromPage ? {showFloatingBar: settings.showFloatingBar} : settings;
    case "SAVE_SETTINGS":
      if (!fromPage) return saveSettings(message.settings);
      break;
    case "WAKE_DESKTOP":
      if (!fromPage) return wakeDesktopApp(settings);
      break;
    case "SYNC_NATIVE_CONFIG":
      if (!fromPage && !settings.token && settings.autoWakeDesktop) {
        return syncNativeConfig(settings, "get_config").catch(() => settings);
      }
      if (!fromPage) return settings;
      break;
    case "SYNC_DESKTOP_RULES":
      if (!fromPage) return syncDesktopRules(settings);
      break;
    case "SEND_DOWNLOAD": {
      const storeId = await cookieStoreFor(tab);
      const item = {...message.item, referer: pageReferer(message.item.referer, tab?.url)};
      return sendDownload(settings, item, tab, storeId, !tab?.incognito || Boolean(storeId));
    }
    case "SEND_BATCH": {
      if (!Array.isArray(message.items) || !message.items.length) throw new Error("请选择要下载的链接");
      const storeId = await cookieStoreFor(tab);
      const items = await Promise.all(message.items.map((item) =>
        downloadPayload({...item, referer: pageReferer(item.referer, tab?.url)},
          tab, storeId, !tab?.incognito || Boolean(storeId))));
      return postDownload(settings, "/api/downloads/batch", {items, auto_start: true}, 15000);
    }
    case "GET_TASKS":
      return request(settings, "/api/tasks");
    case "TASK_ACTION":
      if (fromPage) break;
      if (["pause", "resume"].includes(message.action)) {
        return post(`/api/tasks/${encodeURIComponent(message.id)}/${message.action}`);
      }
      throw new Error("无效的任务操作");
    case "GRAB_PAGE_LINKS": {
      if (fromPage) break;
      if (!Number.isInteger(tabId)) return [];
      const key = `grab:${tabId}`;
      const pending = (await chrome.storage.session.get(key))[key];
      if (pending) await chrome.storage.session.remove(key);
      return message.pendingOnly ? pending : pending || await pageLinks(tabId);
    }
  }
  throw new Error("不支持的扩展操作");
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || !message?.type) return false;
  handleMessage(message, sender).then(
    (data) => respond({ok: true, data}),
    (error) => respond({ok: false, error: error.message || "请求失败"})
  );
  return true;
});
