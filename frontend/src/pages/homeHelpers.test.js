import test from "node:test";
import assert from "node:assert/strict";

import {
  DEFAULT_HOME_STATS,
  buildProjectDetailUrl,
  buildProjectRunnerUrl,
  buildQuickStartRunnerUrl,
  computeProjectSummaryStats,
  formatAiEngineBadge,
  formatFrameworkLabel,
  formatHomeError,
  formatLastRunDate,
  getHomeStatusMeta,
  normalizeHomeStats,
  normalizeQuickStartGitHubUrl,
  normalizeRecentProject,
  selectRecentProjects,
} from "./homeHelpers.js";

test("normalizeQuickStartGitHubUrl normalizes full URLs, .git suffix, subpaths, and shorthands", () => {
  assert.deepEqual(normalizeQuickStartGitHubUrl("https://github.com/vercel/next.js"), {
    valid: true,
    url: "https://github.com/vercel/next.js",
    owner: "vercel",
    repo: "next.js",
    error: "",
  });

  assert.equal(
    normalizeQuickStartGitHubUrl("  https://www.github.com/fastapi/fastapi.git  ").url,
    "https://github.com/fastapi/fastapi"
  );
  assert.equal(
    normalizeQuickStartGitHubUrl("https://github.com/pallets/flask/tree/main").url,
    "https://github.com/pallets/flask"
  );
  assert.equal(
    normalizeQuickStartGitHubUrl("github.com/encode/httpx").url,
    "https://github.com/encode/httpx"
  );
  assert.equal(
    normalizeQuickStartGitHubUrl("tiangolo/sqlmodel").url,
    "https://github.com/tiangolo/sqlmodel"
  );
});

test("normalizeQuickStartGitHubUrl rejects non-GitHub hosts, unsafe schemes, credentials, and malformed paths", () => {
  for (const bad of [
    null,
    undefined,
    "",
    "   ",
    123,
    "https://gitlab.com/org/repo",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "https://user:pass@github.com/org/repo",
    "https://github.com/only-owner",
    "https://github.com/../repo",
    "https://github.com/org/..",
    "not a valid url",
  ]) {
    const res = normalizeQuickStartGitHubUrl(bad);
    assert.equal(res.valid, false);
    assert.equal(res.url, "");
    assert.ok(res.error.length > 0);
  }
});

test("buildQuickStartRunnerUrl returns encoded runner URL or empty string on invalid input", () => {
  assert.equal(
    buildQuickStartRunnerUrl("owner/repo"),
    "/runner?url=https%3A%2F%2Fgithub.com%2Fowner%2Frepo"
  );
  assert.equal(buildQuickStartRunnerUrl("https://evil.com/owner/repo"), "");
  assert.equal(buildQuickStartRunnerUrl(null), "");
});

test("normalizeHomeStats guards null, primitives, arrays, invalid numbers, and falls back to project count", () => {
  assert.deepEqual(normalizeHomeStats(null), DEFAULT_HOME_STATS);
  assert.deepEqual(normalizeHomeStats("bad"), DEFAULT_HOME_STATS);
  assert.deepEqual(normalizeHomeStats([]), DEFAULT_HOME_STATS);

  const fromFallback = normalizeHomeStats(
    {
      running_now: -2,
      total_runs: Number.NaN,
      saved_projects_count: "invalid",
      ai_engine: "  ",
      python_version: null,
    },
    [{ id: "1" }, null, { id: "2" }, "bad"]
  );

  assert.deepEqual(fromFallback, {
    running_now: 0,
    total_runs: 0,
    saved_projects_count: 2,
    ai_engine: "Ollama",
    python_version: "3.14",
  });
});

test("normalizeHomeStats preserves valid values and trims strings", () => {
  const normalized = normalizeHomeStats({
    running_now: 3.9,
    total_runs: 14,
    saved_projects_count: 6,
    ai_engine: "  OpenAI ",
    python_version: " 3.12 ",
  });

  assert.deepEqual(normalized, {
    running_now: 3,
    total_runs: 14,
    saved_projects_count: 6,
    ai_engine: "OpenAI",
    python_version: "3.12",
  });
});

test("computeProjectSummaryStats counts statuses case-insensitively and ignores invalid entries", () => {
  assert.deepEqual(computeProjectSummaryStats(null), {
    total: 0,
    successCount: 0,
    failedCount: 0,
    runningCount: 0,
    stoppedCount: 0,
    neverRunCount: 0,
  });

  const summary = computeProjectSummaryStats([
    null,
    "invalid",
    [],
    { last_run_status: "success" },
    { last_run_status: " FAILED " },
    { last_run_status: "RUNNING" },
    { last_run_status: "stopped" },
    { last_run_status: "" },
    {},
  ]);

  assert.deepEqual(summary, {
    total: 6,
    successCount: 1,
    failedCount: 1,
    runningCount: 1,
    stoppedCount: 1,
    neverRunCount: 2,
  });
});

test("formatAiEngineBadge and formatFrameworkLabel uppercase trimmed values with safe fallbacks", () => {
  assert.equal(formatAiEngineBadge("gemini"), "GEMINI");
  assert.equal(formatAiEngineBadge("  "), "OLLAMA");
  assert.equal(formatAiEngineBadge(null), "OLLAMA");

  assert.equal(formatFrameworkLabel("fastapi"), "FASTAPI");
  assert.equal(formatFrameworkLabel("  node_docker "), "NODE_DOCKER");
  assert.equal(formatFrameworkLabel(""), "GENERIC");
  assert.equal(formatFrameworkLabel(undefined), "GENERIC");
});

test("normalizeRecentProject guards non-objects and fills safe defaults for missing/null fields", () => {
  assert.equal(normalizeRecentProject(null), null);
  assert.equal(normalizeRecentProject("bad"), null);
  assert.equal(normalizeRecentProject([]), null);

  const normalized = normalizeRecentProject({
    id: 42,
    name: null,
    owner: "  ",
    path: "  C:/repos/demo  ",
    framework: "  django ",
    last_run_status: " success ",
    last_run_at: -10,
    created_at: Number.NaN,
  });

  assert.equal(normalized.id, "42");
  assert.equal(normalized.name, "42");
  assert.equal(normalized.owner, "Local");
  assert.equal(normalized.path, "C:/repos/demo");
  assert.equal(normalized.framework, "django");
  assert.equal(normalized.last_run_status, "SUCCESS");
  assert.equal(normalized.last_run_at, 0);
  assert.equal(normalized.created_at, 0);
});

test("selectRecentProjects filters invalid items, sorts newest-first without mutating input, and caps limit", () => {
  assert.deepEqual(selectRecentProjects(null), []);

  const input = [
    null,
    { id: "old", name: "Old", last_run_at: 100 },
    { id: "new", name: "New", last_run_at: 300 },
    { id: "mid", name: "Mid", last_run_at: 200 },
    "bad",
  ];
  const snapshot = [...input];
  const selected = selectRecentProjects(input, 2);

  assert.deepEqual(input, snapshot);
  assert.deepEqual(
    selected.map((p) => p.id),
    ["new", "mid"]
  );
  assert.equal(selectRecentProjects(input, 0).length, 3);
});

test("getHomeStatusMeta maps known statuses case-insensitively and guards prototype keys", () => {
  assert.deepEqual(getHomeStatusMeta("success"), {
    label: "Success",
    className: "status-tag status-tag-success",
    showTag: true,
  });
  assert.equal(getHomeStatusMeta(" FAILED ").label, "Failed");
  assert.equal(getHomeStatusMeta("running").showTag, true);
  assert.equal(getHomeStatusMeta("stopped").label, "Stopped");
  assert.equal(getHomeStatusMeta(null).showTag, false);
  assert.equal(getHomeStatusMeta("constructor").showTag, false);
  assert.equal(getHomeStatusMeta("toString").label, "Never Run");
});

test("formatLastRunDate handles empty/invalid inputs, epoch seconds/ms, and ISO strings", () => {
  assert.equal(formatLastRunDate(null), "Never run");
  assert.equal(formatLastRunDate(undefined), "Never run");
  assert.equal(formatLastRunDate(0), "Never run");
  assert.equal(formatLastRunDate(-5), "Never run");
  assert.equal(formatLastRunDate(Number.NaN), "Never run");
  assert.equal(formatLastRunDate(true), "Never run");
  assert.equal(formatLastRunDate(""), "Never run");
  assert.equal(formatLastRunDate("not-a-date"), "Unknown");
  assert.equal(formatLastRunDate({}), "Unknown");

  const secFormatted = formatLastRunDate(1700000000);
  const msFormatted = formatLastRunDate(1700000000 * 1000);
  const isoFormatted = formatLastRunDate("2025-01-15T12:00:00Z");
  assert.equal(secFormatted, msFormatted);
  assert.ok(secFormatted !== "Unknown" && secFormatted !== "Never run");
  assert.ok(isoFormatted !== "Unknown" && isoFormatted !== "Never run");
});

test("buildProjectRunnerUrl and buildProjectDetailUrl encode values and guard missing inputs", () => {
  assert.equal(buildProjectRunnerUrl("C:/My Repos/app"), "/runner?path=C%3A%2FMy%20Repos%2Fapp");
  assert.equal(buildProjectRunnerUrl("   "), "");
  assert.equal(buildProjectRunnerUrl(null), "");

  assert.equal(buildProjectDetailUrl("proj 1"), "/projects/proj%201");
  assert.equal(buildProjectDetailUrl(7), "/projects/7");
  assert.equal(buildProjectDetailUrl(""), "/projects");
  assert.equal(buildProjectDetailUrl(null), "/projects");
});

test("formatHomeError formats HTTP errors via errorDetail for stats, projects, load, and launch", () => {
  assert.equal(
    formatHomeError("stats", {
      status: 503,
      statusText: "Service Unavailable",
      data: { detail: "Stats collector offline" },
    }),
    "Could not load system statistics: Stats collector offline"
  );

  assert.equal(
    formatHomeError("projects", {
      status: 422,
      statusText: "Unprocessable Entity",
      data: { detail: [{ loc: ["query", "limit"], msg: "must be positive" }] },
    }),
    "Could not load recent projects: query.limit: must be positive"
  );

  assert.equal(
    formatHomeError("launch", { error: "Project path is missing." }),
    "Could not open project in runner: Project path is missing."
  );
});

test("formatHomeError handles network, SyntaxError, AbortError, and unknown actions", () => {
  assert.equal(
    formatHomeError("load", { error: new TypeError("Failed to fetch") }),
    "Could not load dashboard data: Network error. Check that the backend is running."
  );
  assert.equal(
    formatHomeError("stats", { error: new SyntaxError("Unexpected token <") }),
    "Could not load system statistics: Server returned an invalid response."
  );
  const abortErr = new Error("The user aborted a request.");
  abortErr.name = "AbortError";
  assert.equal(formatHomeError("load", { error: abortErr }), "");

  assert.equal(formatHomeError("unknown", {}), "Dashboard operation failed.");
});
