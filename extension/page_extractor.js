(() => {
  const matches = (domain) => location.hostname === domain || location.hostname.endsWith("." + domain);
  const site = [
    ["bilibili", "bilibili.com"], ["youtube", "youtube.com"], ["douyin", "douyin.com"],
    ["tiktok", "tiktok.com"], ["xiaohongshu", "xiaohongshu.com"], ["weibo", "weibo.com"],
    ["weibo", "weibo.cn"], ["x", "x.com"], ["x", "twitter.com"]
  ].find(([, domain]) => matches(domain))?.[0];
  if (!site) return;

  const biliQualities = {
    127: ["8K", 4320], 126: ["杜比视界", 2160], 125: ["HDR", 2160], 120: ["4K", 2160],
    116: ["1080P60", 1080], 112: ["1080P+", 1080], 80: ["1080P", 1080],
    64: ["720P", 720], 32: ["480P", 480], 16: ["360P", 360]
  };
  const biliCodecs = {7: "AVC", 12: "HEVC", 13: "AV1"};
  const clean = (value) => typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, 300) : "";
  const text = (selector, root = document) => clean(root.querySelector(selector)?.textContent);
  const number = (value) => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;
  function http(value) {
    try {
      const url = new URL(value);
      if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password) return url.href;
    } catch {}
    return "";
  }

  function item(url, title, ext, mime_type, quality_label, extra = {}) {
    const safeTitle = title.replace(/[<>:"/\\|?*\x00-\x1f]/g, "").trim().slice(0, 85)
      .replace(/[\uD800-\uDBFF]$/, "").replace(/[. ]+$/, "") || site;
    const label = quality_label ? " [" + quality_label + "]" : "";
    return {
      url, display_title: title, filename: safeTitle + label + "." + ext,
      ext, format: ext === "mpd" ? "DASH" : ext.toUpperCase(), mime_type, quality_label,
      kind: mime_type.startsWith("audio/") ? "audio" : ext === "m3u8" ? "hls" : "video",
      site, referer: location.href, ...extra
    };
  }

  function routeKey(value = location.href) {
    const url = new URL(value);
    return site === "bilibili" ? url.pathname + "?p=" + (url.searchParams.get("p") || "1") :
      site === "youtube" ? url.searchParams.get("v") || url.pathname : url.pathname + url.search;
  }

  let lastRoute = routeKey();
  let tappedPlayinfo;
  let initialPlayinfo;
  let initialPlayinfoRoute;
  let lastReport = "";
  let timer;
  let retries = [];

  function updateRoute() {
    const route = routeKey();
    if (route !== lastRoute) {
      lastRoute = route;
      tappedPlayinfo = undefined;
      lastReport = "";
    }
    return route;
  }

  function biliTitle(requestUrl) {
    const state = window.__INITIAL_STATE__;
    const video = state?.videoData;
    const routeVideo = location.pathname.match(/\/(BV[\w]+|av\d+)/i)?.[1];
    const stateVideo = routeVideo?.toLowerCase().startsWith("av") && video?.aid ? "av" + video.aid : video?.bvid;
    const episode = location.pathname.match(/\/ep(\d+)/)?.[1];
    const epInfo = state?.epInfo;
    const search = new URL(location.href).searchParams;
    const part = number(search.get("p")) || 1;
    const partTitle = video?.pages?.find((entry) => Number(entry.page) === part)?.part ||
      video?.pages?.[part - 1]?.part;
    const videoTitle = !episode && (!routeVideo || !stateVideo || routeVideo === stateVideo) ?
      clean(video?.title) : "";
    if (videoTitle) {
      return video.pages?.length > 1 && clean(partTitle) ? videoTitle + " - " + clean(partTitle) : videoTitle;
    }
    const epId = episode || requestUrl?.searchParams.get("ep_id");
    return ((!routeVideo && (!epId || !epInfo?.id || String(epInfo.id) === epId)) && clean(epInfo?.share_copy)) ||
      text("h1.video-title") || clean(document.title.replace(/_哔哩哔哩_bilibili\s*$/i, "")) || "Bilibili";
  }

  function biliUrl(track) {
    return [track?.baseUrl, track?.base_url, track?.url,
      ...(track?.backupUrl || track?.backup_url || [])].map(http).find(Boolean);
  }

  function extractBilibili() {
    const current = window.__playinfo__;
    if (current && current !== initialPlayinfo) {
      initialPlayinfo = current;
      initialPlayinfoRoute = lastRoute;
    }
    const response = tappedPlayinfo?.body || (initialPlayinfoRoute === lastRoute && current);
    const info = response?.data?.video_info || response?.result?.video_info || response?.data ||
      response?.result || response;
    const title = biliTitle(tappedPlayinfo?.url);
    const media = [];
    const dash = info?.dash;
    const duration = number(dash?.duration) || number(info?.timelength) / 1000;
    const audio = [...(dash?.audio || []), ...(dash?.dolby?.audio || []), dash?.flac?.audio]
      .filter((track) => biliUrl(track))
      .sort((a, b) => number(b.bandwidth) - number(a.bandwidth))[0];
    const audioUrl = biliUrl(audio);
    const bytes = (track) => number(track?.size) || Math.round(number(track?.bandwidth) * duration / 8);
    for (const video of dash?.video || []) {
      const url = biliUrl(video);
      if (!url) continue;
      const [quality, height] = biliQualities[video.id] || [video.height ? video.height + "P" : "", video.height];
      const codec = biliCodecs[video.codecid] ||
        {avc1: "AVC", hev1: "HEVC", hvc1: "HEVC", av01: "AV1"}[video.codecs?.split(".")[0]];
      const label = [quality, codec].filter(Boolean).join(" ");
      const [frames, seconds = 1] = String(video.frameRate || video.frame_rate || "").split("/");
      media.push(item(url, title, "mp4", video.mimeType || video.mime_type || "video/mp4", label, {
        height, fps: number(Number(frames) / Number(seconds)), needs_mux: true,
        audio_url: audioUrl, size: bytes(video) + bytes(audio), bitrate: number(video.bandwidth)
      }));
    }
    if (audioUrl) {
      media.push(item(audioUrl, title, "m4a", audio.mimeType || audio.mime_type || "audio/mp4", "纯音频", {
        size: bytes(audio), bitrate: number(audio.bandwidth)
      }));
    }
    const progressive = info?.durl || [];
    for (const [index, segment] of progressive.entries()) {
      const url = biliUrl(segment);
      if (!url) continue;
      const ext = /(?:mp4|mp4dash)/i.test(info.format || "") || /\.mp4(?:[?#]|$)/i.test(url) ? "mp4" : "flv";
      const [quality, height] = biliQualities[info.quality] || [""];
      const label = progressive.length > 1 ? [quality, "分段 " + (index + 1)].filter(Boolean).join(" · ") : quality;
      media.push(item(url, title, ext, ext === "flv" ? "video/x-flv" : "video/mp4", label, {
        height, size: number(segment.size)
      }));
    }
    return {pageTitle: title, media};
  }

  function playurl(value) {
    try {
      const url = new URL(value?.url || value, location.href);
      if (/(?:^|\.)bilibili\.com$/.test(url.hostname) &&
          /^\/(?:x\/player\/(?:wbi\/)?playurl|pgc\/player\/web\/(?:v2\/)?playurl)\/?$/.test(url.pathname)) return url;
    } catch {}
  }

  function captureBilibili(url, requestedRoute, body) {
    if (requestedRoute !== updateRoute() || body?.code && body.code !== 0) return;
    const info = body?.data?.video_info || body?.result?.video_info || body?.data || body?.result || body;
    if (!info?.dash && !info?.durl?.length) return;
    const page = new URL(location.href);
    const bvid = page.pathname.match(/\/(BV[\w]+)/i)?.[1];
    const epId = page.pathname.match(/\/ep(\d+)/)?.[1];
    const cid = page.searchParams.get("cid");
    if ((bvid && url.searchParams.has("bvid") && url.searchParams.get("bvid") !== bvid) ||
        (epId && url.searchParams.has("ep_id") && url.searchParams.get("ep_id") !== epId) ||
        (cid && url.searchParams.has("cid") && url.searchParams.get("cid") !== cid)) return;
    const part = number(page.searchParams.get("p")) || 1;
    const video = window.__INITIAL_STATE__?.videoData;
    const expectedPart = bvid && video?.bvid === bvid ?
      video.pages?.find((entry) => Number(entry.page) === part) : undefined;
    if (expectedPart?.cid && url.searchParams.has("cid") &&
        url.searchParams.get("cid") !== String(expectedPart.cid)) return;
    tappedPlayinfo = {body, url};
    emit();
  }

  function tapJson(matchRequest, capture) {
    const originalFetch = window.fetch;
    window.fetch = function (...args) {
      const result = Reflect.apply(originalFetch, this, args);
      const url = matchRequest(args[0]);
      if (url) {
        const route = updateRoute();
        void result.then((response) => response.ok && response.clone().json())
          .then((body) => capture(url, route, body)).catch(() => {});
      }
      return result;
    };

    const requests = new WeakMap();
    const {open, send} = XMLHttpRequest.prototype;
    XMLHttpRequest.prototype.open = function (...args) {
      const result = Reflect.apply(open, this, args);
      const url = matchRequest(args[1]);
      if (url) requests.set(this, url);
      else requests.delete(this);
      return result;
    };
    XMLHttpRequest.prototype.send = function (...args) {
      const url = requests.get(this);
      requests.delete(this);
      if (url) {
        const route = updateRoute();
        this.addEventListener("loadend", () => {
          try {
            if (this.status < 200 || this.status >= 300) return;
            const body = this.responseType === "json" ? this.response : JSON.parse(this.responseText);
            capture(url, route, body);
          } catch {}
        }, {once: true});
      }
      return Reflect.apply(send, this, args);
    };
  }

  const douyinVideos = new Map();
  const douyinActiveCard = '[data-e2e="feed-active-video"]';
  const douyinCaption = '[data-e2e="video-desc"]';
  const array = (value) => Array.isArray(value) ? value : [];
  let douyinRenderData;
  let douyinRouterData;

  function douyinApi(value) {
    try {
      const url = new URL(value?.url || value, location.href);
      if (/(?:^|\.)douyin\.com$/.test(url.hostname) && /^\/aweme\/v[12]\/web\//.test(url.pathname)) return url;
    } catch {}
  }

  function jsonData(value) {
    if (typeof value !== "string") return value;
    try {
      return JSON.parse(value);
    } catch {
      try {
        return JSON.parse(decodeURIComponent(value));
      } catch {}
    }
  }

  function douyinUrl(track) {
    const address = track?.play_addr || track;
    const urls = [address?.main_url, address?.backup_url_1,
      ...array(address?.url_list)].map(http).filter(Boolean);
    const noWatermark = urls.filter((url) => !/\/playwm(?:\/|\?|$)|[?&]watermark=1(?:&|$)/i.test(url));
    const preferred = noWatermark.length ? noWatermark : urls;
    return preferred.find((url) => /^https:\/\/[^/]+\.douyinvod\.com\//i.test(url)) ||
      preferred.find((url) => url.startsWith("https:")) || preferred[0];
  }

  function douyinAllUrls(track) {
    const address = track?.play_addr || track;
    return [...new Set([address?.main_url, address?.backup_url_1,
      ...array(address?.url_list)].map(http).filter(Boolean))];
  }

  function douyinUnsignedWebid(url) {
    try {
      const parsed = new URL(url);
      return parsed.searchParams.get("tk") === "webid" && !parsed.searchParams.get("webid");
    } catch {
      return false;
    }
  }

  function douyinAssetKeys(url) {
    const keys = [];
    try {
      const parsed = new URL(url);
      const tosMatch = parsed.pathname.match(/\/tos-[^/]+\/([^/]+)(?:\/|$)/i) ||
        parsed.pathname.match(/\/([^/]+)\/media-(?:video|audio)/i);
      if (tosMatch?.[1] && tosMatch[1].length >= 12) keys.push("tos:" + tosMatch[1]);
      const sig = parsed.searchParams.get("signature");
      if (sig && sig.length >= 12) keys.push("sig:" + sig);
    } catch {}
    return keys;
  }

  function douyinAudio(track, url) {
    const address = track.play_addr || track;
    const parsed = new URL(url);
    if (/\/media-audio(?:[-/]|$)|\/audio\//i.test(parsed.pathname)) return true;
    const params = parsed.searchParams;
    return [track.mime_type, track.format, address.mime_type, address.format,
      ...["mime_type", "media_type", "file_type", "type"].map((key) => params.get(key))]
      .some((value) => /audio/i.test(value || ""));
  }

  function douyinVideoOnly(track, videoExtra, url) {
    try {
      if (url && /\/media-video(?:[-/]|$)/i.test(new URL(url).pathname)) return true;
    } catch {}
    return [track, track.play_addr, jsonData(track.video_extra), jsonData(track.play_addr?.video_extra), videoExtra]
      .some((value) => [value?.is_dash, value?.video_only].some((flag) => [true, 1, "1", "true"].includes(flag)));
  }

  function douyinStreams(video, awemeId, title) {
    const dynamic = jsonData(video.video_model)?.dynamic_video;
    const media = new Map();
    const assets = {};
    const metadata = (track) => ({
      aweme_id: awemeId,
      size: number(track.size ?? track.file_size ?? track.play_addr?.data_size ?? track.data_size),
      bitrate: number(track.bitrate ?? track.bit_rate ?? track.bandywidth ?? track.bandwidth)
    });
    const recordAsset = (track, entryMeta) => {
      for (const candidateUrl of douyinAllUrls(track)) {
        for (const key of douyinAssetKeys(candidateUrl)) {
          assets[key] = entryMeta;
        }
      }
    };
    const progressive = [
      ...array(video.bit_rate),
      {play_addr: video.play_addr_h264}, {play_addr: video.play_addr, is_h265: video.is_h265}
    ].filter((track) => douyinUrl(track));
    const audioTracks = [...array(dynamic?.dynamic_audio_list), ...array(video.bit_rate_audio),
      ...progressive.filter((track) => douyinAudio(track, douyinUrl(track)))]
      .filter((track) => douyinUrl(track));
    for (const track of audioTracks) {
      const m = metadata(track);
      recordAsset(track, {
        awemeId, title, isAudio: true, isVideo: false, isMuxed: false,
        height: 0, qualityLabel: "纯音频", bitrate: m.bitrate, size: m.size
      });
    }
    const directAudio = audioTracks
      .filter((track) => !douyinUnsignedWebid(douyinUrl(track)))
      .sort((a, b) => {
        const first = metadata(a);
        const second = metadata(b);
        return second.bitrate - first.bitrate || second.size - first.size;
      })[0];
    const directAudioUrl = douyinUrl(directAudio);

    function addVideo(track, needsMux, isDynamic = false) {
      const url = douyinUrl(track);
      if (!url || douyinAudio(track, url)) return;
      const height = number(track.play_addr?.height || track.height) ||
        number(String(track.gear_name || track.definition || "").match(/(\d{3,4})p/i)?.[1]) ||
        (!isDynamic && number(video.height)) || 0;
      const rawCodec = track.codec || track.codec_name || track.codec_type || track.codecs ||
        (url.match(/\/media-video-([a-z0-9]+)/i)?.[1] || "");
      const codec = /hevc|h265|hvc1|hev1|bytevc1/i.test(rawCodec) ||
        [true, 1, "1", "true"].includes(track.is_h265) ? "HEVC" :
        /av01|av1/i.test(rawCodec) ? "AV1" : "AVC";
      const resolution = (isDynamic && clean(track.definition)) || (height ? height + "P" : "原画");
      const qualityLabel = [resolution, codec].filter(Boolean).join(" ");
      const m = metadata(track);
      recordAsset(track, {
        awemeId, title, isAudio: false, isVideo: true, isMuxed: !needsMux,
        height, qualityLabel, bitrate: m.bitrate, size: m.size
      });
      // Do NOT emit unsigned tk=webid URLs directly (douyinvod.com returns HTTP 403 without &webid=).
      // Live signed requests captured by background.js will match via douyinMeta.byAsset!
      if (douyinUnsignedWebid(url)) return;
      if (needsMux && !directAudioUrl) return;
      const label = [qualityLabel, needsMux ? "" : "含音频"].filter(Boolean).join(" ");
      media.set(url, item(url, title, "mp4", "video/mp4", label, {
        ...m, height, fps: number(track.fps), needs_mux: needsMux,
        has_audio: !needsMux, audio_url: needsMux ? directAudioUrl : undefined
      }));
    }

    const extra = jsonData(video.video_extra);
    for (const track of progressive) {
      const url = douyinUrl(track);
      const needsMux = douyinVideoOnly(track, extra, url);
      if (!media.has(url) || needsMux) addVideo(track, needsMux);
    }
    for (const track of array(dynamic?.dynamic_video_list)) addVideo(track, true, true);
    const streams = [...media.values()].sort((a, b) => Number(b.has_audio) - Number(a.has_audio) ||
      Number(Boolean(b.audio_url)) - Number(Boolean(a.audio_url)) || b.height - a.height);
    if (directAudioUrl) streams.push(item(directAudioUrl, title, "m4a", "audio/mp4", "纯音频", metadata(directAudio)));
    return {streams, assets};
  }

  function douyinId(value) {
    return /^\d+$/.test(String(value)) ? String(value) : "";
  }

  function cacheDouyinVideo(aweme) {
    const awemeId = douyinId(aweme.aweme_id);
    if (!awemeId || !aweme.video || typeof aweme.video !== "object") return;
    const previous = douyinVideos.get(awemeId);
    const author = clean(aweme.author?.nickname) || previous?.author;
    const desc = clean(aweme.desc) || previous?.desc || "";
    const title = desc || (author ? `${author}的抖音视频` : "抖音视频");
    const {streams, assets} = douyinStreams(aweme.video, awemeId, title);
    const mergedAssets = {...(previous?.assets || {}), ...assets};
    douyinVideos.delete(awemeId);
    douyinVideos.set(awemeId, {
      awemeId, title, author, desc,
      streams: streams.length ? streams : previous?.streams || [],
      assets: mergedAssets
    });
    if (douyinVideos.size > 150) douyinVideos.delete(douyinVideos.keys().next().value);
  }

  function cacheDouyinData(data) {
    const pending = [jsonData(data)];
    const visited = new WeakSet();
    while (pending.length) {
      const value = pending.pop();
      if (!value || typeof value !== "object" || visited.has(value)) continue;
      visited.add(value);
      if (value.aweme_id && value.video) cacheDouyinVideo(value);
      for (const child of Object.values(value).reverse()) {
        if (child && typeof child === "object") pending.push(child);
      }
    }
  }

  function activeDouyinId(card) {
    const modal = new URL(location.href).searchParams.get("modal_id");
    const route = location.pathname.match(/^\/video\/(\d+)(?:\/|$)/)?.[1];
    const direct = douyinId(modal) || route || douyinId(card?.getAttribute("data-e2e-vid")) ||
      douyinId(card?.querySelector("[data-e2e-vid]")?.getAttribute("data-e2e-vid"));
    if (direct || !card) return direct;
    const linked = card.querySelector('a[href*="/video/"]')?.getAttribute("href")?.match(/\/video\/(\d+)/)?.[1];
    if (linked) return linked;

    const propId = (props) => {
      for (const value of [props, props?.aweme, props?.awemeInfo, props?.awemeData, props?.item,
        props?.itemInfo, props?.videoData, props?.data]) {
        const id = douyinId(value?.aweme_id ?? value?.awemeId);
        if (id) return id;
      }
      return "";
    };
    for (const [key, value] of Object.entries(card)) {
      if (key.startsWith("__reactProps$")) {
        const id = propId(value);
        if (id) return id;
      }
      if (key.startsWith("__reactFiber$")) {
        for (let fiber = value, depth = 0; fiber && depth < 8; fiber = fiber.return, depth++) {
          const id = propId(fiber.memoizedProps);
          if (id) return id;
        }
      }
    }
    const caption = text(douyinCaption, card);
    const matches = caption && [...douyinVideos.values()].filter((video) => video.desc === caption);
    return matches?.length === 1 ? matches[0].awemeId : "";
  }

  function buildDouyinMeta(activeId, activeTitle) {
    const byAsset = {};
    const entries = [...douyinVideos.values()].slice(-60);
    for (const entry of entries) {
      for (const [key, meta] of Object.entries(entry.assets || {})) {
        byAsset[key] = meta;
      }
    }
    return {activeAwemeId: activeId || "", activeTitle: activeTitle || "", byAsset};
  }

  function extractDouyin() {
    const render = document.querySelector("script#RENDER_DATA")?.textContent;
    if (render && render !== douyinRenderData) {
      douyinRenderData = render;
      cacheDouyinData(render);
    }
    const router = window.__ROUTER_DATA__;
    if (router && router !== douyinRouterData) {
      douyinRouterData = router;
      cacheDouyinData(router);
    }
    const card = document.querySelector(douyinActiveCard);
    const douyinAwemeId = activeDouyinId(card);
    const current = douyinVideos.get(douyinAwemeId);
    const pageTitle = current?.desc || (card && text(douyinCaption, card)) || current?.title || "";
    const douyinMeta = buildDouyinMeta(douyinAwemeId, pageTitle);
    if (current?.streams.length) {
      return {pageTitle, douyinAwemeId, douyinMeta, media: current.streams};
    }
    const direct = extractSocial(card);
    return {
      ...direct,
      pageTitle: pageTitle || direct.pageTitle || "",
      douyinAwemeId,
      douyinMeta
    };
  }

  function youtubeQuality(format, mimeType) {
    if (mimeType.startsWith("audio/")) return "纯音频";
    const codec = mimeType.match(/av01|vp09|vp9|avc1|hev1|hvc1/i)?.[0].toLowerCase();
    const resolution = (format.qualityLabel || (format.height ? format.height + "p" : ""))
      .replace(/^2160p/i, "4K").replace(/^4320p/i, "8K").replace(/^(\d+)p/i, "$1P");
    const fps = number(format.fps);
    const label = fps >= 50 && !/(?:P|K)\d/i.test(resolution) ? resolution + fps : resolution;
    const name = {av01: "AV1", vp09: "VP9", vp9: "VP9", avc1: "AVC", hev1: "HEVC", hvc1: "HEVC"}[codec];
    return [label, name].filter(Boolean).join(" ");
  }

  function extractYouTube() {
    const page = new URL(location.href);
    const videoId = page.searchParams.get("v") || page.pathname.match(/^\/(?:shorts|embed|live)\/([^/]+)/)?.[1];
    let player;
    try {
      player = document.querySelector("#movie_player")?.getPlayerResponse?.();
    } catch {}
    const response = videoId && [player, window.ytInitialPlayerResponse]
      .find((candidate) => candidate?.videoDetails?.videoId === videoId && candidate.streamingData);
    const title = clean(response?.videoDetails?.title) ||
      text("h1.ytd-watch-metadata yt-formatted-string") ||
      clean(document.title.replace(/\s+-\s+YouTube\s*$/i, "")) || "YouTube";
    const media = [];
    if (!response) return {pageTitle: title, media};
    const streams = response.streamingData;
    const adaptive = streams.adaptiveFormats || [];
    const formats = [...(streams.formats || []), ...adaptive];
    const tracks = {};
    const audio = adaptive.filter((track) => track.mimeType?.startsWith("audio/") && http(track.url))
      .sort((a, b) => number(b.bitrate) - number(a.bitrate));
    for (const format of formats) {
      const mimeType = format.mimeType || "";
      const mime = mimeType.split(";")[0];
      const isAudio = mime.startsWith("audio/");
      const isVideo = mime.startsWith("video/");
      if ((!isAudio && !isVideo) || !/^\d+$/.test(format.itag)) continue;
      const needsMux = isVideo && adaptive.includes(format);
      const qualityLabel = youtubeQuality(format, mimeType);
      tracks[format.itag] = {
        qualityLabel, contentLength: number(format.contentLength), mimeType, isAudio, isVideo,
        bitrate: number(format.bitrate), fps: number(format.fps), height: number(format.height), needsMux
      };
      const url = http(format.url);
      if (!url) continue;
      const preferred = mime === "video/webm" ? [251, 140] : [140];
      const paired = needsMux && (preferred.map((itag) => audio.find((track) => track.itag === itag))
        .find(Boolean) || audio[0]);
      const ext = mime.endsWith("/webm") ? "webm" : isAudio ? "m4a" : "mp4";
      media.push(item(url, title, ext, mime, qualityLabel, {
        itag: String(format.itag), video_id: videoId, height: number(format.height), fps: number(format.fps),
        needs_mux: needsMux, bitrate: number(format.bitrate), size: number(format.contentLength),
        audio_url: paired ? http(paired.url) : undefined
      }));
    }
    return {pageTitle: title, media, youtubeMeta: {videoId, title, tracks}};
  }

  const captions = {
    douyin: [douyinCaption, douyinActiveCard + ', [data-e2e="feed-video"]'],
    tiktok: ['[data-e2e="video-desc"], [data-e2e="browse-video-desc"]', 'article, [data-e2e="recommend-list-item-container"]'],
    xiaohongshu: ['#detail-title, #detail-desc, .title', '.note-container, .note-detail, .note-item'],
    weibo: ['[node-type="feed_list_content"], [class*="detail_wbtext"], [class*="Feed_body"]',
      'article, [action-type="feed_list_item"], [class*="Feed_wrap"]'],
    x: ['[data-testid="tweetText"]', "article"]
  };

  function socialVideo() {
    let active;
    let best = 0;
    for (const video of document.querySelectorAll("video")) {
      const {left, right, top, bottom} = video.getBoundingClientRect();
      const width = Math.min(innerWidth, right) - Math.max(0, left);
      const height = Math.min(innerHeight, bottom) - Math.max(0, top);
      if (width <= 0 || height <= 0) continue;
      const score = width * height + (video.paused ? 0 : innerWidth * innerHeight);
      if (score > best) {
        active = video;
        best = score;
      }
    }
    return active;
  }

  function extractSocial(activeCard) {
    const [selector, card] = captions[site];
    const active = activeCard ? activeCard.querySelector("video") : socialVideo();
    const scope = activeCard || active?.closest(card);
    let title = (scope && text(selector, scope)) ||
      (site === "douyin" && text('[data-e2e="feed-active-video"] [data-e2e="video-desc"]')) ||
      (site === "xiaohongshu" && text("#detail-title"));
    for (let root = active?.parentElement, depth = 0; !title && root && depth < 5; root = root.parentElement, depth++) {
      title = text(selector, root);
    }
    if (!activeCard) title ||= text(selector);
    if (!title) return {pageTitle: "", media: []};
    const media = [];
    const sources = active ? [active, ...active.querySelectorAll("source[src]")] : [];
    for (const source of sources) {
      const url = http(source.currentSrc || source.src);
      if (!url || media.some((entry) => entry.url === url)) continue;
      if (site === "douyin" && douyinAudio({}, url)) continue;
      const path = new URL(url).pathname;
      const ext = path.match(/\.(mp4|webm|m3u8|mpd|flv)$/i)?.[1].toLowerCase() ||
        {"application/x-mpegurl": "m3u8", "application/vnd.apple.mpegurl": "m3u8",
          "application/dash+xml": "mpd", "video/webm": "webm"}[source.type?.toLowerCase()] || "mp4";
      const mime = source.type || ({m3u8: "application/vnd.apple.mpegurl", mpd: "application/dash+xml",
        flv: "video/x-flv"}[ext] || "video/" + ext);
      const height = number(active.videoHeight);
      media.push(item(url, title, ext, mime, height ? height + "P" : "", {height}));
    }
    return {pageTitle: title, media};
  }

  function emit(force = false) {
    updateRoute();
    const result = site === "bilibili" ? extractBilibili() :
      site === "youtube" ? extractYouTube() : site === "douyin" ? extractDouyin() : extractSocial();
    const message = {source: "NOVA_IDM_PAGE", type: "PAGE_MEDIA", pageUrl: location.href, site, ...result};
    const signature = JSON.stringify(message);
    if (force || signature !== lastReport) {
      lastReport = signature;
      window.postMessage(message, "*");
    }
  }

  function schedule() {
    if (timer) return;
    timer = setTimeout(() => {
      timer = undefined;
      emit();
    }, 160);
  }

  function refresh() {
    emit(true);
    for (const retry of retries) clearTimeout(retry);
    retries = [250, 1000, 3000].map((delay) => setTimeout(emit, delay));
  }

  window.addEventListener("message", (event) => {
    if (event.source === window && event.origin === location.origin &&
        event.data?.source === "NOVA_IDM_CONTENT" && event.data.type === "REQUEST_PAGE_MEDIA") refresh();
  });
  if (site === "bilibili") tapJson(playurl, captureBilibili);
  if (site === "douyin") tapJson(douyinApi, (_url, _route, body) => {
    cacheDouyinData(body);
    emit();
  });
  if (site === "youtube") document.addEventListener("yt-navigate-finish", refresh);
  window.navigation?.addEventListener("currententrychange", refresh);
  window.addEventListener("popstate", refresh);
  document.addEventListener("DOMContentLoaded", refresh, {once: true});
  document.addEventListener("loadedmetadata", schedule, true);
  if (captions[site]) {
    document.addEventListener("play", schedule, true);
    window.addEventListener("scroll", schedule, {capture: true, passive: true});
    const [selector] = captions[site];
    new MutationObserver((records) => {
      if (records.some((record) => {
        const target = record.target instanceof Element ? record.target : record.target.parentElement;
        if (site === "douyin" && (record.type === "attributes" || target?.closest(douyinActiveCard))) return true;
        return target?.closest(selector) || [...record.addedNodes].some((node) =>
          node instanceof Element && (node.matches(selector) || node.querySelector(selector)));
      })) schedule();
    }).observe(document, {childList: true, characterData: true, subtree: true,
      ...(site === "douyin" ? {attributeFilter: ["data-e2e", "data-e2e-vid"]} : {})});
  }
})();
