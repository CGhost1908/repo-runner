import test from "node:test";
import assert from "node:assert/strict";
import {
  OUT_OF_SCOPE,
  ROLE_STYLES,
  isDesktopFramework,
  isDesktopRun,
  isOutOfScopeFramework,
  outOfScopeMessage,
  syncPortInCommand
} from "./shared.js";

test("ROLE_STYLES defines backend, frontend, and worker metadata", () => {
  assert.deepEqual(Object.keys(ROLE_STYLES).sort(), ["backend", "frontend", "worker"]);
  for (const role of Object.values(ROLE_STYLES)) {
    assert.equal(typeof role.label, "string");
    assert.ok(role.label.length > 0);
    assert.ok(role.color.startsWith("#"));
    assert.ok(role.bg.startsWith("rgba("));
    assert.ok(role.border.startsWith("rgba("));
  }
});

test("syncPortInCommand updates --port= and --port flags", () => {
  assert.equal(syncPortInCommand("uvicorn main:app --port=8000", 9001), "uvicorn main:app --port=9001");
  assert.equal(syncPortInCommand("uvicorn main:app --port 8000 --reload", "9002"), "uvicorn main:app --port 9002 --reload");
});

test("syncPortInCommand updates --server.port, -p, PORT=, and http.server", () => {
  assert.equal(
    syncPortInCommand("streamlit run app.py --server.port=8501", 8600),
    "streamlit run app.py --server.port=8600"
  );
  assert.equal(
    syncPortInCommand("streamlit run app.py --server.port 8501", 8601),
    "streamlit run app.py --server.port 8601"
  );
  assert.equal(
    syncPortInCommand("PORT=3000 node server.js -p 3000", 4000),
    "PORT=4000 node server.js -p 4000"
  );
  assert.equal(
    syncPortInCommand("python -m http.server 8000", 8181),
    "python -m http.server 8181"
  );
});

test("syncPortInCommand updates 0.0.0.0, 127.0.0.1, and localhost host:port pairs", () => {
  const cmd = "gunicorn -b 0.0.0.0:5000 --proxy 127.0.0.1:5000 --origin http://localhost:5000 app:app";
  assert.equal(
    syncPortInCommand(cmd, 7777),
    "gunicorn -b 0.0.0.0:7777 --proxy 127.0.0.1:7777 --origin http://localhost:7777 app:app"
  );
});

test("syncPortInCommand does not alter unrelated flags or prefixed env vars", () => {
  const cmd = "MY_PORT=3000 echo 'Sunucu başlatıldı: Türkçe karakterler ğüşiöç'";
  assert.equal(syncPortInCommand(cmd, 8080), cmd);
});

test("syncPortInCommand handles falsy cmdStr and trims whitespace around port", () => {
  assert.equal(syncPortInCommand("", 8080), "");
  assert.equal(syncPortInCommand(null, 8080), null);
  assert.equal(syncPortInCommand(undefined, 8080), undefined);
  assert.equal(syncPortInCommand("node app.js --port 3000", "  5173  "), "node app.js --port 5173");
});

test("syncPortInCommand handles null or undefined newPortRaw without throwing", () => {
  assert.equal(syncPortInCommand("node app.js --port=3000", null), "node app.js --port=");
  assert.equal(syncPortInCommand("node app.js --port 3000", undefined), "node app.js --port ");
});

const OUT_OF_SCOPE_FRAMEWORKS = ["gae_platform", "library", "cli", "browser_extension"];
const IN_SCOPE_FRAMEWORKS = ["fastapi", "flask", "django", "vite", "node", "dotnet", "go_docker", "rust_docker", "desktop"];

test("OUT_OF_SCOPE defines all backend out-of-scope framework keys", () => {
  for (const fw of OUT_OF_SCOPE_FRAMEWORKS) {
    assert.ok(Object.prototype.hasOwnProperty.call(OUT_OF_SCOPE, fw), `${fw} missing from OUT_OF_SCOPE`);
  }
});

test("isOutOfScopeFramework returns true for every out-of-scope framework", () => {
  for (const fw of OUT_OF_SCOPE_FRAMEWORKS) {
    assert.equal(isOutOfScopeFramework(fw), true, `expected ${fw} to be out of scope`);
  }
});

test("outOfScopeMessage returns a non-empty message for every out-of-scope framework", () => {
  for (const fw of OUT_OF_SCOPE_FRAMEWORKS) {
    const msg = outOfScopeMessage(fw);
    assert.equal(typeof msg, "string");
    assert.ok(msg.trim().length > 0, `expected non-empty message for ${fw}`);
  }
});

test("isDesktopFramework and isDesktopRun detect desktop mode from blueprint or status metadata", () => {
  assert.equal(isDesktopFramework("desktop"), true);
  assert.equal(isDesktopFramework("  DESKTOP "), true);
  assert.equal(isDesktopFramework("fastapi"), false);
  assert.equal(isDesktopRun({ framework: "desktop" }, null), true);
  assert.equal(isDesktopRun(null, { is_desktop: true }), true);
  assert.equal(isDesktopRun(null, { framework: "desktop" }), true);
  assert.equal(isDesktopRun({ framework: "vite" }, { is_desktop: false }), false);
});

test("isOutOfScopeFramework and outOfScopeMessage reject in-scope app frameworks", () => {
  for (const fw of IN_SCOPE_FRAMEWORKS) {
    assert.equal(isOutOfScopeFramework(fw), false, `expected ${fw} to be in scope`);
    assert.equal(outOfScopeMessage(fw), "");
  }
});

test("isOutOfScopeFramework and outOfScopeMessage are case-insensitive and trim whitespace", () => {
  assert.equal(isOutOfScopeFramework("CLI"), true);
  assert.equal(isOutOfScopeFramework("  cli  "), true);
  assert.equal(isOutOfScopeFramework("Browser_Extension"), true);
  assert.equal(outOfScopeMessage("CLI"), OUT_OF_SCOPE.cli);
  assert.equal(outOfScopeMessage("  GAE_PLATFORM "), OUT_OF_SCOPE.gae_platform);
});

test("isOutOfScopeFramework and outOfScopeMessage safely handle null, undefined, empty, and non-string inputs", () => {
  for (const bad of [null, undefined, "", "   ", 123, {}, []]) {
    assert.equal(isOutOfScopeFramework(bad), false);
    assert.equal(outOfScopeMessage(bad), "");
  }
});

test("isOutOfScopeFramework and outOfScopeMessage ignore Object.prototype property names", () => {
  for (const protoKey of ["toString", "constructor", "hasOwnProperty", "__proto__"]) {
    assert.equal(isOutOfScopeFramework(protoKey), false);
    assert.equal(outOfScopeMessage(protoKey), "");
  }
});
