const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../extension/background.js"), "utf8");
const event = {addListener() {}};
const download = {id: 1, url: "https://example.com/file.zip", state: "in_progress"};
const connection = {ok: true, serverUrl: "http://127.0.0.1:18001", token: "fresh-token"};

function fixture({wakeFails = false, postFails = false, autoWakeDesktop = true} = {}) {
  const calls = [];
  const stored = {autoWakeDesktop};
  const context = vm.createContext({
    URL, URLSearchParams, AbortSignal, navigator: {userAgent: "test"},
    fetch: async (url, options) => {
      if (url.endsWith("/api/ping")) throw new Error("Offline");
      calls.push("post");
      assert.equal(url, connection.serverUrl + "/api/downloads");
      assert.equal(options.headers["X-NovaIDM-Token"], connection.token);
      return {ok: !postFails, status: postFails ? 503 : 200, json: async () => ({})};
    },
    chrome: {
      runtime: {
        onInstalled: event, onStartup: event, onMessage: event,
        sendNativeMessage: async (host, message) => {
          calls.push("wake");
          assert.equal(host, "com.novaidm.host");
          assert.equal(message.action, "ensure_running");
          await new Promise((resolve) => setImmediate(resolve));
          if (wakeFails) throw new Error("Host unavailable");
          return connection;
        },
      },
      storage: {
        local: {
          get: async (defaults) => ({...defaults, ...stored}),
          set: async (changes) => Object.assign(stored, changes),
        },
        session: {get: async () => ({})},
      },
      downloads: {
        onCreated: event, search: async () => [download],
        pause: async () => calls.push("pause"),
        resume: async () => calls.push("resume"),
        cancel: async () => calls.push("cancel"),
        erase: async () => calls.push("erase"),
      },
      cookies: {getAll: async () => []},
      webRequest: {onBeforeRequest: event, onHeadersReceived: event},
      tabs: {onRemoved: event, onUpdated: event},
      contextMenus: {onClicked: event},
    },
  });
  vm.runInContext(source, context);
  return {intercept: () => context.intercept(download), context, calls, stored};
}

async function run() {
  const success = fixture();
  await success.intercept();
  assert.deepEqual(success.calls, ["pause", "wake", "post", "cancel", "erase"]);
  assert.equal(success.stored.serverUrl, connection.serverUrl);
  assert.equal(success.stored.token, connection.token);

  const hostFailure = fixture({wakeFails: true});
  await assert.rejects(hostFailure.intercept(), /Host unavailable/);
  assert.deepEqual(hostFailure.calls, ["pause", "wake", "resume"]);

  const bridgeFailure = fixture({postFails: true});
  await assert.rejects(bridgeFailure.intercept(), /HTTP 503/);
  assert.deepEqual(bridgeFailure.calls, ["pause", "wake", "post", "resume"]);

  const disabled = fixture({autoWakeDesktop: false});
  await disabled.intercept();
  assert.deepEqual(disabled.calls, []);

  const concurrent = fixture();
  const settings = await concurrent.context.getSettings();
  await Promise.all([
    concurrent.context.sendDownload(settings, download),
    concurrent.context.sendDownload(settings, download),
  ]);
  assert.deepEqual(concurrent.calls, ["wake", "post", "post"]);
  console.log("[PASS] Native wake deduplication, token sync and Chrome download recovery");
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
