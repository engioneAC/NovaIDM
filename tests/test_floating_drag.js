const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

class MockClassList {
  constructor() { this.set = new Set(); }
  add(c) { this.set.add(c); }
  remove(c) { this.set.delete(c); }
  toggle(c, force) {
    if (force === undefined) return this.set.has(c) ? (this.set.delete(c), false) : (this.set.add(c), true);
    if (force) this.set.add(c); else this.set.delete(c);
    return !!force;
  }
  contains(c) { return this.set.has(c); }
}

class MockElement {
  constructor(tag, className = "") {
    this.tagName = tag.toUpperCase();
    this.className = className;
    this.classList = new MockClassList();
    if (className) className.split(/\s+/).forEach((c) => this.classList.add(c));
    this.hidden = false;
    this.style = { left: "16px", top: "16px" };
    this.attributes = new Map();
    this.listeners = new Map();
    this.children = [];
    this.textContent = "";
    this.dataset = {};
    this.disabled = false;
    this.capturedPointers = new Set();
    this.captureCalls = 0;
    this._width = 240;
    this._height = 38;
  }
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.get(k) ?? null; }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const arr = this.listeners.get(type);
    if (!arr) return;
    const idx = arr.indexOf(fn);
    if (idx >= 0) arr.splice(idx, 1);
  }
  dispatch(type, event = {}) {
    const evt = {
      type,
      target: this,
      preventDefault() { evt.defaultPrevented = true; },
      stopPropagation() { evt.propagationStopped = true; },
      ...event
    };
    for (const fn of (this.listeners.get(type) || []).slice()) fn(evt);
    return evt;
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  closest(sel) {
    const cls = sel.startsWith(".") ? sel.slice(1) : sel;
    return this.classList.contains(cls) ? this : null;
  }
  matches() { return false; }
  focus() {}
  setPointerCapture(id) { this.captureCalls += 1; this.capturedPointers.add(id); }
  hasPointerCapture(id) { return this.capturedPointers.has(id); }
  releasePointerCapture(id) { this.capturedPointers.delete(id); }
  get offsetWidth() { return this._width; }
  get offsetHeight() { return this._height; }
  getBoundingClientRect() {
    const left = parseFloat(this.style.left) || 0;
    const top = parseFloat(this.style.top) || 0;
    return { left, top, right: left + this._width, bottom: top + this._height, width: this._width, height: this._height };
  }
  attachShadow() {
    const shadow = {
      adoptedStyleSheets: [],
      children: [],
      append(...nodes) { this.children.push(...nodes); }
    };
    this._shadow = shadow;
    return shadow;
  }
}

const subElements = {
  ".nova-bar": new MockElement("div", "nova-bar"),
  ".nova-drag": new MockElement("span", "nova-drag"),
  ".nova-brand": new MockElement("span", "nova-brand"),
  ".nova-toggle": new MockElement("button", "nova-toggle"),
  ".nova-close": new MockElement("button", "nova-close"),
  ".nova-dropdown": new MockElement("div", "nova-dropdown"),
  ".nova-all": new MockElement("button", "nova-all"),
  ".nova-ai": new MockElement("button", "nova-ai"),
  ".nova-status": new MockElement("div", "nova-status"),
  ".nova-list": new MockElement("ul", "nova-list")
};
subElements[".nova-dropdown"].hidden = true;

let panelRef = null;
const windowListeners = new Map();
const storageData = {};
const sessionMap = new Map();
const rafQueue = [];

const videoEl = {
  isConnected: true,
  paused: false,
  videoHeight: 1080,
  currentSrc: "https://cdn.example.com/demo.mp4",
  getAttribute: () => null,
  querySelectorAll: () => [],
  getBoundingClientRect: () => ({ left: 100, top: 80, right: 900, bottom: 530, width: 800, height: 450 })
};

const sandbox = {
  URL, Map, Set, Math, Date, Number, String, Boolean, Array, Object, JSON, Promise, Error,
  Element: MockElement,
  innerWidth: 1280,
  innerHeight: 720,
  location: { href: "https://www.bilibili.com/video/BV1test", hostname: "www.bilibili.com", origin: "https://www.bilibili.com" },
  sessionStorage: {
    getItem: (k) => (sessionMap.has(k) ? sessionMap.get(k) : null),
    setItem: (k, v) => sessionMap.set(k, String(v)),
    removeItem: (k) => sessionMap.delete(k)
  },
  getComputedStyle: () => ({ visibility: "visible" }),
  CSSStyleSheet: class { replaceSync() {} },
  ResizeObserver: class { observe() {} unobserve() {} },
  MutationObserver: class { observe() {} },
  requestAnimationFrame: (cb) => { rafQueue.push(cb); return rafQueue.length; },
  setTimeout,
  clearTimeout,
  setInterval: () => 0,
  fetch: async () => ({ ok: true, text: async () => "" }),
  document: {
    baseURI: "https://www.bilibili.com/video/BV1test",
    documentElement: { append() {} },
    createElement(tag) {
      const el = new MockElement(tag);
      if (tag === "section") {
        panelRef = el;
        el.querySelector = (sel) => subElements[sel] || null;
        Object.defineProperty(el, "innerHTML", { set() {}, get: () => "" });
      }
      return el;
    },
    querySelectorAll: (sel) => (sel === "video" ? [videoEl] : []),
    addEventListener() {}
  },
  chrome: {
    runtime: {
      getURL: (p) => `chrome-extension://test/${p}`,
      sendMessage: async (msg) => {
        if (msg.type === "GET_SETTINGS") return { ok: true, data: { showFloatingBar: true } };
        if (msg.type === "GET_TAB_MEDIA") return { ok: true, data: [] };
        return { ok: true, data: {} };
      },
      onMessage: { addListener() {} }
    },
    storage: {
      local: {
        get: async (defaults) => ({ ...defaults, ...storageData }),
        set: async (obj) => Object.assign(storageData, obj)
      },
      onChanged: { addListener() {} }
    }
  },
  window: null
};
sandbox.window = sandbox;
sandbox.addEventListener = (type, fn) => {
  if (!windowListeners.has(type)) windowListeners.set(type, []);
  windowListeners.get(type).push(fn);
};
sandbox.removeEventListener = (type, fn) => {
  const arr = windowListeners.get(type);
  if (!arr) return;
  const idx = arr.indexOf(fn);
  if (idx >= 0) arr.splice(idx, 1);
};
sandbox.postMessage = () => {};

function dispatchWindow(type, event) {
  const evt = {
    type,
    preventDefault() { evt.defaultPrevented = true; },
    stopPropagation() { evt.propagationStopped = true; },
    ...event
  };
  for (const fn of (windowListeners.get(type) || []).slice()) fn(evt);
  return evt;
}

function flushRaf() {
  while (rafQueue.length) rafQueue.shift()();
}

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync("D:/IDM/ai_idm/extension/content.js", "utf8"), sandbox);

(async () => {
  await new Promise((r) => setTimeout(r, 20));
  flushRaf();

  assert.strictEqual(panelRef.hidden, false, "Floating panel should be visible when video exists");
  // Auto-docked to top-right of video (right=900-8=892, width=240 -> left=652, top=88)
  assert.strictEqual(panelRef.style.left, "652px");
  assert.strictEqual(panelRef.style.top, "88px");

  // 1. Short click on toggle must NOT call setPointerCapture and must open dropdown
  const bar = subElements[".nova-bar"];
  const toggle = subElements[".nova-toggle"];
  const dropdown = subElements[".nova-dropdown"];
  bar.dispatch("pointerdown", { isPrimary: true, pointerType: "mouse", button: 0, pointerId: 1, clientX: 700, clientY: 100, target: toggle });
  dispatchWindow("pointermove", { pointerId: 1, clientX: 701, clientY: 101 });
  dispatchWindow("pointerup", { pointerId: 1, clientX: 701, clientY: 101 });
  assert.strictEqual(bar.captureCalls, 0, "Short click must not call setPointerCapture");
  toggle.dispatch("click");
  flushRaf();
  assert.strictEqual(dropdown.hidden, false, "Short click should open dropdown");
  toggle.dispatch("click");
  flushRaf();
  assert.strictEqual(dropdown.hidden, true, "Second click should close dropdown");

  // 2. Drag past threshold from toggle button -> moves panel, clamps, suppresses accidental click
  bar.dispatch("pointerdown", { isPrimary: true, pointerType: "mouse", button: 0, pointerId: 2, clientX: 700, clientY: 100, target: toggle });
  dispatchWindow("pointermove", { pointerId: 2, clientX: 400, clientY: 320 });
  assert.strictEqual(bar.captureCalls, 1, "Drag past threshold should capture pointer");
  assert.strictEqual(panelRef.classList.contains("nova-dragging"), true);
  assert.strictEqual(panelRef.style.left, "352px");
  assert.strictEqual(panelRef.style.top, "308px");
  dispatchWindow("pointerup", { pointerId: 2, clientX: 400, clientY: 320 });
  assert.strictEqual(panelRef.classList.contains("nova-dragging"), false);

  // Immediately synthesized click on toggle after drag must be suppressed
  toggle.dispatch("click");
  assert.strictEqual(dropdown.hidden, true, "Click right after drag must not toggle dropdown");

  // Position persisted in sessionStorage and chrome.storage.local
  await new Promise((r) => setTimeout(r, 15));
  assert.deepStrictEqual(JSON.parse(sessionMap.get("novaidm_floating_pos")), { x: 352, y: 308 });
  assert.deepStrictEqual({ ...storageData.floatingBarPositions["www.bilibili.com"] }, { x: 352, y: 308 });

  // 3. Drag to bottom-right edge clamps inside viewport; opening larger dropdown clamps without overwriting customPos
  bar.dispatch("pointerdown", { isPrimary: true, pointerType: "mouse", button: 0, pointerId: 3, clientX: 360, clientY: 315, target: subElements[".nova-drag"] });
  dispatchWindow("pointermove", { pointerId: 3, clientX: 2000, clientY: 1500 });
  dispatchWindow("pointerup", { pointerId: 3, clientX: 2000, clientY: 1500 });
  // Max left = 1280 - 240 - 8 = 1032, max top = 720 - 38 - 8 = 674
  assert.strictEqual(panelRef.style.left, "1032px");
  assert.strictEqual(panelRef.style.top, "674px");

  // Simulate waiting past 250ms suppress window and opening dropdown (wider & taller)
  await new Promise((r) => setTimeout(r, 270));
  panelRef._width = 420;
  panelRef._height = 360;
  toggle.dispatch("click");
  flushRaf();
  assert.strictEqual(dropdown.hidden, false);
  assert.strictEqual(panelRef.style.left, "852px", "Expanded dropdown should clamp inside right viewport edge");
  assert.strictEqual(panelRef.style.top, "352px", "Expanded dropdown should clamp inside bottom viewport edge");

  // Closing dropdown returns pill to user's saved corner (1032, 674)
  panelRef._width = 240;
  panelRef._height = 38;
  toggle.dispatch("click");
  flushRaf();
  assert.strictEqual(panelRef.style.left, "1032px");
  assert.strictEqual(panelRef.style.top, "674px");

  // 4. Double-clicking drag handle resets back to auto-docking above active video
  subElements[".nova-drag"].dispatch("dblclick");
  flushRaf();
  assert.strictEqual(panelRef.style.left, "652px");
  assert.strictEqual(panelRef.style.top, "88px");
  assert.strictEqual(sessionMap.has("novaidm_floating_pos"), false);

  // 5. Clicking close button must not start drag
  bar.dispatch("pointerdown", { isPrimary: true, pointerType: "mouse", button: 0, pointerId: 4, clientX: 880, clientY: 100, target: subElements[".nova-close"] });
  dispatchWindow("pointermove", { pointerId: 4, clientX: 500, clientY: 400 });
  assert.strictEqual(panelRef.style.left, "652px", "Pointerdown on close button must not drag panel");

  console.log("[PASS] Floating download bar free-drag, click-suppression, viewport clamping, persistence & dblclick reset verified!");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
