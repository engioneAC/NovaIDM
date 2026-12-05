const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

// Real Douyin URL shapes captured from live douyin.com traffic
const UNSIGNED_API_URL =
  "https://v26-web-prime.douyinvod.com/video/tos/cn/tos-cn-vd-0026/oYEvabDzAIZgQVis7gPiuZA9GMLAwAy4BAIh4/media-video-avc1/?a=6383&mime_type=video_mp4&signature=23f6bce8931a6c3b1b7429204700da3c&tk=webid";

const VID1_URL =
  "https://v26-web-prime.douyinvod.com/video/tos/cn/tos-cn-ve-15/oEB7VuQbAAPi4AGZjsvgwIAAsgaLMZiyugD4I/media-video-hvc1/?a=6383&br=1279&bt=1279&mime_type=video_mp4&btag=c0000e00028000&expire=1796541525&signature=abb08a0c320443296ef5f2e3b6a7aff0&tk=webid&webid=3c8fd86a-15da34519acac1dd02cfc73fdc3fe828&fid=0c7b";
const AUD1_URL =
  "https://v26-web-prime.douyinvod.com/video/tos/cn/tos-cn-ve-15/oEB7VuQbAAPi4AGZjsvgwIAAsgaLMZiyugD4I/media-audio-und-mp4a/?a=6383&br=41&bt=41&mime_type=video_mp4&btag=c0000e00028000&expire=1796541525&signature=617dab98de5f1b64787d159adb265f87&tk=webid&webid=3c8fd86a-15da34519acac1dd02cfc73fdc3fe828&fid=0c7b";

const VID2_URL =
  "https://v26-web-prime.douyinvod.com/video/tos/cn/tos-cn-ve-15/ocAAQijwIhkTBCpAePbBfVA5gNi6AAAgr1U2IJ/media-video-hvc1/?a=6383&br=1148&bt=1148&mime_type=video_mp4&btag=c0000e00030000&expire=1796541715&signature=0db4a9d907f4d3723cb2114feb423e89&tk=webid&webid=3c8fd86a-131fbede59081ea41ed46a3af3cd7bae&fid=0c7b";
const AUD2_URL =
  "https://v26-web-prime.douyinvod.com/video/tos/cn/tos-cn-ve-15/oIAAIWBqiArwhCQ8AesJABjAk52IgNAPg1fbsi/media-audio-und-mp4a/?a=6383&br=190&bt=190&mime_type=video_mp4&btag=c0000e00030000&expire=1796541715&signature=79bc4e6ab18d10790af9dc32ce06a16f&tk=webid&webid=3c8fd86a-131fbede59081ea41ed46a3af3cd7bae&fid=0c7b";

// 1. Load background.js in a minimal Chrome MV3 mock
const listeners = { headers: null, msg: null };
let publishedMedia = [];
const tabObj = { id: 7, url: "https://www.douyin.com/?recommend=1", title: "抖音-记录美好生活" };
const bgSandbox = {
  URL, URLSearchParams, Map, Set, RegExp, Date, Math, Number, String, Boolean, Array, Object, JSON, Promise, Error,
  setTimeout: () => 0, clearTimeout: () => {},
  navigator: { userAgent: "Mozilla/5.0 Test" },
  fetch: async () => ({ ok: true, json: async () => ({ status: "ok", app: "NovaIDM" }) }),
  chrome: {
    runtime: { id: "test-ext", onInstalled: { addListener() {} }, onMessage: { addListener(fn) { listeners.msg = fn; } } },
    storage: {
      local: { get: async (d) => ({ ...d }), set: async () => {} },
      session: { get: async () => ({}), set: async () => {}, remove: async () => {} }
    },
    downloads: { onCreated: { addListener() {} } },
    webRequest: {
      onBeforeRequest: { addListener() {} },
      onHeadersReceived: { addListener(fn) { listeners.headers = fn; } }
    },
    tabs: {
      get: async () => tabObj,
      onRemoved: { addListener() {} },
      onUpdated: { addListener() {} },
      sendMessage: async (_id, payload) => {
        if (payload.type === "MEDIA_DETECTED") publishedMedia = payload.media;
      }
    },
    action: { setBadgeBackgroundColor: async () => {}, setBadgeText: async () => {} },
    contextMenus: { removeAll() {}, create() {}, onClicked: { addListener() {} } },
    cookies: { getAll: async () => [], getAllCookieStores: async () => [] },
    notifications: { create: async () => {} }
  }
};
vm.createContext(bgSandbox);
vm.runInContext(fs.readFileSync("D:/IDM/ai_idm/extension/background.js", "utf8"), bgSandbox);

// 2. Test page_extractor.js feed caching + unsigned tk=webid suppression + douyinMeta asset mapping
const posted = [];
const pageCard = {
  getAttribute: (k) => (k === "data-e2e-vid" ? "7400000000000000001" : null),
  querySelector: (sel) => {
    if (sel === '[data-e2e="video-desc"]') return { textContent: "谁不想这样被哭哥骚扰一整局。#在哭泣 #无畏契约" };
    return null;
  },
  querySelectorAll: () => []
};
const pageSandbox = {
  URL, URLSearchParams, Map, Set, WeakMap, WeakSet, RegExp, Date, Math, Number, String, Boolean, Array, Object, JSON, Promise, Reflect, Error,
  setTimeout: () => 0, clearTimeout: () => {},
  innerWidth: 1920, innerHeight: 1080,
  location: { hostname: "www.douyin.com", pathname: "/", search: "?recommend=1", href: "https://www.douyin.com/?recommend=1", origin: "https://www.douyin.com" },
  document: {
    title: "抖音-记录美好生活",
    addEventListener() {},
    querySelector: (sel) => {
      if (sel === '[data-e2e="feed-active-video"]') return pageCard;
      if (sel === "script#RENDER_DATA") return null;
      return null;
    },
    querySelectorAll: () => []
  },
  Element: class {},
  MutationObserver: class { observe() {} },
  XMLHttpRequest: { prototype: { open() {}, send() {} } },
  fetch: async () => ({ ok: true, clone() { return this; }, json: async () => ({}) }),
  window: null
};
const pageMsgListeners = [];
pageSandbox.window = pageSandbox;
pageSandbox.addEventListener = (type, fn) => { if (type === "message") pageMsgListeners.push(fn); };
pageSandbox.postMessage = (msg) => posted.push(msg);
vm.createContext(pageSandbox);
vm.runInContext(fs.readFileSync("D:/IDM/ai_idm/extension/page_extractor.js", "utf8"), pageSandbox);

// Feed simulated Douyin /aweme/v1/web/tab/feed response containing Video #1 (active) + Video #2 (prefetched)
const feedPayload = {
  aweme_list: [
    {
      aweme_id: "7400000000000000001",
      desc: "谁不想这样被哭哥骚扰一整局。#在哭泣 #无畏契约",
      author: { nickname: "主播A" },
      video: {
        height: 1080,
        bit_rate: [
          { gear_name: "normal_1080_0", is_h265: 0, play_addr: { height: 1080, data_size: 44790000, url_list: [UNSIGNED_API_URL] } },
          { gear_name: "normal_1080_0", is_h265: 1, play_addr: { height: 1080, data_size: 28830119, url_list: [VID1_URL.split("&webid=")[0]] } }
        ],
        bit_rate_audio: [
          { play_addr: { data_size: 931804, url_list: [AUD1_URL.split("&webid=")[0]] } }
        ]
      }
    },
    {
      aweme_id: "7400000000000000002",
      desc: "下个预加载视频：绝美海边日落4K实拍",
      author: { nickname: "摄影师B" },
      video: {
        height: 1080,
        bit_rate: [
          { gear_name: "normal_1080_0", is_h265: 1, play_addr: { height: 1080, data_size: 53691378, url_list: [VID2_URL.split("&webid=")[0]] } }
        ],
        bit_rate_audio: [
          { play_addr: { data_size: 8902420, url_list: [AUD2_URL.split("&webid=")[0]] } }
        ]
      }
    }
  ]
};

// Trigger real REQUEST_PAGE_MEDIA message into page_extractor.js
const vmWin = vm.runInContext("window", pageSandbox);
vmWin.__ROUTER_DATA__ = feedPayload;
for (const fn of pageMsgListeners) {
  fn({ source: vmWin, origin: "https://www.douyin.com", data: { source: "NOVA_IDM_CONTENT", type: "REQUEST_PAGE_MEDIA" } });
}

const pageReport = posted[posted.length - 1];
assert(pageReport && pageReport.type === "PAGE_MEDIA", "Expected PAGE_MEDIA report");
assert.strictEqual(pageReport.media.length, 0, "Unsigned tk=webid API URLs must NOT be emitted as direct downloads (prevents HTTP 403)");
assert(pageReport.douyinMeta && Object.keys(pageReport.douyinMeta.byAsset).length >= 4, "douyinMeta.byAsset should index all video & audio assets");

async function run() {
  // Forward page report (including douyinMeta) into background.js
  await new Promise((resolve) => {
    listeners.msg(
      { ...pageReport, type: "REPORT_PAGE_MEDIA" },
      { id: "test-ext", tab: tabObj, frameId: 0 },
      (res) => {
        assert(res && res.ok, `REPORT_PAGE_MEDIA failed: ${JSON.stringify(res)}`);
        resolve();
      }
    );
  });

  // Simulate live signed network responses for BOTH active Video #1 and prefetched Video #2!
  const responses = [
    [VID1_URL, 28830119],
    [AUD1_URL, 931804],
    [VID2_URL, 53691378],
    [AUD2_URL, 8902420]
  ];
  for (let i = 0; i < responses.length; i++) {
    const [url, len] = responses[i];
    listeners.headers({
      tabId: 7, type: "xmlhttprequest", method: "GET", statusCode: 200,
      url, initiator: "https://www.douyin.com", timeStamp: 1000 + i * 10,
      responseHeaders: [
        { name: "Content-Type", value: "video/mp4" },
        { name: "Content-Length", value: String(len) }
      ]
    });
  }
  await new Promise((resolve) => setTimeout(resolve, 30));

  const videos = publishedMedia.filter((m) => m.kind === "video");
  const audios = publishedMedia.filter((m) => m.kind === "audio");
  assert.strictEqual(videos.length, 2, `Expected 2 video items, got ${videos.length}`);
  assert.strictEqual(audios.length, 2, `Expected 2 audio items (from /media-audio-und-mp4a/), got ${audios.length}`);

  // Video #1 must be FIRST (is_active=true), paired EXCLUSIVELY with Audio #1, with Video #1's title!
  const v1 = videos[0];
  assert.strictEqual(v1.url, VID1_URL);
  assert.strictEqual(v1.audio_url, AUD1_URL, "Video #1 must pair exclusively with Audio #1 (same webid/awemeId)");
  assert.strictEqual(v1.is_active, true, "Video #1 must be marked is_active");
  assert.strictEqual(v1.is_prefetched, false);
  assert(v1.display_title.includes("哭哥"), `Wrong title on Video #1: ${v1.display_title}`);

  // Prefetched Video #2 must be SECOND (is_prefetched=true), paired EXCLUSIVELY with Audio #2, with Video #2's OWN title!
  const v2 = videos[1];
  assert.strictEqual(v2.url, VID2_URL);
  assert.strictEqual(v2.audio_url, AUD2_URL, "Video #2 must pair exclusively with Audio #2 (same webid/awemeId)");
  assert.strictEqual(v2.is_active, false);
  assert.strictEqual(v2.is_prefetched, true, "Prefetched Video #2 must be marked is_prefetched");
  assert(v2.display_title.includes("绝美海边日落"), `Prefetched Video #2 got wrong title: ${v2.display_title}`);

  console.log("[PASS] Real Douyin live-URL test passed:");
  console.log("  - Unsigned tk=webid (403) suppressed cleanly");
  console.log("  - /media-audio-und-mp4a/ (with mime_type=video_mp4) recognized as audio");
  console.log("  - Active Video #1 paired with Audio #1:", v1.filename);
  console.log("  - Prefetched Video #2 paired with Audio #2:", v2.filename);
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
