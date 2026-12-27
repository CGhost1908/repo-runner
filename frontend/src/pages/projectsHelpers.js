import { errorDetail } from "../api/errors.js";

export const VALID_SORT_KEYS = new Set(["recent", "name_asc", "name_desc", "status", "created"]);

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

/**
 * Return display label, CSS class, and sort rank for a run status.
 * @param {unknown} status
 * @returns {{ label: string, className: string, rank: number }}
 */
export function getStatusMeta(status) {
  if (typeof status !== "string") return DEFAULT_STATUS_META;
  const key = status.trim().toUpperCase();
  if (Object.prototype.hasOwnProperty.call(STATUS_META, key)) {
    return STATUS_META[key];
  }
  return DEFAULT_STATUS_META;
}

/**
 * Format a framework identifier for badge display.
 * @param {unknown} framework
 * @returns {string}
 */
export function formatFramework(framework) {
  if (typeof framework !== "string") return "GENERIC";
  const trimmed = framework.trim();
  return trimmed ? trimmed.toUpperCase() : "GENERIC";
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
 * Normalize a single project record with safe defaults for missing/null fields.
 * Returns null for non-object items.
 * @param {unknown} project
 * @returns {object | null}
 */
export function normalizeProject(project) {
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
  const owner = typeof project.owner === "string" && project.owner.trim() ? project.owner.trim() : "Unknown";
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
  const size_bytes = typeof project.size_bytes === "number" && Number.isFinite(project.size_bytes) && project.size_bytes >= 0
    ? project.size_bytes
    : null;

  let saved_recipe = null;
  if (project.saved_recipe && typeof project.saved_recipe === "object" && !Array.isArray(project.saved_recipe)) {
    const r = project.saved_recipe;
    const rawPort = Number(r.port);
    const port = Number.isInteger(rawPort) && rawPort >= 1 && rawPort <= 65535 ? rawPort : 8000;
    saved_recipe = {
      ...r,
      port,
      run_command: typeof r.run_command === "string" ? r.run_command : "",
      install_command: typeof r.install_command === "string" ? r.install_command : undefined,
      services: Array.isArray(r.services) ? r.services : null,
      env_vars: r.env_vars && typeof r.env_vars === "object" && !Array.isArray(r.env_vars) ? r.env_vars : null,
    };
  }

  return {
    ...project,
    id: rawId || name,
    name,
    owner,
    path,
    repo_url: safeHttpUrl(project.repo_url),
    framework,
    last_run_status,
    last_run_at,
    created_at,
    size_bytes,
    saved_recipe,
  };
}

/**
 * Normalize an array of project items, dropping null/invalid entries.
 * @param {unknown} list
 * @returns {Array<object>}
 */
export function normalizeProjectList(list) {
  if (!Array.isArray(list)) return [];
  const out = [];
  for (const item of list) {
    const normalized = normalizeProject(item);
    if (normalized) out.push(normalized);
  }
  return out;
}

/**
 * Build URLSearchParams for /api/projects.
 * @param {{ sortBy?: unknown, statusFilter?: unknown }} [filters]
 * @returns {URLSearchParams}
 */
export function buildProjectsQueryParams(filters = {}) {
  const safe = filters && typeof filters === "object" ? filters : {};
  const rawSort = typeof safe.sortBy === "string" ? safe.sortBy.trim() : "";
  const sortBy = VALID_SORT_KEYS.has(rawSort) ? rawSort : "recent";
  const params = new URLSearchParams({ sort_by: sortBy });

  if (typeof safe.statusFilter === "string") {
    const status = safe.statusFilter.trim();
    if (status && status.toLowerCase() !== "all") {
      params.append("status", status);
    }
  }
  return params;
}

/**
 * Build the /api/projects request URL.
 * @param {{ sortBy?: unknown, statusFilter?: unknown }} [filters]
 * @returns {string}
 */
export function buildProjectsUrl(filters = {}) {
  return `/api/projects?${buildProjectsQueryParams(filters).toString()}`;
}

/**
 * Build the POST /api/run payload from a project's saved recipe.
 * @param {unknown} project
 * @returns {{ local_path: string, port: number, custom_run_command: string | undefined, custom_install_command: string | undefined, services: Array | null, env_vars: object | null }}
 */
export function buildDirectRunPayload(project) {
  const safe = project && typeof project === "object" ? project : {};
  const recipe = safe.saved_recipe && typeof safe.saved_recipe === "object" && !Array.isArray(safe.saved_recipe)
    ? safe.saved_recipe
    : {};
  const rawPort = Number(recipe.port);
  const port = Number.isInteger(rawPort) && rawPort >= 1 && rawPort <= 65535 ? rawPort : 8000;

  return {
    local_path: typeof safe.path === "string" ? safe.path : "",
    port,
    custom_run_command: typeof recipe.run_command === "string" && recipe.run_command ? recipe.run_command : undefined,
    custom_install_command: typeof recipe.install_command === "string" && recipe.install_command ? recipe.install_command : undefined,
    services: Array.isArray(recipe.services) ? recipe.services : null,
    env_vars: recipe.env_vars && typeof recipe.env_vars === "object" && !Array.isArray(recipe.env_vars) ? recipe.env_vars : null,
  };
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
    url += `&run_id=${encodeURIComponent(String(safeOpts.runId))}`;
  }
  const port = Number(safeOpts.port);
  if (Number.isInteger(port) && port >= 1 && port <= 65535) {
    url += `&port=${port}`;
  }
  return url;
}

/**
 * Filter projects by search query (name, owner, path) and optional status.
 * @param {unknown} projects
 * @param {unknown} searchQuery
 * @param {unknown} [statusFilter]
 * @returns {Array<object>}
 */
export function filterProjects(projects, searchQuery, statusFilter = "all") {
  if (!Array.isArray(projects)) return [];
  const q = typeof searchQuery === "string" ? searchQuery.trim().toLowerCase() : "";
  const status = typeof statusFilter === "string" ? statusFilter.trim().toUpperCase() : "ALL";
  const checkStatus = status !== "" && status !== "ALL";

  return projects.filter((p) => {
    if (!p || typeof p !== "object") return false;
    if (checkStatus) {
      const pStatus = typeof p.last_run_status === "string" ? p.last_run_status.trim().toUpperCase() : "";
      if (pStatus !== status) return false;
    }
    if (!q) return true;
    const nameMatch = typeof p.name === "string" && p.name.toLowerCase().includes(q);
    const ownerMatch = typeof p.owner === "string" && p.owner.toLowerCase().includes(q);
    const pathMatch = typeof p.path === "string" && p.path.toLowerCase().includes(q);
    return nameMatch || ownerMatch || pathMatch;
  });
}

/**
 * Sort projects deterministically without mutating the input array.
 * @param {unknown} projects
 * @param {unknown} [sortBy]
 * @returns {Array<object>}
 */
export function sortProjects(projects, sortBy = "recent") {
  if (!Array.isArray(projects)) return [];
  const key = typeof sortBy === "string" && VALID_SORT_KEYS.has(sortBy.trim()) ? sortBy.trim() : "recent";
  const items = projects.filter((p) => p && typeof p === "object");

  const byName = (a, b) => {
    const na = typeof a.name === "string" ? a.name : "";
    const nb = typeof b.name === "string" ? b.name : "";
    return na.localeCompare(nb, "en", { sensitivity: "base" });
  };
  const numField = (p, field) => (typeof p[field] === "number" && Number.isFinite(p[field]) ? p[field] : 0);

  return [...items].sort((a, b) => {
    switch (key) {
      case "name_asc":
        return byName(a, b);
      case "name_desc":
        return byName(b, a);
      case "status": {
        const ra = getStatusMeta(a.last_run_status).rank;
        const rb = getStatusMeta(b.last_run_status).rank;
        if (ra !== rb) return ra - rb;
        const ta = numField(a, "last_run_at");
        const tb = numField(b, "last_run_at");
        if (tb !== ta) return tb - ta;
        return byName(a, b);
      }
      case "created": {
        const ca = numField(a, "created_at");
        const cb = numField(b, "created_at");
        if (cb !== ca) return cb - ca;
        return byName(a, b);
      }
      case "recent":
      default: {
        const ta = numField(a, "last_run_at");
        const tb = numField(b, "last_run_at");
        if (tb !== ta) return tb - ta;
        return byName(a, b);
      }
    }
  });
}

/**
 * Format a Unix epoch timestamp (seconds) for display.
 * @param {unknown} ts
 * @returns {string}
 */
export function formatTimestamp(ts) {
  if (typeof ts !== "number" || !Number.isFinite(ts) || ts <= 0) {
    return "Never run";
  }
  try {
    const d = new Date(ts * 1000);
    if (Number.isNaN(d.getTime())) return "Unknown";
    return d.toLocaleDateString("en-US", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "Unknown";
  }
}

/**
 * Format a byte count into a human-readable size string.
 * @param {unknown} bytes
 * @returns {string}
 */
export function formatBytes(bytes) {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) {
    return "—";
  }
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unitIdx = 0;
  while (value >= 1024 && unitIdx < units.length - 1) {
    value /= 1024;
    unitIdx += 1;
  }
  return `${value.toFixed(1)} ${units[unitIdx]}`;
}

const ACTION_PREFIX = {
  fetch: "Could not load projects",
  delete: "Could not delete project",
  run: "Failed to start execution",
};

/**
 * Format HTTP or network/parse errors for Projects page actions.
 * @param {"fetch" | "delete" | "run" | string} action
 * @param {{ status?: number, statusText?: string, data?: unknown, error?: unknown }} [info]
 * @returns {string}
 */
export function formatProjectsError(action, info = {}) {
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
