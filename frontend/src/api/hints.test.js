import test from "node:test";
import assert from "node:assert/strict";
import { runHints } from "./hints.js";

test("picks README init note from detected_files", () => {
  const analysis = {
    detected_files: ["Cargo.toml", "README init adımı: frugalos create --id a (elle çalıştırılmalı olabilir)"]
  };
  const hints = runHints(analysis, null);
  assert.deepEqual(hints, [
    { kind: "init", text: "README init adımı: frugalos create --id a (elle çalıştırılmalı olabilir)" }
  ]);
});

test("picks OOM message from runState error or logs", () => {
  const msg = "Ortamsal (bellek): süreç belleği tükendiği için durdu (exit 137).";
  assert.deepEqual(runHints(null, { error: msg }), [{ kind: "oom", text: msg }]);
  assert.deepEqual(runHints(null, { logs: [`[HINT] ${msg}`] }), [{ kind: "oom", text: msg }]);
});

test("picks Güvenlik message from runState error or logs", () => {
  const msg = "Güvenlik: .cmd kabuğuna giden argümanda izin verilmeyen karakter (&). Komut çalıştırılmadı.";
  assert.deepEqual(runHints(null, { error: msg }), [{ kind: "security", text: msg }]);
  assert.deepEqual(runHints(null, { logs: [`[ERROR] Critical Error: ${msg}`] }), [
    { kind: "security", text: msg }
  ]);
});

test("ignores unrelated notes, statuses, and logs", () => {
  const analysis = { detected_files: ["package.json", "Dockerfile"], notes: ["Random note"] };
  const runState = { status: "running", error: "Port 8000 in use", logs: ["[INFO] Started", "[ERROR] Failed"] };
  assert.deepEqual(runHints(analysis, runState), []);
});

test("drops duplicate hints", () => {
  const initNote = "README init adımı: app init (elle çalıştırılmalı olabilir)";
  const oomMsg = "Ortamsal (bellek): süreç belleği tükendiği için durdu (MemoryError).";
  const hints = runHints(
    { detected_files: [initNote], notes: [initNote] },
    { error: oomMsg, logs: [`[HINT] ${oomMsg}`] }
  );
  assert.equal(hints.length, 2);
  assert.deepEqual(hints, [
    { kind: "init", text: initNote },
    { kind: "oom", text: oomMsg }
  ]);
});

test("returns empty array for null or empty inputs", () => {
  assert.deepEqual(runHints(null, null), []);
  assert.deepEqual(runHints(undefined, undefined), []);
  assert.deepEqual(runHints({}, {}), []);
  assert.deepEqual(runHints({ detected_files: [] }, { logs: [] }), []);
});

test("truncates long hint text to at most 300 characters", () => {
  const longOom = "Ortamsal (bellek): " + "x".repeat(400);
  const hints = runHints(null, { error: longOom });
  assert.equal(hints.length, 1);
  assert.equal(hints[0].text.length, 300);
  assert.ok(hints[0].text.startsWith("Ortamsal (bellek):"));
});
