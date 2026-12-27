import test from "node:test";
import assert from "node:assert/strict";

import {
  buildDirectRunPayload,
  buildProjectsQueryParams,
  buildProjectsUrl,
  buildRunnerUrl,
  filterProjects,
  formatBytes,
  formatFramework,
  formatProjectsError,
  formatTimestamp,
  getStatusMeta,
  normalizeProject,
  normalizeProjectList,
  safeHttpUrl,
  sortProjects,
} from "./projectsHelpers.js";

test("getStatusMeta maps known statuses case-insensitively and falls back safely", () => {
  assert.deepEqual(getStatusMeta("SUCCESS"), {
    label: "Success",
    className: "status-tag status-tag-success",
    rank: 0,
  });
  assert.equal(getStatusMeta("running").label, "Running");
  assert.equal(getStatusMeta(" failed ").className, "status-tag status-tag-failed");
  assert.equal(getStatusMeta("STOPPED").label, "Stopped");
  assert.equal(getStatusMeta(null).label, "Never Run");
  assert.equal(getStatusMeta("toString").label, "Never Run");
});

test("formatFramework uppercases trimmed framework or defaults to GENERIC", () => {
  assert.equal(formatFramework("fastapi"), "FASTAPI");
  assert.equal(formatFramework("  node_docker "), "NODE_DOCKER");
  assert.equal(formatFramework(""), "GENERIC");
  assert.equal(formatFramework(null), "GENERIC");
  assert.equal(formatFramework(42), "GENERIC");
});

test("safeHttpUrl permits http/https and rejects javascript/data/invalid URLs", () => {
  assert.equal(safeHttpUrl("https://github.com/org/repo"), "https://github.com/org/repo");
  assert.equal(safeHttpUrl("  http://localhost:3000/app  "), "http://localhost:3000/app");
  assert.equal(safeHttpUrl("javascript:alert(1)"), "");
  assert.equal(safeHttpUrl("data:text/html,hi"), "");
  assert.equal(safeHttpUrl("not a url"), "");
  assert.equal(safeHttpUrl(null), "");
});

test("normalizeProject and normalizeProjectList guard against null, primitives, and missing fields", () => {
  assert.equal(normalizeProject(null), null);
  assert.equal(normalizeProject("bad"), null);
  assert.equal(normalizeProject([]), null);

  const normalized = normalizeProject({
    id: "proj-1",
    name: null,
    owner: "  ",
    path: null,
    repo_url: "javascript:void(0)",
    framework: "  django ",
    last_run_status: "success",
    last_run_at: Number.NaN,
    created_at: 1700000000,
    size_bytes: -5,
    saved_recipe: { port: 99999, run_command: "python manage.py runserver", services: "invalid" },
  });

  assert.equal(normalized.name, "proj-1");
  assert.equal(normalized.owner, "Unknown");
  assert.equal(normalized.path, "");
  assert.equal(normalized.repo_url, "");
  assert.equal(normalized.framework, "django");
  assert.equal(normalized.last_run_status, "SUCCESS");
  assert.equal(normalized.last_run_at, 0);
  assert.equal(normalized.size_bytes, null);
  assert.equal(normalized.saved_recipe.port, 8000);
  assert.equal(normalized.saved_recipe.services, null);

  const list = normalizeProjectList([null, undefined, 123, { id: "a", name: "App" }]);
  assert.equal(list.length, 1);
  assert.equal(list[0].name, "App");
  assert.deepEqual(normalizeProjectList(null), []);
});

test("buildProjectsQueryParams and buildProjectsUrl handle defaults, invalid sort, and statusFilter", () => {
  assert.equal(buildProjectsUrl(), "/api/projects?sort_by=recent");
  assert.equal(
    buildProjectsUrl({ sortBy: "name_asc", statusFilter: "SUCCESS" }),
    "/api/projects?sort_by=name_asc&status=SUCCESS"
  );
  assert.equal(
    buildProjectsUrl({ sortBy: "bogus", statusFilter: "all" }),
    "/api/projects?sort_by=recent"
  );
  const params = buildProjectsQueryParams({ sortBy: "created", statusFilter: " FAILED " });
  assert.equal(params.get("sort_by"), "created");
  assert.equal(params.get("status"), "FAILED");
});

test("buildDirectRunPayload and buildRunnerUrl construct safe payloads and encoded URLs", () => {
  const payload = buildDirectRunPayload({
    path: "C:/repos/my app",
    saved_recipe: {
      port: 3001,
      run_command: "npm start",
      install_command: "",
      services: [{ name: "db" }],
      env_vars: { PORT: "3001" },
    },
  });
  assert.deepEqual(payload, {
    local_path: "C:/repos/my app",
    port: 3001,
    custom_run_command: "npm start",
    custom_install_command: undefined,
    services: [{ name: "db" }],
    env_vars: { PORT: "3001" },
  });

  const fallbackPayload = buildDirectRunPayload(null);
  assert.equal(fallbackPayload.port, 8000);
  assert.equal(fallbackPayload.local_path, "");
  assert.equal(fallbackPayload.services, null);

  assert.equal(
    buildRunnerUrl("C:/repos/my app", { runId: "run 1", port: 8080 }),
    "/runner?path=C%3A%2Frepos%2Fmy%20app&run_id=run%201&port=8080"
  );
  assert.equal(buildRunnerUrl("C:/repos/app"), "/runner?path=C%3A%2Frepos%2Fapp");
});

test("filterProjects matches name, owner, and path case-insensitively with whitespace trimming", () => {
  const projects = [
    { id: "1", name: "FastAPI-Demo", owner: "Alice", path: "/ws/fastapi-demo", last_run_status: "SUCCESS" },
    { id: "2", name: "NextBlog", owner: "Bob", path: "/ws/next-blog", last_run_status: "FAILED" },
    { id: "3", name: "Worker", owner: "Charlie", path: "/ws/worker-svc", last_run_status: "SUCCESS" },
  ];

  assert.equal(filterProjects(projects, "   ").length, 3);
  assert.deepEqual(
    filterProjects(projects, "  alice ").map((p) => p.id),
    ["1"]
  );
  assert.deepEqual(
    filterProjects(projects, "NEXT-BLOG").map((p) => p.id),
    ["2"]
  );
  assert.deepEqual(
    filterProjects(projects, "", "SUCCESS").map((p) => p.id),
    ["1", "3"]
  );
});

test("filterProjects does not match null or undefined text on missing fields and handles non-arrays", () => {
  const projects = [
    { id: "1", name: null, owner: undefined, path: null },
    null,
    "invalid",
  ];
  assert.deepEqual(filterProjects(projects, "null"), []);
  assert.deepEqual(filterProjects(projects, "undefined"), []);
  assert.deepEqual(filterProjects(null, "test"), []);
});

test("sortProjects sorts deterministically across all sort modes without mutating input", () => {
  const input = [
    { id: "1", name: "Zulu", last_run_at: 100, created_at: 300, last_run_status: "FAILED" },
    { id: "2", name: "Alpha", last_run_at: 300, created_at: 100, last_run_status: "SUCCESS" },
    { id: "3", name: "Mike", last_run_at: 200, created_at: 200, last_run_status: "RUNNING" },
  ];
  const snapshot = JSON.stringify(input);

  assert.deepEqual(sortProjects(input, "recent").map((p) => p.id), ["2", "3", "1"]);
  assert.deepEqual(sortProjects(input, "name_asc").map((p) => p.id), ["2", "3", "1"]);
  assert.deepEqual(sortProjects(input, "name_desc").map((p) => p.id), ["1", "3", "2"]);
  assert.deepEqual(sortProjects(input, "status").map((p) => p.id), ["2", "3", "1"]);
  assert.deepEqual(sortProjects(input, "created").map((p) => p.id), ["1", "3", "2"]);
  assert.deepEqual(sortProjects(input, "unknown_key").map((p) => p.id), ["2", "3", "1"]);
  assert.equal(JSON.stringify(input), snapshot);
  assert.deepEqual(sortProjects(null, "recent"), []);
});

test("formatTimestamp handles zero, negative, NaN, non-number, and valid epoch seconds", () => {
  assert.equal(formatTimestamp(0), "Never run");
  assert.equal(formatTimestamp(-10), "Never run");
  assert.equal(formatTimestamp(null), "Never run");
  assert.equal(formatTimestamp(Number.NaN), "Never run");
  assert.equal(formatTimestamp("1700000000"), "Never run");

  const formatted = formatTimestamp(1700000000);
  assert.ok(formatted.includes("2023"));
  assert.notEqual(formatted, "Never run");
  assert.notEqual(formatted, "Unknown");
});

test("formatBytes formats byte sizes and guards against invalid or negative inputs", () => {
  assert.equal(formatBytes(null), "—");
  assert.equal(formatBytes(-1), "—");
  assert.equal(formatBytes(Number.NaN), "—");
  assert.equal(formatBytes(0), "0 B");
  assert.equal(formatBytes(512), "512 B");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatBytes(5 * 1024 * 1024), "5.0 MB");
});

test("formatProjectsError formats HTTP, network, JSON parse, AbortError, and fallback errors", () => {
  assert.equal(
    formatProjectsError("fetch", {
      status: 500,
      statusText: "Internal Server Error",
      data: { detail: "Database locked" },
    }),
    "Could not load projects: Database locked"
  );
  assert.equal(
    formatProjectsError("delete", {
      status: 422,
      statusText: "Unprocessable Entity",
      data: { detail: [{ loc: ["path", "id"], msg: "invalid project id" }] },
    }),
    "Could not delete project: path.id: invalid project id"
  );
  assert.equal(
    formatProjectsError("run", { error: new TypeError("Failed to fetch") }),
    "Failed to start execution: Could not reach the backend server."
  );
  assert.equal(
    formatProjectsError("fetch", { error: new SyntaxError("Unexpected token <") }),
    "Could not load projects: Invalid response from server."
  );
  const abortErr = new Error("Aborted");
  abortErr.name = "AbortError";
  assert.equal(formatProjectsError("fetch", { error: abortErr }), "");
});

test("sortProjects breaks ties deterministically by last_run_at then name", () => {
  const tied = [
    { id: "1", name: "beta", last_run_status: "SUCCESS", last_run_at: 100 },
    { id: "2", name: "alpha", last_run_status: "SUCCESS", last_run_at: 100 },
    { id: "3", name: "gamma", last_run_status: "SUCCESS", last_run_at: 200 },
  ];
  assert.deepEqual(sortProjects(tied, "status").map((p) => p.id), ["3", "2", "1"]);
  assert.deepEqual(sortProjects(tied, "recent").map((p) => p.id), ["3", "2", "1"]);
});

test("formatProjectsError handles unknown action, plain string error, and missing info", () => {
  assert.equal(formatProjectsError("other", { error: "disk full" }), "Project operation failed: disk full");
  assert.equal(formatProjectsError("delete", {}), "Could not delete project.");
});
