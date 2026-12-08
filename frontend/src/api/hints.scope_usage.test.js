import test from "node:test";
import assert from "node:assert/strict";
import { runHints } from "./hints.js";

// Fix #100: out-of-scope (Fix #99) and required-arg usage (Fix #34) hints.

test("[ERROR] Kapsam dışı (library) log line -> scope", () => {
  const msg = "Kapsam dışı (library): bu proje doğrudan çalıştırılabilir bir uygulama sunmuyor.";
  assert.deepEqual(runHints(null, { logs: [`[ERROR] ${msg}`] }), [{ kind: "scope", text: msg }]);
});

test("runState.error Kapsam dışı (desktop) -> scope", () => {
  const msg = "Kapsam dışı (desktop): masaüstü GUI uygulaması tarayıcıda sunulamaz.";
  assert.deepEqual(runHints(null, { error: msg }), [{ kind: "scope", text: msg }]);
});

test("[ERROR] Kapsam dışı: log line -> scope", () => {
  const msg = "Kapsam dışı: bu depo otomatik çalıştırma için uygun değil.";
  assert.deepEqual(runHints(null, { logs: [`[ERROR] ${msg}`] }), [{ kind: "scope", text: msg }]);
});

test("[HINT] Uygulama zorunlu bir argüman bekliyor -> usage", () => {
  const msg = "Uygulama zorunlu bir argüman bekliyor (ör. --config); komut satırından parametre verin.";
  assert.deepEqual(runHints(null, { logs: [`[HINT] ${msg}`] }), [{ kind: "usage", text: msg }]);
});

test("same Kapsam dışı message in logs and error -> single entry (dedup)", () => {
  const msg = "Kapsam dışı (library): çalıştırılabilir giriş noktası yok.";
  const hints = runHints(null, {
    error: msg,
    logs: [`[ERROR] ${msg}`, `[ERROR] Critical Error: ${msg}`]
  });
  assert.deepEqual(hints, [{ kind: "scope", text: msg }]);
});

test("301-char scope and usage messages are clipped to 300", () => {
  const scopeMsg = "Kapsam dışı: " + "x".repeat(288);
  assert.equal(scopeMsg.length, 301);
  const scopeHints = runHints(null, { error: scopeMsg });
  assert.equal(scopeHints.length, 1);
  assert.equal(scopeHints[0].kind, "scope");
  assert.equal(scopeHints[0].text.length, 300);
  assert.equal(scopeHints[0].text, scopeMsg.slice(0, 300));

  const usageMsg = "Uygulama zorunlu bir argüman bekliyor " + "y".repeat(263);
  assert.equal(usageMsg.length, 301);
  const usageHints = runHints(null, { logs: [`[HINT] ${usageMsg}`] });
  assert.equal(usageHints.length, 1);
  assert.equal(usageHints[0].kind, "usage");
  assert.equal(usageHints[0].text.length, 300);
  assert.equal(usageHints[0].text, usageMsg.slice(0, 300));
});

test("Kapsam dışı in the middle of a sentence produces no hint", () => {
  const hints = runHints(null, {
    error: "Hata: bu depo Kapsam dışı (library) olarak işaretlenmedi",
    logs: [
      "[INFO] Satır ortasında Kapsam dışı: görünürse yoksay",
      "[WARN] Uygulama zorunlu bir argüman bekliyor değil, başka bir uyarı"
    ]
  });
  assert.deepEqual(hints, []);
});

test("existing oom, env, security, and init kinds remain intact", () => {
  const analysis = { notes: ["README init adımı: make init"] };
  const hints = runHints(analysis, {
    logs: [
      "[HINT] Ortamsal (bellek): bellek bitti",
      "[HINT] Ortamsal (disk): yer yok",
      "[ERROR] Güvenlik: komut engellendi.",
      "[ERROR] Kapsam dışı (library): kütüphane",
      "[HINT] Uygulama zorunlu bir argüman bekliyor."
    ]
  });
  assert.deepEqual(
    hints.map((h) => h.kind),
    ["init", "oom", "env", "security", "scope", "usage"]
  );
});
