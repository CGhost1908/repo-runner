import test from "node:test";
import assert from "node:assert/strict";
import { runHints } from "./hints.js";

// Fix #85: environmental (Ortamsal) messages from Fix #63/#64/#83/#84 surface as kind "env".

test("[HINT] Ortamsal (disk) log line -> env", () => {
  const msg = "Ortamsal (disk): disk alanı yetersiz (No space left on device); yer açıp tekrar deneyin.";
  assert.deepEqual(runHints(null, { logs: [`[HINT] ${msg}`] }), [{ kind: "env", text: msg }]);
});

test("[ERROR] Critical Error: Ortamsal: disk clone message -> env", () => {
  const msg = "Ortamsal: disk alanı yetersiz (No space left on device); yer açın.";
  assert.deepEqual(runHints(null, { logs: [`[ERROR] Critical Error: ${msg}`] }), [{ kind: "env", text: msg }]);
});

test("[ERROR] Ortamsal: Docker missing -> env", () => {
  const msg = "Ortamsal: Docker bulunamadı (docker komutu PATH'te yok); Docker Desktop kurulu olmalı.";
  assert.deepEqual(runHints(null, { logs: [`[ERROR] ${msg}`] }), [{ kind: "env", text: msg }]);
});

test("clone lock message in runState.error -> env", () => {
  const msg = "Ortamsal: aynı repo için başka bir klonlama sürüyor (C:/x/repo, 120 sn)";
  assert.deepEqual(runHints(null, { error: msg }), [{ kind: "env", text: msg }]);
});

test("Ortamsal (bellek) stays oom, not env", () => {
  const msg = "Ortamsal (bellek): süreç belleği tükendiği için durdu (exit 137).";
  assert.deepEqual(runHints(null, { logs: [`[HINT] ${msg}`] }), [{ kind: "oom", text: msg }]);
  assert.deepEqual(runHints(null, { error: msg }), [{ kind: "oom", text: msg }]);
});

test("Güvenlik: stays security", () => {
  const msg = "Güvenlik: komut engellendi.";
  assert.deepEqual(runHints(null, { logs: [`[ERROR] ${msg}`] }), [{ kind: "security", text: msg }]);
});

test("same disk message in log and error -> single entry", () => {
  const msg = "Ortamsal: disk alanı yetersiz (No space left on device).";
  const hints = runHints(null, { error: msg, logs: [`[ERROR] Critical Error: ${msg}`, `[ERROR] ${msg}`] });
  assert.deepEqual(hints, [{ kind: "env", text: msg }]);
});

test("non-Ortamsal-prefixed text -> no hint", () => {
  const hints = runHints(null, {
    status: "failed",
    error: "Klonlama başarısız; Ortamsal: değil, ağ hatası",
    logs: ["[INFO] Ortamsal olmayan satır", "OrtamsalX: önek değil", "ortamsal: küçük harf", "[WARN] Ortamsal (disk) değil"]
  });
  assert.deepEqual(hints, []);
});

test("301-char env message is clipped to 300", () => {
  const msg = "Ortamsal: " + "x".repeat(291);
  assert.equal(msg.length, 301);
  const hints = runHints(null, { error: msg });
  assert.equal(hints.length, 1);
  assert.equal(hints[0].kind, "env");
  assert.equal(hints[0].text.length, 300);
  assert.equal(hints[0].text, msg.slice(0, 300));
});

test("env and oom coexist in log order with init from analysis", () => {
  const analysis = { notes: ["README init adımı: make init"] };
  const hints = runHints(analysis, {
    logs: ["[HINT] Ortamsal (disk): yer yok", "[HINT] Ortamsal (bellek): bellek bitti"]
  });
  assert.deepEqual(hints.map((h) => h.kind), ["init", "env", "oom"]);
});
