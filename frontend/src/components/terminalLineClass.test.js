import test from "node:test";
import assert from "node:assert/strict";
import { getTerminalLineClass } from "./terminalLineClass.js";

test("classifies [HINT] as line-hint", () => {
  assert.equal(getTerminalLineClass("[HINT] Ortamsal (disk): C: disk low"), "line-hint");
});

test("classifies error markers ([ERROR], [Hata], Critical Error, Failed, ❌) as line-error", () => {
  assert.equal(getTerminalLineClass("[ERROR] Build crashed"), "line-error");
  assert.equal(getTerminalLineClass("[Hata] Baglanti kurulamadi"), "line-error");
  assert.equal(getTerminalLineClass("Critical Error: port in use"), "line-error");
  assert.equal(getTerminalLineClass("Failed to start container"), "line-error");
  assert.equal(getTerminalLineClass("❌ Healthcheck timed out"), "line-error");
});

test("gives [ERROR] priority over live at (line-success)", () => {
  assert.equal(getTerminalLineClass("[ERROR] App failed while live at http://localhost:3000"), "line-error");
});

test("gives Critical Error priority over [INFO] (line-info)", () => {
  assert.equal(getTerminalLineClass("[INFO] Critical Error: process exited 1"), "line-error");
});

test("gives [WARN] priority over [OK] (line-success)", () => {
  assert.equal(getTerminalLineClass("[WARN] Healthcheck [OK] but slow"), "line-warning");
});

test("gives [HINT] priority over [ERROR]", () => {
  assert.equal(getTerminalLineClass("[HINT] [ERROR] Out of memory, close other apps"), "line-hint");
});

test("classifies warning markers ([WARN], [RETRY], WARNING, ⚠️) as line-warning", () => {
  assert.equal(getTerminalLineClass("[WARN] Missing .env"), "line-warning");
  assert.equal(getTerminalLineClass("[RETRY] Attempt 2/3"), "line-warning");
  assert.equal(getTerminalLineClass("WARNING: deprecated flag"), "line-warning");
  assert.equal(getTerminalLineClass("⚠️ Port already bound"), "line-warning");
});

test("classifies success markers ([SUCCESS], [OK], live at, Success, ✅) as line-success", () => {
  assert.equal(getTerminalLineClass("[SUCCESS] Application started"), "line-success");
  assert.equal(getTerminalLineClass("[OK] Dependencies installed"), "line-success");
  assert.equal(getTerminalLineClass("Server live at http://127.0.0.1:8000"), "line-success");
  assert.equal(getTerminalLineClass("Success: build complete"), "line-success");
  assert.equal(getTerminalLineClass("✅ Ready"), "line-success");
});

test("classifies --> Step, '$ ' prefix, and [INFO] as line-info", () => {
  assert.equal(getTerminalLineClass("--> Step 1: Detecting stack"), "line-info");
  assert.equal(getTerminalLineClass("$ npm run dev"), "line-info");
  assert.equal(getTerminalLineClass("[INFO] Cloning repository"), "line-info");
});

test("does not match '$ ' when not at start of line", () => {
  assert.equal(getTerminalLineClass("echo $ HOME"), "");
});

test("returns empty string for plain log lines", () => {
  assert.equal(getTerminalLineClass("Listening on port 3000"), "");
});

test("returns empty string for null, undefined, and empty string without throwing", () => {
  assert.equal(getTerminalLineClass(null), "");
  assert.equal(getTerminalLineClass(undefined), "");
  assert.equal(getTerminalLineClass(""), "");
});

test("returns empty string for non-string values (number, object, array, boolean)", () => {
  assert.equal(getTerminalLineClass(123), "");
  assert.equal(getTerminalLineClass({}), "");
  assert.equal(getTerminalLineClass(["[ERROR]"]), "");
  assert.equal(getTerminalLineClass(true), "");
});

test("gives warning priority over info markers", () => {
  assert.equal(getTerminalLineClass("[INFO] WARNING: fallback mode"), "line-warning");
  assert.equal(getTerminalLineClass("$ npm run dev [RETRY]"), "line-warning");
});
