const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const appJsPath = path.resolve(__dirname, "../../static/app.js");
const src = fs.readFileSync(appJsPath, "utf8");
const endMarker = "function formatTime(seconds)";
const header = src.slice(0, src.indexOf(endMarker));

const sandbox = {
  document: {
    querySelector: () => ({
      addEventListener: () => {},
      classList: { toggle: () => {}, add: () => {}, remove: () => {}, contains: () => false },
    }),
  },
  Set,
  Number,
  Boolean,
  String,
  Math,
  Array,
};
vm.createContext(sandbox);
vm.runInContext(
  header +
    `
globalThis.__api = {
  createClip,
  clipDisplayName,
  sortClipsIfDefault,
  reorderClipsList,
  resolveClipsToExport,
  isClipLockedForExport,
  serializeMarkingsState,
  hydrateMarkingsState,
  resolveUpdateBannerState,
  setCustomOrder: (v) => { hasCustomClipOrder = v; },
  getCustomOrder: () => hasCustomClipOrder,
};
`,
  sandbox,
);

const api = sandbox.__api;

// 1. Rename & display name without changing order
const c1 = api.createClip({ start: 10, end: 20 });
const c2 = api.createClip({ start: 30, end: 40, name: "  7 metros - Fulano  " });
const c3 = api.createClip({ start: 50, end: 60, name: "   " });
assert.notStrictEqual(c1.id, c2.id);
assert.strictEqual(api.clipDisplayName(c1, 0), "Lance 01");
assert.strictEqual(api.clipDisplayName(c2, 1), "7 metros - Fulano");
assert.strictEqual(api.clipDisplayName(c3, 2), "Lance 03");

const norm = (x) => JSON.parse(JSON.stringify(x));

// 2. Default chronological sort BEFORE manual reorder
let list = [c3, c1, c2];
api.setCustomOrder(false);
api.sortClipsIfDefault(list);
assert.deepStrictEqual(norm(list.map((c) => c.id)), [c1.id, c2.id, c3.id]);

// 3. Reorder moves c3 to front & locks custom order against sortClipsIfDefault
assert.strictEqual(api.reorderClipsList(list, 2, 0), true);
api.setCustomOrder(true);
assert.deepStrictEqual(norm(list.map((c) => c.id)), [c3.id, c1.id, c2.id]);
const c4 = api.createClip({ start: 5, end: 9 });
list.push(c4);
api.sortClipsIfDefault(list);
assert.deepStrictEqual(norm(list.map((c) => c.id)), [c3.id, c1.id, c2.id, c4.id]);

// 4. Separate export selection preserves current custom order
const selected = new Set([c2.id, c3.id]);
const chosen = api.resolveClipsToExport(list, true, selected);
assert.deepStrictEqual(norm(chosen.map((c) => c.id)), [c3.id, c2.id]);
const allChosen = api.resolveClipsToExport(list, false, selected);
assert.deepStrictEqual(norm(allChosen.map((c) => c.id)), [c3.id, c1.id, c2.id, c4.id]);

// 5. Selective export lock only locks clips being exported
const lockedSet = new Set(chosen.map((c) => c.id));
assert.strictEqual(api.isClipLockedForExport(c3, lockedSet), true);
assert.strictEqual(api.isClipLockedForExport(c2, lockedSet), true);
assert.strictEqual(api.isClipLockedForExport(c1, lockedSet), false);
assert.strictEqual(api.isClipLockedForExport(c4, lockedSet), false);

// 6. Markings persistence serialization & hydration (custom name, custom order, periods)
const payloadCustom = api.serializeMarkingsState(
  [
    { start: 90.5, end: 105.25, auto: false, name: "  7 metros - Fulano  " },
    { start: 12, end: 20, auto: true, name: "" },
    { start: 50, end: 40, auto: false, name: "invalido" },
  ],
  true,
  [
    { start: 1800, end: 3600 },
    { start: 100, end: 1700 },
  ],
  "Londrina x Pato.mp4",
);
assert.strictEqual(payloadCustom.has_custom_order, true);
assert.strictEqual(payloadCustom.video_name, "Londrina x Pato.mp4");
assert.deepStrictEqual(norm(payloadCustom.clips), [
  { start: 90.5, end: 105.25, auto: false, name: "7 metros - Fulano" },
  { start: 12, end: 20, auto: true, name: null },
]);
assert.deepStrictEqual(norm(payloadCustom.analysis_periods), [
  { start: 100, end: 1700 },
  { start: 1800, end: 3600 },
]);

const restoredCustom = api.hydrateMarkingsState(payloadCustom);
assert.strictEqual(restoredCustom.hasCustomClipOrder, true);
assert.deepStrictEqual(
  norm(restoredCustom.clips.map((c) => ({ start: c.start, end: c.end, auto: c.auto, name: c.name }))),
  [
    { start: 90.5, end: 105.25, auto: false, name: "7 metros - Fulano" },
    { start: 12, end: 20, auto: true, name: null },
  ],
);
assert.deepStrictEqual(norm(restoredCustom.analysisPeriods), [
  { start: 100, end: 1700 },
  { start: 1800, end: 3600 },
]);

// Default order sorts chronologically when has_custom_order is false
const restoredDefault = api.hydrateMarkingsState({
  has_custom_order: false,
  clips: [
    { start: 80, end: 90, auto: false, name: "Segundo" },
    { start: 10, end: 20, auto: false, name: "Primeiro" },
  ],
  analysis_periods: [],
});
assert.strictEqual(restoredDefault.hasCustomClipOrder, false);
assert.deepStrictEqual(
  norm(restoredDefault.clips.map((c) => c.name)),
  ["Primeiro", "Segundo"],
);

// Empty clips resets has_custom_order to false
const payloadEmpty = api.serializeMarkingsState([], true, []);
assert.strictEqual(payloadEmpty.has_custom_order, false);
const restoredEmpty = api.hydrateMarkingsState(null);
assert.deepStrictEqual(norm(restoredEmpty), {
  clips: [],
  hasCustomClipOrder: false,
  analysisPeriods: [],
});

// 7. Update banner state: atualizado / nova versão / offline / dispensado / URL segura
const upToDate = api.resolveUpdateBannerState({
  checked: true,
  update_available: false,
  current_version: "1.2.0",
  latest_version: "1.2.0",
});
assert.strictEqual(upToDate.visible, false);

const offline = api.resolveUpdateBannerState({
  checked: false,
  status: "offline",
  update_available: false,
  current_version: "1.2.0",
  latest_version: null,
});
assert.strictEqual(offline.visible, false);

const newRelease = api.resolveUpdateBannerState({
  checked: true,
  status: "ok",
  update_available: true,
  current_version: "1.2.0",
  latest_version: "1.3.0",
  download_url:
    "https://github.com/mateusfb1103/handcut/releases/download/v1.3.0/Handcut-Setup.exe",
});
assert.strictEqual(newRelease.visible, true);
assert.strictEqual(newRelease.version, "1.3.0");
assert.ok(newRelease.message.includes("v1.3.0"));
assert.ok(newRelease.message.includes("v1.2.0"));
assert.strictEqual(
  newRelease.href,
  "https://github.com/mateusfb1103/handcut/releases/download/v1.3.0/Handcut-Setup.exe",
);

// Dispensar na sessão oculta a mesma versão, mas exibe se sair versão ainda mais nova
const dismissedSame = api.resolveUpdateBannerState(
  {
    checked: true,
    update_available: true,
    current_version: "1.2.0",
    latest_version: "1.3.0",
  },
  "1.3.0",
);
assert.strictEqual(dismissedSame.visible, false);
const newerThanDismissed = api.resolveUpdateBannerState(
  {
    checked: true,
    update_available: true,
    current_version: "1.2.0",
    latest_version: "1.4.0",
  },
  "1.3.0",
);
assert.strictEqual(newerThanDismissed.visible, true);

// URL externa inesperada cai no fallback seguro do repositório oficial
const unsafeUrl = api.resolveUpdateBannerState({
  checked: true,
  update_available: true,
  current_version: "1.2.0",
  latest_version: "1.3.0",
  download_url: "https://evil.example/Handcut-Setup.exe",
});
assert.strictEqual(
  unsafeUrl.href,
  "https://github.com/mateusfb1103/handcut/releases/latest",
);

console.log("JS_CLIP_FEATURES_TESTS_OK");
