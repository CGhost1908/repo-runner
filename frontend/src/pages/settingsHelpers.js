import { errorDetail } from "../api/errors.js";

export const DEFAULT_SETTINGS = Object.freeze({
  default_ai_engine: "ollama",
  ollama_url: "http://localhost:11434",
  openai_key: "",
  gemini_key: "",
  default_port: 8000,
  alt_ports: Object.freeze([8001, 8002, 3000, 5000]),
  preferred_env: "venv",
  workspace_dir: "",
});

const VALID_AI_ENGINES = new Set(["ollama", "openai", "gemini"]);
const VALID_PREFERRED_ENVS = new Set(["venv", "docker"]);

const ACTION_PREFIX = Object.freeze({
  fetch: "Could not load settings",
  save: "Could not save settings",
});

/**
 * Parse a TCP port number in [1, 65535], rejecting floats, booleans, and trailing chars.
 * @param {unknown} value
 * @returns {number | null}
 */
export function parseValidPort(value) {
  if (typeof value === "number") {
    if (!Number.isInteger(value) || value < 1 || value > 65535) return null;
    return value;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!/^\d+$/.test(trimmed)) return null;
    const parsed = Number.parseInt(trimmed, 10);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 65535) return null;
    return parsed;
  }
  return null;
}

/**
 * Validate the primary default port input.
 * @param {unknown} value
 * @returns {{ valid: boolean, port: number | null, error: string }}
 */
export function validatePrimaryPort(value) {
  const port = parseValidPort(value);
  if (port === null) {
    return {
      valid: false,
      port: null,
      error: "Default primary port must be an integer between 1 and 65535.",
    };
  }
  return { valid: true, port, error: "" };
}

/**
 * Parse and validate a comma-separated alternative port pool or array of ports.
 * @param {unknown} input
 * @returns {{ ports: number[], invalidTokens: string[], valid: boolean, error: string }}
 */
export function parseAltPorts(input) {
  const rawTokens = Array.isArray(input)
    ? input.map((item) => (item === null || item === undefined ? "" : String(item).trim()))
    : typeof input === "string"
      ? input.split(",").map((s) => s.trim())
      : [];

  const ports = [];
  const seen = new Set();
  const invalidTokens = [];

  for (const token of rawTokens) {
    if (!token) continue;
    const port = parseValidPort(token);
    if (port === null) {
      invalidTokens.push(token);
      continue;
    }
    if (!seen.has(port)) {
      seen.add(port);
      ports.push(port);
    }
  }

  if (invalidTokens.length > 0) {
    return {
      ports,
      invalidTokens,
      valid: false,
      error: `Alternative ports must be integers between 1 and 65535 (invalid: ${invalidTokens.join(", ")}).`,
    };
  }

  return { ports, invalidTokens: [], valid: true, error: "" };
}

/**
 * Format an alternative port array for the comma-separated text input.
 * @param {unknown} altPorts
 * @returns {string}
 */
export function formatAltPortsInput(altPorts) {
  if (!Array.isArray(altPorts)) {
    return DEFAULT_SETTINGS.alt_ports.join(", ");
  }
  return parseAltPorts(altPorts).ports.join(", ");
}

/**
 * Validate an Ollama server URL (must be http/https with a valid host and no credentials).
 * @param {unknown} value
 * @returns {{ valid: boolean, url: string, error: string }}
 */
export function validateOllamaUrl(value) {
  if (typeof value !== "string" || !value.trim()) {
    return { valid: false, url: "", error: "Ollama Server URL is required." };
  }
  const trimmed = value.trim();
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return { valid: false, url: "", error: "Ollama Server URL must be a valid http:// or https:// URL." };
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return { valid: false, url: "", error: "Ollama Server URL must use http:// or https://." };
  }
  if (!parsed.hostname) {
    return { valid: false, url: "", error: "Ollama Server URL must include a valid host." };
  }
  if (parsed.username || parsed.password) {
    return { valid: false, url: "", error: "Ollama Server URL must not contain embedded credentials." };
  }

  return { valid: true, url: trimmed.replace(/\/+$/, ""), error: "" };
}

/**
 * Mask an API key or token for safe display without exposing middle characters.
 * @param {unknown} value
 * @returns {string}
 */
export function maskApiKey(value) {
  if (typeof value !== "string") return "";
  const trimmed = value.trim();
  if (!trimmed) return "";
  if (trimmed.length <= 4) return "****";
  if (trimmed.length <= 8) return `${trimmed.slice(0, 2)}...${trimmed.slice(-2)}`;
  return `${trimmed.slice(0, 4)}...${trimmed.slice(-4)}`;
}

/**
 * Validate an optional API key/token format for supported providers.
 * @param {"openai" | "gemini" | string} provider
 * @param {unknown} value
 * @returns {{ valid: boolean, key: string, error: string }}
 */
export function validateApiKey(provider, value) {
  if (value === null || value === undefined) {
    return { valid: true, key: "", error: "" };
  }
  if (typeof value !== "string") {
    return { valid: false, key: "", error: "API key must be a text string." };
  }
  const trimmed = value.trim();
  if (!trimmed) {
    return { valid: true, key: "", error: "" };
  }
  if (/\s/.test(trimmed)) {
    return { valid: false, key: "", error: "API key must not contain whitespace." };
  }
  if (trimmed.length < 10) {
    return { valid: false, key: "", error: "API key is too short (minimum 10 characters)." };
  }
  if (provider === "openai" && !trimmed.startsWith("sk-")) {
    return { valid: false, key: "", error: "OpenAI API key must start with 'sk-'." };
  }
  if (provider === "gemini" && !trimmed.startsWith("AIza")) {
    return { valid: false, key: "", error: "Google Gemini API key must start with 'AIza'." };
  }
  return { valid: true, key: trimmed, error: "" };
}

/**
 * Normalize settings received from the backend, guarding missing, null, or wrong-typed fields.
 * @param {unknown} raw
 * @returns {{
 *   default_ai_engine: string,
 *   ollama_url: string,
 *   openai_key: string,
 *   gemini_key: string,
 *   default_port: number,
 *   alt_ports: number[],
 *   preferred_env: string,
 *   workspace_dir: string
 * }}
 */
export function normalizeSettings(raw) {
  const safe = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};

  const rawEngine = typeof safe.default_ai_engine === "string"
    ? safe.default_ai_engine.trim().toLowerCase()
    : "";
  const default_ai_engine = VALID_AI_ENGINES.has(rawEngine)
    ? rawEngine
    : DEFAULT_SETTINGS.default_ai_engine;

  const ollama_url = typeof safe.ollama_url === "string" && safe.ollama_url.trim()
    ? safe.ollama_url.trim()
    : DEFAULT_SETTINGS.ollama_url;

  const openai_key = typeof safe.openai_key === "string"
    ? safe.openai_key.trim()
    : DEFAULT_SETTINGS.openai_key;

  const gemini_key = typeof safe.gemini_key === "string"
    ? safe.gemini_key.trim()
    : DEFAULT_SETTINGS.gemini_key;

  const default_port = parseValidPort(safe.default_port) ?? DEFAULT_SETTINGS.default_port;

  const alt_ports = Array.isArray(safe.alt_ports)
    ? parseAltPorts(safe.alt_ports).ports
    : [...DEFAULT_SETTINGS.alt_ports];

  const rawEnv = typeof safe.preferred_env === "string"
    ? safe.preferred_env.trim().toLowerCase()
    : "";
  const preferred_env = VALID_PREFERRED_ENVS.has(rawEnv)
    ? rawEnv
    : DEFAULT_SETTINGS.preferred_env;

  const workspace_dir = typeof safe.workspace_dir === "string"
    ? safe.workspace_dir
    : DEFAULT_SETTINGS.workspace_dir;

  return {
    default_ai_engine,
    ollama_url,
    openai_key,
    gemini_key,
    default_port,
    alt_ports,
    preferred_env,
    workspace_dir,
  };
}

/**
 * Validate current form inputs and build a clean POST /api/settings payload.
 * @param {unknown} settings
 * @param {unknown} altPortsInput
 * @returns {{ valid: boolean, error: string, errors: Record<string, string>, payload: object | null }}
 */
export function validateAndBuildSettingsPayload(settings, altPortsInput) {
  const safe = settings && typeof settings === "object" && !Array.isArray(settings) ? settings : {};
  const normalized = normalizeSettings(safe);

  const errors = {};
  const ollamaCheck = validateOllamaUrl(safe.ollama_url);
  if (!ollamaCheck.valid) errors.ollama_url = ollamaCheck.error;

  const openaiCheck = validateApiKey("openai", safe.openai_key);
  if (!openaiCheck.valid) errors.openai_key = openaiCheck.error;

  const geminiCheck = validateApiKey("gemini", safe.gemini_key);
  if (!geminiCheck.valid) errors.gemini_key = geminiCheck.error;

  const portCheck = validatePrimaryPort(safe.default_port);
  if (!portCheck.valid) errors.default_port = portCheck.error;

  const altSource = altPortsInput !== undefined ? altPortsInput : normalized.alt_ports;
  const altCheck = parseAltPorts(altSource);
  if (!altCheck.valid) errors.alt_ports = altCheck.error;

  const firstError = Object.values(errors)[0] || "";
  if (firstError) {
    return { valid: false, error: firstError, errors, payload: null };
  }

  return {
    valid: true,
    error: "",
    errors: {},
    payload: {
      ...normalized,
      ollama_url: ollamaCheck.url,
      openai_key: openaiCheck.key,
      gemini_key: geminiCheck.key,
      default_port: portCheck.port,
      alt_ports: altCheck.ports,
    },
  };
}

/**
 * Format HTTP, network, or JSON parse errors for Settings load/save actions.
 * @param {"fetch" | "save" | string} action
 * @param {{ status?: number, statusText?: string, data?: unknown, error?: unknown }} [info]
 * @returns {string}
 */
export function formatSettingsError(action, info = {}) {
  const safe = info && typeof info === "object" ? info : {};
  const prefix = Object.prototype.hasOwnProperty.call(ACTION_PREFIX, action)
    ? ACTION_PREFIX[action]
    : "Settings operation failed";

  if (safe.error !== undefined && safe.error !== null) {
    const err = safe.error;
    if (err?.name === "AbortError") return "";
    if (err instanceof SyntaxError) {
      return `${prefix}: Invalid response from server.`;
    }
    const rawMsg = typeof err === "string" ? err : typeof err?.message === "string" ? err.message : "";
    if (err instanceof TypeError || /failed to fetch|networkerror|network request failed/i.test(rawMsg)) {
      return `${prefix}: Could not reach the backend server.`;
    }
    return rawMsg.trim() ? `${prefix}: ${rawMsg.trim()}` : `${prefix}.`;
  }

  if (typeof safe.status === "number") {
    const detail = errorDetail(safe.data, safe.status, safe.statusText);
    return detail ? `${prefix}: ${detail}` : `${prefix} (HTTP ${safe.status}).`;
  }

  return `${prefix}.`;
}
