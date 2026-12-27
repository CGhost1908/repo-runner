import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_SETTINGS,
  formatAltPortsInput,
  formatSettingsError,
  maskApiKey,
  normalizeSettings,
  parseAltPorts,
  parseValidPort,
  validateAndBuildSettingsPayload,
  validateApiKey,
  validateOllamaUrl,
  validatePrimaryPort,
} from "./settingsHelpers.js";

test("parseValidPort accepts integer TCP ports 1-65535 and rejects boundary/malformed inputs", () => {
  assert.equal(parseValidPort(1), 1);
  assert.equal(parseValidPort(65535), 65535);
  assert.equal(parseValidPort(" 8000 "), 8000);
  assert.equal(parseValidPort(0), null);
  assert.equal(parseValidPort(65536), null);
  assert.equal(parseValidPort(-80), null);
  assert.equal(parseValidPort(8000.5), null);
  assert.equal(parseValidPort("8000abc"), null);
  assert.equal(parseValidPort("8000.5"), null);
  assert.equal(parseValidPort(null), null);
  assert.equal(parseValidPort(true), null);
});

test("validatePrimaryPort returns clear error on invalid ports and succeeds on valid ports", () => {
  assert.deepEqual(validatePrimaryPort("3000"), { valid: true, port: 3000, error: "" });
  const bad = validatePrimaryPort(70000);
  assert.equal(bad.valid, false);
  assert.equal(bad.port, null);
  assert.match(bad.error, /1 and 65535/);
});

test("parseAltPorts parses comma-separated strings, deduplicates, and reports invalid tokens", () => {
  const ok = parseAltPorts("8001, 8002, 8001, 3000, ");
  assert.equal(ok.valid, true);
  assert.deepEqual(ok.ports, [8001, 8002, 3000]);
  assert.deepEqual(ok.invalidTokens, []);

  const empty = parseAltPorts("   ");
  assert.equal(empty.valid, true);
  assert.deepEqual(empty.ports, []);

  const bad = parseAltPorts("8001, 0, abc, 65536");
  assert.equal(bad.valid, false);
  assert.deepEqual(bad.ports, [8001]);
  assert.deepEqual(bad.invalidTokens, ["0", "abc", "65536"]);
  assert.match(bad.error, /0, abc, 65536/);
});

test("formatAltPortsInput formats arrays and falls back to defaults for non-arrays", () => {
  assert.equal(formatAltPortsInput([8001, "8002", "bad"]), "8001, 8002");
  assert.equal(formatAltPortsInput([]), "");
  assert.equal(formatAltPortsInput(null), DEFAULT_SETTINGS.alt_ports.join(", "));
});

test("validateOllamaUrl accepts http/https URLs and rejects invalid/unsafe schemes or credentials", () => {
  assert.deepEqual(validateOllamaUrl(" http://localhost:11434/ "), {
    valid: true,
    url: "http://localhost:11434",
    error: "",
  });
  assert.equal(validateOllamaUrl("https://ollama.internal:11434/api").valid, true);

  assert.equal(validateOllamaUrl("").valid, false);
  assert.equal(validateOllamaUrl(null).valid, false);
  assert.equal(validateOllamaUrl("not-a-url").valid, false);
  assert.equal(validateOllamaUrl("ftp://localhost:11434").valid, false);
  assert.equal(validateOllamaUrl("javascript:alert(1)").valid, false);
  assert.equal(validateOllamaUrl("http://user:pass@localhost:11434").valid, false);
});

test("maskApiKey masks short and long secrets without exposing middle characters", () => {
  assert.equal(maskApiKey(""), "");
  assert.equal(maskApiKey("   "), "");
  assert.equal(maskApiKey(null), "");
  assert.equal(maskApiKey(12345), "");
  assert.equal(maskApiKey("abcd"), "****");
  assert.equal(maskApiKey("12345678"), "12...78");
  assert.equal(maskApiKey("sk-proj-1234567890abcdef"), "sk-p...cdef");
  assert.equal(maskApiKey("  AIzaSyDummyKey9876  "), "AIza...9876");
});

test("validateApiKey allows empty optional values and enforces provider format rules", () => {
  assert.deepEqual(validateApiKey("openai", ""), { valid: true, key: "", error: "" });
  assert.deepEqual(validateApiKey("gemini", null), { valid: true, key: "", error: "" });

  assert.equal(validateApiKey("openai", 123).valid, false);
  assert.equal(validateApiKey("openai", "sk-has space 12345").valid, false);
  assert.equal(validateApiKey("openai", "sk-short").valid, false);
  assert.match(validateApiKey("openai", "bad-prefix-123456").error, /sk-/);
  assert.match(validateApiKey("gemini", "sk-wrong-provider-123").error, /AIza/);

  assert.deepEqual(validateApiKey("openai", " sk-valid-key-123456 "), {
    valid: true,
    key: "sk-valid-key-123456",
    error: "",
  });
  assert.deepEqual(validateApiKey("gemini", "AIzaSyValidKey123456"), {
    valid: true,
    key: "AIzaSyValidKey123456",
    error: "",
  });
});

test("normalizeSettings guards null, undefined, primitives, and wrong-typed fields", () => {
  const fromNull = normalizeSettings(null);
  assert.deepEqual(fromNull, DEFAULT_SETTINGS);
  assert.notEqual(fromNull.alt_ports, DEFAULT_SETTINGS.alt_ports);

  const fromMalformed = normalizeSettings({
    default_ai_engine: "UNKNOWN_ENGINE",
    ollama_url: 12345,
    openai_key: null,
    gemini_key: ["bad"],
    default_port: "not-a-port",
    alt_ports: "not-an-array",
    preferred_env: "podman",
    workspace_dir: 99,
  });
  assert.deepEqual(fromMalformed, DEFAULT_SETTINGS);
});

test("normalizeSettings normalizes valid casing, trims strings, and filters invalid alt_ports items", () => {
  const normalized = normalizeSettings({
    default_ai_engine: " OPENAI ",
    ollama_url: " http://127.0.0.1:11434 ",
    openai_key: " sk-test-1234567890 ",
    gemini_key: "",
    default_port: "9000",
    alt_ports: [9001, "9002", "bad", 70000, 9001],
    preferred_env: " DOCKER ",
    workspace_dir: "/tmp/workspaces",
  });

  assert.equal(normalized.default_ai_engine, "openai");
  assert.equal(normalized.ollama_url, "http://127.0.0.1:11434");
  assert.equal(normalized.openai_key, "sk-test-1234567890");
  assert.equal(normalized.default_port, 9000);
  assert.deepEqual(normalized.alt_ports, [9001, 9002]);
  assert.equal(normalized.preferred_env, "docker");
  assert.equal(normalized.workspace_dir, "/tmp/workspaces");
});

test("normalizeSettings preserves explicit empty alt_ports array", () => {
  const normalized = normalizeSettings({ alt_ports: [] });
  assert.deepEqual(normalized.alt_ports, []);
});

test("validateAndBuildSettingsPayload builds normalized payload when all inputs are valid", () => {
  const result = validateAndBuildSettingsPayload(
    {
      default_ai_engine: "gemini",
      ollama_url: "http://localhost:11434/",
      openai_key: "",
      gemini_key: " AIzaSyValidKey123456 ",
      default_port: "8080",
      preferred_env: "venv",
      workspace_dir: "/ws",
    },
    "8081, 8082"
  );

  assert.equal(result.valid, true);
  assert.equal(result.error, "");
  assert.deepEqual(result.payload, {
    default_ai_engine: "gemini",
    ollama_url: "http://localhost:11434",
    openai_key: "",
    gemini_key: "AIzaSyValidKey123456",
    default_port: 8080,
    alt_ports: [8081, 8082],
    preferred_env: "venv",
    workspace_dir: "/ws",
  });
});

test("validateAndBuildSettingsPayload collects field errors and rejects invalid inputs", () => {
  const result = validateAndBuildSettingsPayload(
    {
      ollama_url: "ftp://bad",
      openai_key: "not-sk-key",
      gemini_key: "bad",
      default_port: 0,
    },
    "8001, invalid"
  );

  assert.equal(result.valid, false);
  assert.equal(result.payload, null);
  assert.ok(result.errors.ollama_url);
  assert.ok(result.errors.openai_key);
  assert.ok(result.errors.gemini_key);
  assert.ok(result.errors.default_port);
  assert.ok(result.errors.alt_ports);
  assert.equal(result.error, result.errors.ollama_url);
});

test("formatSettingsError formats HTTP errorDetail and 422 validation arrays", () => {
  assert.equal(
    formatSettingsError("fetch", {
      status: 500,
      statusText: "Internal Server Error",
      data: { detail: "Settings store unavailable" },
    }),
    "Could not load settings: Settings store unavailable"
  );
  assert.equal(
    formatSettingsError("save", {
      status: 422,
      statusText: "Unprocessable Entity",
      data: { detail: [{ loc: ["body", "default_port"], msg: "invalid port" }] },
    }),
    "Could not save settings: default_port: invalid port"
  );
  assert.equal(
    formatSettingsError("save", { status: 403, statusText: "", data: null }),
    "Could not save settings: HTTP 403"
  );
});

test("formatSettingsError handles network, SyntaxError, AbortError, plain string, and unknown actions", () => {
  assert.equal(
    formatSettingsError("fetch", { error: new TypeError("Failed to fetch") }),
    "Could not load settings: Could not reach the backend server."
  );
  assert.equal(
    formatSettingsError("save", { error: new SyntaxError("Unexpected token <") }),
    "Could not save settings: Invalid response from server."
  );
  const abortErr = new Error("Aborted");
  abortErr.name = "AbortError";
  assert.equal(formatSettingsError("fetch", { error: abortErr }), "");
  assert.equal(
    formatSettingsError("unknown", { error: "Disk read-only" }),
    "Settings operation failed: Disk read-only"
  );
  assert.equal(formatSettingsError("save"), "Could not save settings.");
});
