import test from "node:test";
import assert from "node:assert/strict";

import {
  parseValidPort,
  validatePortInput,
  isProtectedPort,
  getPortProtectionReason,
  normalizePortItem,
  normalizePortList,
  normalizeRunningRepo,
  normalizeRunningRepoList,
  sortPortItems,
  filterPorts,
  formatPortLabel,
  formatProcessBadge,
  formatAddresses,
  formatPreFlightStatus,
  formatPortCheckError
} from "./activePortsHelpers.js";

test("parseValidPort and validatePortInput accept valid TCP ports and reject malformed values", () => {
  assert.equal(parseValidPort(1), 1);
  assert.equal(parseValidPort(" 8000 "), 8000);
  assert.equal(parseValidPort(65535), 65535);

  for (const bad of ["", "   ", "0", "-1", "65536", "8000abc", "80.5", null, undefined, true, NaN]) {
    assert.equal(parseValidPort(bad), null, `expected null for ${String(bad)}`);
    const res = validatePortInput(bad);
    assert.equal(res.valid, false);
    assert.equal(res.port, null);
    assert.match(res.error, /1 and 65535/);
  }

  const ok = validatePortInput("3000");
  assert.deepEqual(ok, { valid: true, port: 3000, error: "" });
});

test("isProtectedPort identifies system ports (<1024), Repo Runner ports, and explicit is_protected flags", () => {
  assert.equal(isProtectedPort(80), true);
  assert.equal(isProtectedPort(443), true);
  assert.equal(isProtectedPort(1023), true);
  assert.equal(isProtectedPort(1024), false);

  for (const rrPort of [7000, 7001, 7097, 7098, 7099]) {
    assert.equal(isProtectedPort(rrPort), true, `expected ${rrPort} to be protected`);
  }

  assert.equal(isProtectedPort(8080, [8080]), true);
  assert.equal(isProtectedPort({ port: 9000, is_protected: true }), true);
  assert.equal(isProtectedPort({ port: 9000, is_protected: false }), false);
  assert.equal(isProtectedPort(null), false);
});

test("getPortProtectionReason returns clear reason for system, Repo Runner, and custom protected ports", () => {
  assert.equal(getPortProtectionReason(22), "System Protected (<1024)");
  assert.equal(getPortProtectionReason(7099), "Repo Runner Protected");
  assert.equal(getPortProtectionReason({ port: 5432, is_protected: true }), "System Protected");
  assert.equal(getPortProtectionReason(8080), "");
});

test("normalizePortItem and normalizePortList guard against null, primitives, and missing fields", () => {
  assert.equal(normalizePortItem(null), null);
  assert.equal(normalizePortItem("8000"), null);
  assert.equal(normalizePortItem([]), null);
  assert.equal(normalizePortItem({ port: "not-a-port" }), null);

  const normalized = normalizePortList([
    null,
    undefined,
    { port: 0 },
    {
      port: "8080",
      pid: "1234",
      process_name: null,
      addresses: ["127.0.0.1", "", 42, " ::1 "],
      category: "invalid-cat"
    }
  ]);

  assert.equal(normalized.length, 1);
  assert.deepEqual(normalized[0], {
    port: 8080,
    pid: 1234,
    process_name: "Unknown process",
    repo_name: "",
    repo_owner: "",
    label: "",
    category: "external",
    addresses: ["127.0.0.1", "::1"],
    command_line: "",
    is_managed: false,
    is_protected: false
  });
  assert.deepEqual(normalizePortList(null), []);
});

test("normalizeRunningRepo and normalizeRunningRepoList provide safe defaults for missing fields", () => {
  assert.equal(normalizeRunningRepo(null), null);
  assert.equal(normalizeRunningRepo({ port: -5 }), null);

  const repos = normalizeRunningRepoList([
    null,
    { port: 3000, framework: null, repo_name: "", repo_owner: null, process_name: undefined }
  ]);
  assert.equal(repos.length, 1);
  assert.equal(repos[0].port, 3000);
  assert.equal(repos[0].framework, "APP");
  assert.equal(repos[0].repo_name, "Unnamed Repository");
  assert.equal(repos[0].repo_owner, "Local");
  assert.equal(repos[0].process_name, "Unknown process");
  assert.equal(repos[0].pid, null);
});

test("sortPortItems sorts deterministically by port, then PID, then name without mutating input", () => {
  const input = [
    { port: 9000, pid: 100, process_name: "node" },
    { port: 3000, pid: 200, process_name: "uvicorn" },
    { port: 3000, pid: 50, process_name: "vite" },
    { port: 3000, pid: 50, process_name: "alpha" },
    null
  ];
  const snapshot = JSON.stringify(input);
  const sorted = sortPortItems(input);

  assert.equal(JSON.stringify(input), snapshot);
  assert.deepEqual(
    sorted.map((x) => `${x.port}:${x.pid}:${x.process_name}`),
    ["3000:50:alpha", "3000:50:vite", "3000:200:uvicorn", "9000:100:node"]
  );
  assert.deepEqual(sortPortItems(undefined), []);
});

test("filterPorts filters by category and case-insensitive trimmed search query", () => {
  const ports = [
    { port: 3000, pid: 101, category: "repo", process_name: "node", repo_name: "web-app", repo_owner: "acme" },
    { port: 5432, pid: 202, category: "external", process_name: "postgres", label: "PostgreSQL" },
    { port: 80, pid: 4, category: "system", process_name: "System" }
  ];

  assert.equal(filterPorts(ports, { category: "all", query: "" }).length, 3);
  assert.equal(filterPorts(ports, { category: "repo" }).length, 1);
  assert.equal(filterPorts(ports, { category: "external", query: "  POSTGRE  " }).length, 1);
  assert.equal(filterPorts(ports, { category: "all", query: "acme" }).length, 1);
  assert.equal(filterPorts(ports, { category: "all", query: "202" }).length, 1);
  assert.equal(filterPorts(ports, { category: "system", query: "3000" }).length, 0);
});

test("filterPorts does not match 'null' or 'undefined' text on missing fields", () => {
  const ports = [
    { port: 8000, pid: null, category: "external", process_name: null, repo_name: undefined, repo_owner: null }
  ];
  assert.equal(filterPorts(ports, { query: "null" }).length, 0);
  assert.equal(filterPorts(ports, { query: "undefined" }).length, 0);
  assert.deepEqual(filterPorts(null, { query: "8000" }), []);
});

test("formatPortLabel, formatProcessBadge, and formatAddresses handle missing fields safely", () => {
  assert.equal(formatPortLabel({ repo_name: "my-repo", label: "lbl", process_name: "node" }), "my-repo");
  assert.equal(formatPortLabel({ label: "Docker Desktop", process_name: "com.docker" }), "Docker Desktop");
  assert.equal(formatPortLabel({ port: 8080 }), "Port 8080");
  assert.equal(formatPortLabel(null), "Unknown port");

  assert.equal(formatProcessBadge({ process_name: "python", pid: 42 }), "python · PID 42");
  assert.equal(formatProcessBadge({ process_name: "python", pid: null }), "python");
  assert.equal(formatProcessBadge(null), "Unknown process");

  assert.equal(formatAddresses(["127.0.0.1", "0.0.0.0"]), "127.0.0.1, 0.0.0.0");
  assert.equal(formatAddresses([]), "—");
  assert.equal(formatAddresses(null), "—");
});

test("formatPreFlightStatus formats available and in-use responses including missing processes array", () => {
  assert.equal(formatPreFlightStatus(null), null);

  const free = formatPreFlightStatus({ port: 8000, in_use: false, is_protected: false });
  assert.deepEqual(free, {
    port: 8000,
    inUse: false,
    isProtected: false,
    canFree: false,
    message: "Port 8000 is AVAILABLE for new applications"
  });

  const busyNoProcs = formatPreFlightStatus({ port: 8000, in_use: true, is_protected: false, processes: null });
  assert.equal(busyNoProcs.canFree, true);
  assert.equal(busyNoProcs.message, "Port 8000 is IN USE by an active process");

  const busyProtected = formatPreFlightStatus({
    port: 7099,
    in_use: true,
    is_protected: false,
    processes: [{ process_name: "python", pid: 999 }]
  });
  assert.equal(busyProtected.isProtected, true);
  assert.equal(busyProtected.canFree, false);
  assert.equal(busyProtected.message, "Port 7099 is IN USE by python (PID 999)");
});

test("formatPortCheckError formats HTTP status codes with detail payloads", () => {
  assert.equal(
    formatPortCheckError(422, [{ msg: "Input should be less than or equal to 65535" }]),
    "Port check failed (HTTP 422): Input should be less than or equal to 65535"
  );
  assert.equal(
    formatPortCheckError(400, { detail: "Invalid port" }),
    "Port check failed (HTTP 400): Invalid port"
  );
  assert.equal(
    formatPortCheckError(503),
    "Port check failed due to a server error (HTTP 503)."
  );
  assert.equal(
    formatPortCheckError(404),
    "Port check failed (HTTP 404)."
  );
});

test("formatPortCheckError formats network, JSON parse, and fallback errors cleanly", () => {
  const netErr = new TypeError("Failed to fetch");
  assert.equal(
    formatPortCheckError(netErr),
    "Unable to reach Repo Runner backend to check port availability."
  );

  const syntaxErr = new SyntaxError("Unexpected token < in JSON");
  assert.equal(
    formatPortCheckError(syntaxErr),
    "Received an invalid response while checking port availability."
  );

  assert.equal(formatPortCheckError(new Error("Request timed out")), "Port check failed: Request timed out");
  assert.equal(formatPortCheckError(null), "Failed to check port availability.");
});

test("sortPortItems pushes entries with missing or invalid ports to the end", () => {
  const sorted = sortPortItems([
    { port: null, pid: 10, process_name: "broken" },
    { port: 5173, pid: 20, process_name: "vite" },
    { port: "invalid", pid: 5, process_name: "unknown" },
    { port: 3000, pid: 15, process_name: "next" }
  ]);
  assert.deepEqual(
    sorted.map((x) => x.process_name),
    ["next", "vite", "unknown", "broken"]
  );
});

test("formatPreFlightStatus joins multiple processes and falls back for missing process fields", () => {
  const res = formatPreFlightStatus({
    port: "8080",
    in_use: true,
    is_protected: false,
    processes: [
      { process_name: "node", pid: 120 },
      { process_name: "", pid: null },
      null
    ]
  });
  assert.equal(res.port, 8080);
  assert.equal(res.canFree, true);
  assert.equal(res.message, "Port 8080 is IN USE by node (PID 120), Unknown process");
});
