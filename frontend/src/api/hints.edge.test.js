import test from "node:test";
import assert from "node:assert/strict";
import { runHints } from "./hints.js";

test("extracts init hint from analysis.notes and ignores non-string items", () => {
  const analysis = {
    detected_files: [null, 42, {}],
    notes: [undefined, "  README init adımı: veritabanı şemasını oluştur (ğüşiöç)  "]
  };
  assert.deepEqual(runHints(analysis, null), [
    { kind: "init", text: "README init adımı: veritabanı şemasını oluştur (ğüşiöç)" }
  ]);
});

test("extracts OOM and security hints from runState.status and [ERROR] prefix", () => {
  const oomStatus = "Ortamsal (bellek): konteyner 512 MB sınırına takıldı";
  const secLog = "[ERROR]   Güvenlik: çalışma klasörü repo dışında (../gizli)  ";
  assert.deepEqual(runHints(null, { status: oomStatus, logs: [secLog] }), [
    { kind: "oom", text: oomStatus },
    { kind: "security", text: "Güvenlik: çalışma klasörü repo dışında (../gizli)" }
  ]);
});

test("ignores non-object analysis/runState primitives and non-string log lines", () => {
  assert.deepEqual(runHints("bad", 123), []);
  assert.deepEqual(runHints([], { logs: [null, 99, { msg: "Güvenlik: yoksay" }], error: 500 }), []);
});

test("enforces exact 300-character clip boundary without cutting shorter hints", () => {
  const prefix = "Güvenlik: ";
  const exact300 = prefix + "a".repeat(300 - prefix.length);
  const over301 = prefix + "b".repeat(301 - prefix.length);
  const hints = runHints(null, { logs: [`[HINT] ${exact300}`, `[ERROR] ${over301}`] });
  assert.equal(hints.length, 2);
  assert.equal(hints[0].text.length, 300);
  assert.equal(hints[1].text.length, 300);
  assert.equal(hints[1].text, over301.slice(0, 300));
});

test("preserves order init -> oom/security and deduplicates across sources", () => {
  const initMsg = "README init adımı: ilk kurulum gerekli";
  const secMsg = "Güvenlik: izin verilmeyen karakter (&)";
  const oomMsg = "Ortamsal (bellek): bellek yetersiz";
  const hints = runHints(
    { detected_files: [initMsg], notes: [` ${initMsg} `] },
    {
      error: secMsg,
      status: oomMsg,
      logs: [`[ERROR] Critical Error: ${secMsg}`, `[HINT] ${oomMsg}`]
    }
  );
  assert.deepEqual(hints, [
    { kind: "init", text: initMsg },
    { kind: "security", text: secMsg },
    { kind: "oom", text: oomMsg }
  ]);
});
