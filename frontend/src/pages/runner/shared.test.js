import test from "node:test";
import assert from "node:assert/strict";
import { ROLE_STYLES, syncPortInCommand } from "./shared.js";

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
