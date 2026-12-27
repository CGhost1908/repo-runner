import test from "node:test";
import assert from "node:assert/strict";

import {
  buildDirectRunPayload,
  buildPreviewUrl,
  buildRunnerUrl,
  formatCreatedAt,
  formatDuration,
  formatFrameworkBadge,
  formatLastRunAt,
  formatProjectDetailError,
  getRunStatusMeta,
  normalizePort,
  normalizeProjectDetail,
  normalizeSavedRecipe,
  safeHttpUrl,
  sortRunHistory,
} from "./projectDetailHelpers.js";

test("getRunStatusMeta maps known statuses case-insensitively and handles NEVER_RUN/unknown/prototype keys", () => {
  assert.deepEqual(getRunStatusMeta("SUCCESS"), {
    label: "Success",
    className: "status-tag status-tag-success",
    rank: 0,
  });
  assert.equal(getRunStatusMeta("  running ").label, "Running");
  assert.equal(getRunStatusMeta("failed").className, "status-tag status-tag-failed");
  assert.equal(getRunStatusMeta("STOPPED").label, "Stopped");
  assert.equal(getRunStatusMeta("NEVER_RUN").label, "Never Run");
  assert.equal(getRunStatusMeta("UNKNOWN_STATE").label, "Never Run");
  assert.equal(getRunStatusMeta(null).label, "Never Run");
  assert.equal(getRunStatusMeta("constructor").label, "Never Run");
});

test("sortRunHistory sorts newest-first without mutating input and handles empty/invalid lists", () => {
  assert.deepEqual(sortRunHistory(null), []);
  assert.deepEqual(sortRunHistory([]), []);

  const input = [
    { run_id: "r1", status: "FAILED", started_at: 100 },
    null,
    { run_id: "r3", status: "SUCCESS", started_at: 300 },
    { run_id: "r2", status: "RUNNING", last_run_at: 300 },
    "invalid",
  ];
  const snapshot = JSON.stringify(input);

  const sorted = sortRunHistory(input);
  assert.deepEqual(sorted.map((r) => r.run_id), ["r3", "r2", "r1"]);
  assert.equal(JSON.stringify(input), snapshot);
});

test("formatCreatedAt and formatLastRunAt handle missing, zero, negative, NaN, and valid Unix timestamps", () => {
  assert.equal(formatCreatedAt(0), "Unknown");
  assert.equal(formatCreatedAt(-5), "Unknown");
  assert.equal(formatCreatedAt(null), "Unknown");
  assert.equal(formatCreatedAt(Number.NaN), "Unknown");
  assert.equal(formatCreatedAt("1700000000"), "Unknown");
  assert.ok(formatCreatedAt(1700000000).includes("2023"));

  assert.equal(formatLastRunAt(0), "Never run");
  assert.equal(formatLastRunAt(-1), "Never run");
  assert.equal(formatLastRunAt(undefined), "Never run");
  assert.equal(formatLastRunAt(Number.NaN), "Never run");
  assert.ok(formatLastRunAt(1700000000).includes("2023"));
});

test("formatDuration formats seconds, minutes, hours, and guards invalid/negative inputs", () => {
  assert.equal(formatDuration(null), "—");
  assert.equal(formatDuration(-10), "—");
  assert.equal(formatDuration(Number.NaN), "—");
  assert.equal(formatDuration("30"), "—");
  assert.equal(formatDuration(0), "0s");
  assert.equal(formatDuration(45), "45s");
  assert.equal(formatDuration(135), "2m 15s");
  assert.equal(formatDuration(3910), "1h 5m 10s");
});

test("normalizePort validates TCP port range 1-65535 and falls back safely", () => {
  assert.equal(normalizePort(3000), 3000);
  assert.equal(normalizePort("8080"), 8080);
  assert.equal(normalizePort(" 5173 "), 5173);
  assert.equal(normalizePort(0), 8000);
  assert.equal(normalizePort(65536), 8000);
  assert.equal(normalizePort(80.5), 8000);
  assert.equal(normalizePort(""), 8000);
  assert.equal(normalizePort(true), 8000);
  assert.equal(normalizePort(null, 5000), 5000);
});

test("buildRunnerUrl, buildPreviewUrl, and safeHttpUrl construct safe URLs", () => {
  assert.equal(
    buildRunnerUrl("C:/repos/my app", { runId: " run-42 ", port: "3001" }),
    "/runner?path=C%3A%2Frepos%2Fmy%20app&run_id=run-42&port=3001"
  );
  assert.equal(
    buildRunnerUrl("C:/repos/app", { port: 99999 }),
    "/runner?path=C%3A%2Frepos%2Fapp"
  );
  assert.equal(buildPreviewUrl(3000), "http://127.0.0.1:3000");
  assert.equal(buildPreviewUrl("bad", "localhost"), "http://localhost:8000");
  assert.equal(safeHttpUrl("https://github.com/org/repo"), "https://github.com/org/repo");
  assert.equal(safeHttpUrl("javascript:alert(1)"), "");
  assert.equal(safeHttpUrl("data:text/html,x"), "");
});

test("formatFrameworkBadge uppercases trimmed framework or falls back to GENERIC", () => {
  assert.equal(formatFrameworkBadge("fastapi"), "FASTAPI");
  assert.equal(formatFrameworkBadge("  next_docker "), "NEXT_DOCKER");
  assert.equal(formatFrameworkBadge(""), "GENERIC");
  assert.equal(formatFrameworkBadge(null), "GENERIC");
});

test("normalizeSavedRecipe guards null/invalid recipe, env_vars, services, and port", () => {
  assert.equal(normalizeSavedRecipe(null), null);
  assert.equal(normalizeSavedRecipe([]), null);
  assert.equal(normalizeSavedRecipe("bad"), null);

  const normalized = normalizeSavedRecipe({
    port: "99999",
    run_command: null,
    install_command: "   ",
    services: ["postgres", null, undefined],
    env_vars: { PORT: 3000, EMPTY_KEY: undefined, "": "ignored" },
  });
  assert.equal(normalized.port, 8000);
  assert.equal(normalized.run_command, "");
  assert.equal(normalized.install_command, undefined);
  assert.deepEqual(normalized.services, ["postgres"]);
  assert.deepEqual(normalized.env_vars, { PORT: "3000" });
});

test("normalizeProjectDetail guards missing/null project fields and normalizes nested data", () => {
  assert.equal(normalizeProjectDetail(null), null);
  assert.equal(normalizeProjectDetail("bad"), null);
  assert.equal(normalizeProjectDetail([]), null);

  const normalized = normalizeProjectDetail({
    id: "p1",
    name: null,
    owner: "  ",
    path: null,
    repo_url: "javascript:void(0)",
    framework: "  django ",
    has_dockerfile: 1,
    last_run_status: "success",
    last_run_at: Number.NaN,
    created_at: 1700000000,
    run_history: [{ run_id: "r1", started_at: 10 }, { run_id: "r2", started_at: 20 }],
  });

  assert.equal(normalized.name, "p1");
  assert.equal(normalized.owner, "Local");
  assert.equal(normalized.path, "");
  assert.equal(normalized.repo_url, "");
  assert.equal(normalized.framework, "django");
  assert.equal(normalized.has_dockerfile, true);
  assert.equal(normalized.last_run_status, "SUCCESS");
  assert.equal(normalized.last_run_at, 0);
  assert.equal(normalized.saved_recipe, null);
  assert.deepEqual(normalized.run_history.map((r) => r.run_id), ["r2", "r1"]);
});

test("buildDirectRunPayload constructs safe payload with null/missing recipe fields", () => {
  assert.deepEqual(buildDirectRunPayload(null), {
    local_path: "",
    port: 8000,
    custom_run_command: undefined,
    custom_install_command: undefined,
    services: null,
    env_vars: null,
  });

  const payload = buildDirectRunPayload({
    path: "C:/repos/app",
    saved_recipe: {
      port: "4000",
      run_command: "npm start",
      install_command: "npm ci",
      services: [{ name: "redis" }],
      env_vars: { NODE_ENV: "production" },
    },
  });
  assert.deepEqual(payload, {
    local_path: "C:/repos/app",
    port: 4000,
    custom_run_command: "npm start",
    custom_install_command: "npm ci",
    services: [{ name: "redis" }],
    env_vars: { NODE_ENV: "production" },
  });
});

test("formatProjectDetailError formats HTTP errors via errorDetail for fetch/run/stop/delete/share", () => {
  assert.equal(
    formatProjectDetailError("fetch", { status: 500, statusText: "Internal Server Error", data: { detail: "DB locked" } }),
    "Could not load project details: DB locked"
  );
  assert.equal(
    formatProjectDetailError("run", {
      status: 422,
      statusText: "Unprocessable Entity",
      data: { detail: [{ loc: ["body", "port"], msg: "invalid port" }] },
    }),
    "Failed to start execution: port: invalid port"
  );
  assert.equal(
    formatProjectDetailError("stop", { status: 404, statusText: "Not Found", data: {} }),
    "Could not stop execution: Not Found"
  );
  assert.equal(
    formatProjectDetailError("delete", { status: 403, statusText: "Forbidden", data: { detail: "Protected" } }),
    "Could not delete project: Protected"
  );
  assert.equal(
    formatProjectDetailError("share", { status: 400, statusText: "Bad Request", data: { detail: "No repo URL" } }),
    "Could not share recipe: No repo URL"
  );
});

test("formatProjectDetailError handles network, SyntaxError, AbortError, plain string, and unknown action", () => {
  assert.equal(
    formatProjectDetailError("fetch", { error: new TypeError("Failed to fetch") }),
    "Could not load project details: Could not reach the backend server."
  );
  assert.equal(
    formatProjectDetailError("share", { error: new SyntaxError("Unexpected token <") }),
    "Could not share recipe: Invalid response from server."
  );
  const abortErr = new Error("Aborted");
  abortErr.name = "AbortError";
  assert.equal(formatProjectDetailError("fetch", { error: abortErr }), "");
  assert.equal(formatProjectDetailError("other", { error: "disk full" }), "Project operation failed: disk full");
  assert.equal(formatProjectDetailError("delete", {}), "Could not delete project.");
});

test("sortRunHistory breaks timestamp ties deterministically by status rank then run_id", () => {
  const tied = [
    { run_id: "r-b", status: "FAILED", started_at: 500 },
    { run_id: "r-a", status: "SUCCESS", started_at: 500 },
    { run_id: "r-c", status: "SUCCESS", started_at: 500 },
  ];
  assert.deepEqual(sortRunHistory(tied).map((r) => r.run_id), ["r-a", "r-c", "r-b"]);
});

test("formatDuration handles exact minute/hour boundaries and rounds fractional seconds", () => {
  assert.equal(formatDuration(59.4), "59s");
  assert.equal(formatDuration(60), "1m 0s");
  assert.equal(formatDuration(3600), "1h 0m 0s");
});
