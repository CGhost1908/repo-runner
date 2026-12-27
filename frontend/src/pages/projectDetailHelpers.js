import { errorDetail } from "../api/errors.js";

const STATUS_META = Object.freeze({
  SUCCESS: { label: "Success", className: "status-tag status-tag-success", rank: 0 },
  RUNNING: { label: "Running", className: "status-tag status-tag-running", rank: 1 },
  FAILED: { label: "Failed", className: "status-tag status-tag-failed", rank: 2 },
  STOPPED: { label: "Stopped", className: "status-tag status-tag-stopped", rank: 3 },
});

const DEFAULT_STATUS_META = Object.freeze({
  label: "Never Run",
  className: "status-tag status-tag-never",
  rank: 4,
});

const ACTION_PREFIX = Object.freeze({
  fetch: "Could not load project details",
  run: "Failed to start execution",
  stop: "Could not stop execution",
  delete: "Could not delete project",
  share: "Could not share recipe",
});

/**
 * Return display label, CSS class, and sort rank for a run status.
 * @param {unknown} status
 * @returns {{ label: string, className: string, rank: number }}
 */
export function getRunStatusMeta(status) {
  if (typeof status !== "string") return DEFAULT_STATUS_META;
  const key = status.trim().toUpperCase();
  if (Object.prototype.hasOwnProperty.call(STATUS_META, key)) {
    return STATUS_META[key];
  }
  return DEFAULT_STATUS_META;
}

/**
 * Extract a finite numeric timestamp from a run history entry.
 * @param {object} run
 * @returns {number}
 */
function runTimestamp(run) {
  for (const field of ["started_at", "last_run_at", "created_at", "timestamp"]) {
    const val = run[field];
    if (typeof val === "number" && Number.isFinite(val)) {
      return val;
    }
  }
  return 0;
}

/**
 * Sort run history entries newest-first, then by status rank and run id, without mutating input.
 * @param {unknown} runs
 * @returns {Array<object>}
 */
export function sortRunHistory(runs) {
  if (!Array.isArray(runs)) return [];
  const items = runs.filter((r) => r && typeof r === "object" && !Array.isArray(r));
  return [...items].sort((a, b) => {
    const ta = runTimestamp(a);
    const tb = runTimestamp(b);
    if (tb !== ta) return tb - ta;

    const ra = getRunStatusMeta(a.status ?? a.last_run_status).rank;
    const rb = getRunStatusMeta(b.status ?? b.last_run_status).rank;
    if (ra !== rb) return ra - rb;

    const ia = String(a.run_id ?? a.id ?? "");
    const ib = String(b.run_id ?? b.id ?? "");
    return ia.localeCompare(ib, "en", { sensitivity: "base" });
  });
}

/**
 * Format a Unix epoch timestamp (seconds) for created_at display.
 * @param {unknown} ts
 * @returns {string}
 */
export function formatCreatedAt(ts) {
  if (typeof ts !== "number" || !Number.isFinite(ts) || ts <= 0) {
    return "Unknown";
  }
  try {
    const d = new Date(ts * 1000);
    if (Number.isNaN(d.getTime())) return "Unknown";
    return d.toLocaleString("en-US");
  } catch {
    return "Unknown";
  }
}

/**
 * Format a Unix epoch timestamp (seconds) for last_run_at display.
 * @param {unknown} ts
 * @returns {string}
 */
export function formatLastRunAt(ts) {
  if (typeof ts !== "number" || !Number.isFinite(ts) || ts <= 0) {
    return "Never run";
  }
  try {
    const d = new Date(ts * 1000);
    if (Number.isNaN(d.getTime())) return "Unknown";
    return d.toLocaleString("en-US");
  } catch {
    return "Unknown";
  }
}

/**
 * Format a duration in seconds into a compact human-readable string.
 * @param {unknown} seconds
 * @returns {string}
 */
export function formatDuration(seconds) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) {
    return "—";
  }
  const total = Math.round(seconds);
  if (total < 60) return `${total}s`;
  const hours = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) {
    return `${hours}h ${mins}m ${secs}s`;
  }
  return `${mins}m ${secs}s`;
}

/**
 * Normalize a TCP port (1-65535 integer), returning fallback for invalid values.
 * @param {unknown} port
 * @param {number} [fallback]
 * @returns {number}
 */
export function normalizePort(port, fallback = 8000) {
  const safeFallback =
    typeof fallback === "number" && Number.isInteger(fallback) && fallback >= 1 && fallback <= 65535
      ? fallback
      : 8000;
  if (typeof port === "boolean" || port === null || port === undefined) {
    return safeFallback;
  }
  if (typeof port === "string" && port.trim() === "") {
    return safeFallback;
  }
  const num = Number(port);
  if (Number.isInteger(num) && num >= 1 && num <= 65535) {
    return num;
  }
  return safeFallback;
}

/**
 * Allow only http/https URLs; return empty string for unsafe or invalid values.
 * @param {unknown} url
 * @returns {string}
 */
export function safeHttpUrl(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (!trimmed) return "";
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return trimmed;
    }
  } catch {
    return "";
  }
  return "";
}

/**
 * Build a /runner navigation URL with encoded path and optional run_id/port.
 * @param {unknown} projectPath
 * @param {{ runId?: unknown, port?: unknown }} [options]
 * @returns {string}
 */
export function buildRunnerUrl(projectPath, options = {}) {
  const safePath = typeof projectPath === "string" ? projectPath : "";
  const safeOpts = options && typeof options === "object" ? options : {};
  let url = `/runner?path=${encodeURIComponent(safePath)}`;
  if (safeOpts.runId !== undefined && safeOpts.runId !== null && String(safeOpts.runId).trim() !== "") {
    url += `&run_id=${encodeURIComponent(String(safeOpts.runId).trim())}`;
  }
  if (safeOpts.port !== undefined && safeOpts.port !== null && typeof safeOpts.port !== "boolean") {
    const raw = typeof safeOpts.port === "string" ? safeOpts.port.trim() : safeOpts.port;
    if (raw !== "") {
      const parsed = Number(raw);
      if (Number.isInteger(parsed) && parsed >= 1 && parsed <= 65535) {
        url += `&port=${parsed}`;
      }
    }
  }
  return url;
}

/**
 * Build a localhost preview URL for a given port.
 * @param {unknown} port
 * @param {unknown} [host]
 * @returns {string}
 */
export function buildPreviewUrl(port, host = "127.0.0.1") {
  const safeHost = typeof host === "string" && host.trim() ? host.trim() : "127.0.0.1";
  const safePort = normalizePort(port, 8000);
  return `http://${safeHost}:${safePort}`;
}

/**
 * Format a framework identifier for badge display.
 * @param {unknown} framework
 * @returns {string}
 */
export function formatFrameworkBadge(framework) {
  if (typeof framework !== "string") return "GENERIC";
  const trimmed = framework.trim();
  return trimmed ? trimmed.toUpperCase() : "GENERIC";
}

/**
 * Normalize a saved_recipe object with null/missing guards for port, commands, services, and env_vars.
 * @param {unknown} recipe
 * @returns {object | null}
 */
export function normalizeSavedRecipe(recipe) {
  if (!recipe || typeof recipe !== "object" || Array.isArray(recipe)) {
    return null;
  }

  let envVars = null;
  if (recipe.env_vars && typeof recipe.env_vars === "object" && !Array.isArray(recipe.env_vars)) {
    const cleaned = {};
    for (const [k, v] of Object.entries(recipe.env_vars)) {
      if (typeof k === "string" && k.trim() && v !== undefined && v !== null) {
        cleaned[k] = typeof v === "string" ? v : String(v);
      }
    }
    envVars = cleaned;
  }

  const services = Array.isArray(recipe.services)
    ? recipe.services.filter((s) => s !== null && s !== undefined)
    : null;

  return {
    ...recipe,
    port: normalizePort(recipe.port, 8000),
    run_command: typeof recipe.run_command === "string" ? recipe.run_command : "",
    install_command: typeof recipe.install_command === "string" && recipe.install_command.trim()
      ? recipe.install_command
      : undefined,
    services,
    env_vars: envVars,
  };
}

/**
 * Normalize a project detail record with safe defaults for missing/null fields.
 * @param {unknown} project
 * @returns {object | null}
 */
export function normalizeProjectDetail(project) {
  if (!project || typeof project !== "object" || Array.isArray(project)) {
    return null;
  }

  const rawId = typeof project.id === "string"
    ? project.id.trim()
    : project.id !== null && project.id !== undefined && typeof project.id !== "object"
      ? String(project.id)
      : "";

  const rawName = typeof project.name === "string" ? project.name.trim() : "";
  const name = rawName || rawId || "Unnamed Project";
  const owner = typeof project.owner === "string" && project.owner.trim() ? project.owner.trim() : "Local";
  const path = typeof project.path === "string" ? project.path : "";
  const framework = typeof project.framework === "string" ? project.framework.trim() : "";
  const last_run_status = typeof project.last_run_status === "string"
    ? project.last_run_status.trim().toUpperCase()
    : "";

  const last_run_at = typeof project.last_run_at === "number" && Number.isFinite(project.last_run_at)
    ? project.last_run_at
    : 0;
  const created_at = typeof project.created_at === "number" && Number.isFinite(project.created_at)
    ? project.created_at
    : 0;

  return {
    ...project,
    id: rawId || name,
    name,
    owner,
    path,
    repo_url: safeHttpUrl(project.repo_url),
    framework,
    has_dockerfile: Boolean(project.has_dockerfile),
    last_run_status,
    last_run_at,
    created_at,
    saved_recipe: normalizeSavedRecipe(project.saved_recipe),
    run_history: sortRunHistory(project.run_history),
  };
}

/**
 * Build the POST /api/run payload from a project's saved recipe.
 * @param {unknown} project
 * @returns {{ local_path: string, port: number, custom_run_command: string | undefined, custom_install_command: string | undefined, services: Array | null, env_vars: object | null }}
 */
export function buildDirectRunPayload(project) {
  const safe = project && typeof project === "object" && !Array.isArray(project) ? project : {};
  const recipe = normalizeSavedRecipe(safe.saved_recipe);
  return {
    local_path: typeof safe.path === "string" ? safe.path : "",
    port: recipe ? recipe.port : 8000,
    custom_run_command: recipe && recipe.run_command ? recipe.run_command : undefined,
    custom_install_command: recipe ? recipe.install_command : undefined,
    services: recipe ? recipe.services : null,
    env_vars: recipe ? recipe.env_vars : null,
  };
}

/**
 * Format HTTP or network/parse errors for ProjectDetail actions.
 * @param {"fetch" | "run" | "stop" | "delete" | "share" | string} action
 * @param {{ status?: number, statusText?: string, data?: unknown, error?: unknown }} [info]
 * @returns {string}
 */
export function formatProjectDetailError(action, info = {}) {
  const safe = info && typeof info === "object" ? info : {};
  const prefix = Object.prototype.hasOwnProperty.call(ACTION_PREFIX, action)
    ? ACTION_PREFIX[action]
    : "Project operation failed";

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
