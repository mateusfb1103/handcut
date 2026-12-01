const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const appJsPath = path.resolve(__dirname, "../../static/app.js");
const code = fs.readFileSync(appJsPath, "utf8");
const match = code.match(/function computeClipEditWindow\([\s\S]*?\n\}/);
assert(match, "computeClipEditWindow not found in static/app.js");

const context = { CLIP_EDIT_PAD_SECONDS: 30 };
vm.createContext(context);
vm.runInContext(match[0], context);
const fn = (...a) => JSON.parse(JSON.stringify(context.computeClipEditWindow(...a)));

// 1. No neighbors (01:30 - 02:00) -> 01:00 - 02:30 (60..150)
{
  const target = { start: 90, end: 120 };
  const res = fn([target], target, 300);
  assert.deepStrictEqual(res, { winStart: 60, winEnd: 150 });
}

// 2. Previous neighbor 01:00 - 01:12 -> 01:13 - 02:30 (73..150)
{
  const prev = { start: 60, end: 72 };
  const target = { start: 90, end: 120 };
  const res = fn([prev, target], target, 300);
  assert.deepStrictEqual(res, { winStart: 73, winEnd: 150 });
}

// 3. Next neighbor 02:24 - 02:40 -> 01:00 - 02:23 (60..143)
{
  const target = { start: 90, end: 120 };
  const next = { start: 144, end: 160 };
  const res = fn([target, next], target, 300);
  assert.deepStrictEqual(res, { winStart: 60, winEnd: 143 });
}

// 4. Both neighbors -> 01:13 - 02:23 (73..143)
{
  const prev = { start: 60, end: 72 };
  const target = { start: 90, end: 120 };
  const next = { start: 144, end: 160 };
  const res = fn([prev, target, next], target, 300);
  assert.deepStrictEqual(res, { winStart: 73, winEnd: 143 });
}

// 5. Near video boundaries (0 and duration=135)
{
  const target = { start: 10, end: 125 };
  const res = fn([target], target, 135);
  assert.deepStrictEqual(res, { winStart: 0, winEnd: 135 });
}

// 6. Immediately adjacent neighbors (< 1s gap) clamp safely to target.start/end
{
  const prev = { start: 50, end: 89.6 };
  const target = { start: 90, end: 120 };
  const next = { start: 120.4, end: 140 };
  const res = fn([prev, target, next], target, 300);
  assert.deepStrictEqual(res, { winStart: 90, winEnd: 120 });
}

console.log("All 6 computeClipEditWindow test cases passed.");
