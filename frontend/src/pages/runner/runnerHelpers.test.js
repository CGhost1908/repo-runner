import test from "node:test";
import assert from "node:assert/strict";
import {
  buildEnvVarsPayload,
  buildLogsWsUrl,
  formatRunnerError,
  getRunnerStatusBadgeMeta,
  getRunnerStepNumber,
  normalizeRunStatusState,
  nextActivePort,
  normalizeWsLogEvent,
  selectPreviewPort,
  selectPreviewUrl
} from "./runnerHelpers.js";

test("buildLogsWsUrl converts http to ws and https to wss for standard hosts", () => {
  assert.equal(
    buildLogsWsUrl("run-123", { protocol: "http:", port: "8080", host: "example.com:8080" }),
    "ws://example.com:8080/ws/logs/run-123"
  );
  assert.equal(
    buildLogsWsUrl("run-456", { protocol: "https:", port: "443", host: "runner.example.com" }),
    "wss://runner.example.com/ws/logs/run-456"
  );
});

test("buildLogsWsUrl routes dev ports 7000 and 5173 to 127.0.0.1:7001", () => {
  assert.equal(
    buildLogsWsUrl("abc", { protocol: "http:", port: "7000", host: "localhost:7000" }),
    "ws://127.0.0.1:7001/ws/logs/abc"
  );
  assert.equal(
    buildLogsWsUrl("abc", { protocol: "https:", port: "5173", host: "localhost:5173" }),
    "wss://127.0.0.1:7001/ws/logs/abc"
  );
});

test("buildLogsWsUrl guards missing runId and encodes special characters", () => {
  assert.equal(buildLogsWsUrl(null, { protocol: "http:", host: "localhost" }), "");
  assert.equal(buildLogsWsUrl(undefined, { protocol: "http:", host: "localhost" }), "");
  assert.equal(buildLogsWsUrl("   ", { protocol: "http:", host: "localhost" }), "");
  assert.equal(
    buildLogsWsUrl("run 1/2", { protocol: "http:", port: "7000", host: "localhost:7000" }),
    "ws://127.0.0.1:7001/ws/logs/run%201%2F2"
  );
});

test("normalizeWsLogEvent parses JSON message and detects running transitions", () => {
  const webEv = normalizeWsLogEvent(JSON.stringify({ message: "[SUCCESS] App is live at http://127.0.0.1:3000" }));
  assert.deepEqual(webEv, {
    message: "[SUCCESS] App is live at http://127.0.0.1:3000",
    nextStatus: "running",
    isHealthy: true,
    isLive: true,
    shouldRefresh: true
  });

  const desktopEv = normalizeWsLogEvent(JSON.stringify({ message: "Application running in its own window." }));
  assert.equal(desktopEv.nextStatus, "running");
  assert.equal(desktopEv.isHealthy, true);
  assert.equal(desktopEv.shouldRefresh, true);
});

test("normalizeWsLogEvent detects error transitions for [ERROR] and Critical Error", () => {
  const errEv = normalizeWsLogEvent(JSON.stringify({ message: "[ERROR] Port already in use" }));
  assert.deepEqual(errEv, {
    message: "[ERROR] Port already in use",
    nextStatus: "error",
    isHealthy: null,
    isLive: false,
    shouldRefresh: false
  });

  const critEv = normalizeWsLogEvent("Critical Error: container exited");
  assert.equal(critEv.nextStatus, "error");
  assert.equal(critEv.isLive, false);
});

test("normalizeWsLogEvent handles malformed JSON, missing message, and null/primitive payloads", () => {
  const rawFallback = normalizeWsLogEvent("{not-valid-json");
  assert.deepEqual(rawFallback, {
    message: "{not-valid-json",
    nextStatus: null,
    isHealthy: null,
    isLive: null,
    shouldRefresh: false
  });

  const missingField = normalizeWsLogEvent(JSON.stringify({ level: "info" }));
  assert.equal(missingField.message, "");
  assert.equal(missingField.nextStatus, null);

  const nullPayload = normalizeWsLogEvent(null);
  assert.equal(nullPayload.message, "");
  assert.equal(nullPayload.nextStatus, null);
});

test("getRunnerStepNumber maps known runner steps and falls back to 1", () => {
  assert.equal(getRunnerStepNumber("source"), 1);
  assert.equal(getRunnerStepNumber("detecting"), 2);
  assert.equal(getRunnerStepNumber("blueprint"), 2);
  assert.equal(getRunnerStepNumber("runtime"), 3);
  assert.equal(getRunnerStepNumber("unknown"), 1);
  assert.equal(getRunnerStepNumber(null), 1);
});

test("normalizeRunStatusState normalizes healthy web and desktop run metadata", () => {
  const webState = normalizeRunStatusState(
    {
      is_healthy: true,
      is_desktop: false,
      framework: "vite",
      status: "running",
      pid: 4321,
      port: 5173
    },
    8000
  );
  assert.equal(webState.uiStatus, "running");
  assert.equal(webState.isHealthy, true);
  assert.equal(webState.isLive, true);
  assert.equal(webState.activePort, 5173);
  assert.equal(webState.runMeta.pid, 4321);

  const desktopState = normalizeRunStatusState(
    {
      is_healthy: true,
      is_desktop: true,
      framework: "desktop",
      status: "running",
      window_title: "My App",
      executable: "electron.exe"
    },
    8000
  );
  assert.equal(desktopState.uiStatus, "running");
  assert.equal(desktopState.activePort, null);
  assert.equal(desktopState.runMeta.is_desktop, true);
  assert.equal(desktopState.runMeta.window_title, "My App");
});

test("backend's open port and path win once, then the user's choice is kept", () => {
  const state = normalizeRunStatusState({ is_healthy: true, status: "running", port: 8301, open_port: 5173, open_path: "/scout" });
  assert.equal(state.activePort, 5173);
  assert.equal(state.runMeta.open_path, "/scout");
  assert.equal(nextActivePort(8301, state, null), 5173);
  assert.equal(nextActivePort(8301, state, 5173), 8301);
  assert.equal(normalizeRunStatusState({ is_healthy: true, open_path: "//evil\"x" }).runMeta.open_path, "");
  assert.equal(normalizeRunStatusState({ is_healthy: true, open_scheme: "https" }).runMeta.open_scheme, "https");
  assert.equal(normalizeRunStatusState({ is_healthy: true, open_scheme: "javascript" }).runMeta.open_scheme, "http");
});

test("normalizeRunStatusState maps failed, stopped, processing, and malformed payloads safely", () => {
  assert.equal(normalizeRunStatusState({ status: "FAILED", is_healthy: false }).uiStatus, "error");
  assert.equal(normalizeRunStatusState({ status: "stopped", is_healthy: false }).uiStatus, "stopped");
  assert.equal(normalizeRunStatusState({ status: "starting", is_healthy: false }).uiStatus, "processing");

  const emptyState = normalizeRunStatusState(null, 8000);
  assert.equal(emptyState.uiStatus, null);
  assert.equal(emptyState.isHealthy, null);
  assert.equal(emptyState.runMeta.is_desktop, false);
  assert.equal(emptyState.runMeta.framework, null);
});

test("getRunnerStatusBadgeMeta returns expected labels and classes across states", () => {
  assert.deepEqual(getRunnerStatusBadgeMeta("processing"), {
    label: "Provisioning...",
    className: "status-badge status-processing"
  });
  assert.deepEqual(getRunnerStatusBadgeMeta("running", { isDesktop: false, activePort: 3000 }), {
    label: "Live (:3000)",
    className: "status-badge status-running"
  });
  assert.deepEqual(getRunnerStatusBadgeMeta("running", { isDesktop: true, activePort: null }), {
    label: "Live (DESKTOP)",
    className: "status-badge status-running"
  });
  assert.equal(getRunnerStatusBadgeMeta("error").label, "Failed");
  assert.equal(getRunnerStatusBadgeMeta("stopped").label, "Stopped");
  assert.equal(getRunnerStatusBadgeMeta("ready").label, "Standby");
});

test("buildEnvVarsPayload cleans override object by trimming and dropping empty values", () => {
  const payload = buildEnvVarsPayload({
    " API_KEY ": "  secret-123  ",
    EMPTY_STR: "   ",
    NULL_VAL: null,
    UNDEF_VAL: undefined,
    "": "ignored",
    PORT: 8080
  });
  assert.deepEqual(payload, {
    API_KEY: "secret-123",
    PORT: "8080"
  });
});

test("buildEnvVarsPayload cleans array-based envVars and ignores malformed entries", () => {
  const payload = buildEnvVarsPayload(null, [
    null,
    { key: "  DATABASE_URL ", value: " postgres://localhost/db  " },
    { key: "EMPTY_KEY", value: "   " },
    { key: "   ", value: "orphan" },
    { key: "MISSING_VAL" }
  ]);
  assert.deepEqual(payload, {
    DATABASE_URL: "postgres://localhost/db"
  });
});

test("selectPreviewPort prefers enabled frontend service port over backend and targetPort", () => {
  const port = selectPreviewPort(
    [
      { id: "be", role: "backend", port: 8000, enabled: true },
      { id: "fe", role: "frontend", port: "5173", enabled: true }
    ],
    { targetPort: 9000 }
  );
  assert.equal(port, 5173);
});

test("selectPreviewPort and selectPreviewUrl handle disabled services, desktop mode, and fallback", () => {
  assert.equal(
    selectPreviewPort([{ id: "fe", role: "frontend", port: 5173, enabled: false }], { targetPort: 8100 }),
    8100
  );
  assert.equal(selectPreviewPort([], { targetPort: "bad-port", fallbackPort: 8000 }), 8000);
  assert.equal(selectPreviewPort([{ id: "fe", role: "frontend", port: 5173 }], { isDesktop: true }), null);
  assert.equal(selectPreviewUrl([{ id: "fe", role: "frontend", port: 5173 }], { isDesktop: true }), "");
  assert.equal(
    selectPreviewUrl([{ id: "be", role: "backend", port: 8080, enabled: true }]),
    "http://127.0.0.1:8080"
  );
});

test("formatRunnerError formats HTTP and 422 validation errors via errorDetail", () => {
  assert.equal(
    formatRunnerError("detect", {
      status: 422,
      statusText: "Unprocessable Entity",
      data: { detail: [{ loc: ["body", "port"], msg: "invalid port" }] }
    }),
    "port: invalid port"
  );
  assert.equal(
    formatRunnerError("free_port", {
      status: 403,
      statusText: "Forbidden",
      data: { detail: "Port 7000 is protected" }
    }),
    "Port 7000 is protected"
  );
});

test("formatRunnerError handles network, SyntaxError, AbortError, string, and unknown action", () => {
  const netErr = new TypeError("Failed to fetch");
  assert.match(formatRunnerError("run", netErr), /Failed to start repository execution\..*Could not reach backend server/);

  const syntaxErr = new SyntaxError("Unexpected token");
  assert.match(formatRunnerError("stop", syntaxErr), /Failed to stop execution\..*invalid JSON/);

  const abortErr = new Error("Aborted");
  abortErr.name = "AbortError";
  assert.match(formatRunnerError("detect", abortErr), /Could not analyze repository\..*timed out or was cancelled/);

  assert.equal(formatRunnerError("unknown_action", ""), "Runner operation failed.");
  assert.equal(formatRunnerError("detect", "Custom error message"), "Custom error message");
});
