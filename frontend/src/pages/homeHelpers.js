import { errorDetail } from "../api/errors.js";

export const DEFAULT_HOME_STATS = Object.freeze({
  running_now: 0,
  total_runs: 0,
  saved_projects_count: 0,
  ai_engine: "Ollama",
  python_version: "3.14",
});

const STATUS_META = Object.freeze({
  SUCCESS: { label: "Success", className: "status-tag status-tag-success", showTag: true },
  RUNNING: { label: "Running", className: "status-tag status-tag-running", showTag: true },
  FAILED: { label: "Failed", className: "status-tag status-tag-failed", showTag: true },
  STOPPED: { label: "Stopped", className: "status-tag status-tag-stopped", showTag: true },
});

const DEFAULT_STATUS_META = Object.freeze({
  label: "Never Run",
  className: "status-tag status-tag-never",
  showTag: false,
});

const ACTION_PREFIX = Object.freeze({
  stats: "Could not load system statistics",
  projects: "Could not load recent projects",
  load: "Could not load dashboard data",
  launch: "Could not open project in runner",
});

const GITHUB_SEGMENT_RE = /^[A-Za-z0-9_.-]+$/;

/**
 * Normalize and validate a GitHub repository URL or owner/repo shorthand for quick start.
 * Rejects non-GitHub hosts, unsafe schemes, embedded credentials, and malformed paths.
 * @param {unknown} input
 * @returns {{ valid: boolean, url: string, owner: string, repo: string, error: string }}
 */
export function normalizeQuickStartGitHubUrl(input) {
  if (typeof input !== "string") {
    return { valid: false, url: "", owner: "", repo: "", error: "Enter a GitHub repository URL." };
  }

  const trimmed = input.trim();
  if (!trimmed) {
    return { valid: false, url: "", owner: "", repo: "", error: "Enter a GitHub repository URL." };
  }

  let candidate = trimmed;
  if (/^github\.com\//i.test(candidate)) {
    candidate = `https://${candidate}`;
  } else if (!candidate.includes("://") && /^[^/\s]+\/[^/\s]+/.test(candidate)) {
    candidate = `https://github.com/${candidate}`;
  }

  let parsed;
  try {
    parsed = new URL(candidate);
  } catch {
    return { valid: false, url: "", owner: "", repo: "", error: "Invalid GitHub repository URL." };
  }

  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return {
      valid: false,
      url: "",
      owner: "",
      repo: "",
      error: "GitHub URL must use http or https.",
    };
  }

  if (parsed.username || parsed.password) {
    return {
      valid: false,
      url: "",
      owner: "",
      repo: "",
      error: "GitHub URL must not contain embedded credentials.",
    };
  }

  const host = parsed.hostname.toLowerCase();
  if (host !== "github.com" && host !== "www.github.com") {
    return {
      valid: false,
      url: "",
      owner: "",
      repo: "",
      error: "Only github.com repository URLs are supported.",
    };
  }

  const parts = parsed.pathname.split("/").filter(Boolean);
  if (parts.length < 2) {
    return {
      valid: false,
      url: "",
      owner: "",
      repo: "",
      error: "GitHub URL must include both owner and repository name.",
    };
  }

  const owner = parts[0];
  const rawRepo = parts[1].replace(/\.git$/i, "");
  if (
    !owner ||
    !rawRepo ||
    owner === "." ||
    owner === ".." ||
    rawRepo === "." ||
    rawRepo === ".." ||
    !GITHUB_SEGMENT_RE.test(owner) ||
    !GITHUB_SEGMENT_RE.test(rawRepo)
  ) {
    return {
      valid: false,
      url: "",
      owner: "",
      repo: "",
      error: "Invalid GitHub owner or repository name.",
    };
  }

  return {
    valid: true,
    url: `https://github.com/${owner}/${rawRepo}`,
    owner,
    repo: rawRepo,
    error: "",
  };
}

/**
 * Build a runner navigation URL for a quick-start GitHub URL, or empty string if invalid.
 * @param {unknown} input
 * @returns {string}
 */
export function buildQuickStartRunnerUrl(input) {
  const normalized = normalizeQuickStartGitHubUrl(input);
  if (!normalized.valid) return "";
  return `/runner?url=${encodeURIComponent(normalized.url)}`;
}

/**
 * Coerce a value into a non-negative finite integer, or return fallback.
 * @param {unknown} value
 * @param {number} fallback
 * @returns {number}
 */
function toNonNegativeInt(value, fallback = 0) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
    return fallback;
  }
  return Math.floor(value);
}

/**
 * Normalize system stats payload with safe defaults for missing or invalid fields.
 * @param {unknown} rawStats
 * @param {unknown} [projects]
 * @returns {{ running_now: number, total_runs: number, saved_projects_count: number, ai_engine: string, python_version: string }}
 */
export function normalizeHomeStats(rawStats, projects = null) {
  const obj = rawStats && typeof rawStats === "object" && !Array.isArray(rawStats) ? rawStats : {};
  const validProjectCount = Array.isArray(projects)
    ? projects.filter((p) => p && typeof p === "object" && !Array.isArray(p)).length
    : DEFAULT_HOME_STATS.saved_projects_count;

  const hasSavedCount =
    typeof obj.saved_projects_count === "number" &&
    Number.isFinite(obj.saved_projects_count) &&
    obj.saved_projects_count >= 0;

  const aiEngine =
    typeof obj.ai_engine === "string" && obj.ai_engine.trim()
      ? obj.ai_engine.trim()
      : DEFAULT_HOME_STATS.ai_engine;

  const pythonVersion =
    typeof obj.python_version === "string" && obj.python_version.trim()
      ? obj.python_version.trim()
      : DEFAULT_HOME_STATS.python_version;

  return {
    running_now: toNonNegativeInt(obj.running_now, DEFAULT_HOME_STATS.running_now),
    total_runs: toNonNegativeInt(obj.total_runs, DEFAULT_HOME_STATS.total_runs),
    saved_projects_count: hasSavedCount
      ? Math.floor(obj.saved_projects_count)
      : validProjectCount,
    ai_engine: aiEngine,
    python_version: pythonVersion,
  };
}

/**
 * Compute summary status counts across a project list, guarding against malformed entries.
 * @param {unknown} projects
 * @returns {{ total: number, successCount: number, failedCount: number, runningCount: number, stoppedCount: number, neverRunCount: number }}
 */
export function computeProjectSummaryStats(projects) {
  const summary = {
    total: 0,
    successCount: 0,
    failedCount: 0,
    runningCount: 0,
    stoppedCount: 0,
    neverRunCount: 0,
  };
  if (!Array.isArray(projects)) return summary;

  for (const item of projects) {
    if (!item || typeof item !== "object" || Array.isArray(item)) continue;
    summary.total += 1;
    const status =
      typeof item.last_run_status === "string" ? item.last_run_status.trim().toUpperCase() : "";
    if (status === "SUCCESS") summary.successCount += 1;
    else if (status === "FAILED") summary.failedCount += 1;
    else if (status === "RUNNING") summary.runningCount += 1;
    else if (status === "STOPPED") summary.stoppedCount += 1;
    else summary.neverRunCount += 1;
  }
  return summary;
}

/**
 * Format AI engine name for uppercase stat card display.
 * @param {unknown} aiEngine
 * @returns {string}
 */
export function formatAiEngineBadge(aiEngine) {
  if (typeof aiEngine !== "string") return DEFAULT_HOME_STATS.ai_engine.toUpperCase();
  const trimmed = aiEngine.trim();
  return trimmed ? trimmed.toUpperCase() : DEFAULT_HOME_STATS.ai_engine.toUpperCase();
}

/**
 * Normalize a recent project entry with safe defaults for missing/null fields.
 * Returns null for non-object entries.
 * @param {unknown} project
 * @returns {object | null}
 */
export function normalizeRecentProject(project) {
  if (!project || typeof project !== "object" || Array.isArray(project)) {
    return null;
  }

  const rawId =
    typeof project.id === "string"
      ? project.id.trim()
      : project.id !== null && project.id !== undefined && typeof project.id !== "object"
        ? String(project.id)
        : "";

  const path = typeof project.path === "string" ? project.path.trim() : "";
  const rawName = typeof project.name === "string" ? project.name.trim() : "";
  const name = rawName || rawId || "Unnamed Project";
  const owner =
    typeof project.owner === "string" && project.owner.trim() ? project.owner.trim() : "Local";
  const framework = typeof project.framework === "string" ? project.framework.trim() : "";
  const last_run_status =
    typeof project.last_run_status === "string"
      ? project.last_run_status.trim().toUpperCase()
      : "";
  const last_run_at =
    typeof project.last_run_at === "number" &&
    Number.isFinite(project.last_run_at) &&
    project.last_run_at >= 0
      ? project.last_run_at
      : 0;
  const created_at =
    typeof project.created_at === "number" &&
    Number.isFinite(project.created_at) &&
    project.created_at >= 0
      ? project.created_at
      : 0;

  return {
    ...project,
    id: rawId || name,
    name,
    owner,
    path,
    framework,
    last_run_status,
    last_run_at,
    created_at,
  };
}

/**
 * Select and normalize up to `limit` recent projects, ordered newest-first when timestamps exist.
 * @param {unknown} projects
 * @param {number} [limit]
 * @returns {Array<object>}
 */
export function selectRecentProjects(projects, limit = 5) {
  if (!Array.isArray(projects)) return [];
  const maxItems =
    typeof limit === "number" && Number.isInteger(limit) && limit > 0 ? limit : 5;

  const normalized = [];
  for (const item of projects) {
    const clean = normalizeRecentProject(item);
    if (clean) normalized.push(clean);
  }

  const sorted = [...normalized].sort((a, b) => {
    if (b.last_run_at !== a.last_run_at) return b.last_run_at - a.last_run_at;
    if (b.created_at !== a.created_at) return b.created_at - a.created_at;
    return 0;
  });

  return sorted.slice(0, maxItems);
}

/**
 * Return display label, CSS class, and visibility flag for a project run status.
 * @param {unknown} status
 * @returns {{ label: string, className: string, showTag: boolean }}
 */
export function getHomeStatusMeta(status) {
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
export function formatFrameworkLabel(framework) {
  if (typeof framework !== "string") return "GENERIC";
  const trimmed = framework.trim();
  return trimmed ? trimmed.toUpperCase() : "GENERIC";
}

/**
 * Format a Unix epoch timestamp (seconds/ms) or ISO date string into a readable date.
 * @param {unknown} value
 * @returns {string}
 */
export function formatLastRunDate(value) {
  if (value === null || value === undefined || value === "" || typeof value === "boolean") {
    return "Never run";
  }

  let date;
  if (typeof value === "number") {
    if (!Number.isFinite(value) || value <= 0) return "Never run";
    const ms = value < 1e12 ? value * 1000 : value;
    date = new Date(ms);
  } else if (typeof value === "string") {
    const trimmed = value.trim();
    if (!trimmed) return "Never run";
    date = new Date(trimmed);
  } else {
    return "Unknown";
  }

  if (Number.isNaN(date.getTime())) return "Unknown";
  try {
    return date.toLocaleString("en-US");
  } catch {
    return "Unknown";
  }
}

/**
 * Build a runner URL for a local project path, or empty string if missing.
 * @param {unknown} projectPath
 * @returns {string}
 */
export function buildProjectRunnerUrl(projectPath) {
  if (typeof projectPath !== "string") return "";
  const trimmed = projectPath.trim();
  if (!trimmed) return "";
  return `/runner?path=${encodeURIComponent(trimmed)}`;
}

/**
 * Build a project detail URL, falling back to /projects when id is missing.
 * @param {unknown} projectId
 * @returns {string}
 */
export function buildProjectDetailUrl(projectId) {
  if (typeof projectId === "string") {
    const trimmed = projectId.trim();
    return trimmed ? `/projects/${encodeURIComponent(trimmed)}` : "/projects";
  }
  if (typeof projectId === "number" && Number.isFinite(projectId)) {
    return `/projects/${encodeURIComponent(String(projectId))}`;
  }
  return "/projects";
}

/**
 * Format HTTP, network, JSON parse, and launch errors on the Home dashboard.
 * Returns empty string for AbortError so cancelled requests stay silent.
 * @param {string} action
 * @param {{ status?: number, statusText?: string, data?: unknown, error?: unknown }} [info]
 * @returns {string}
 */
export function formatHomeError(action, info = {}) {
  const prefix = Object.prototype.hasOwnProperty.call(ACTION_PREFIX, action)
    ? ACTION_PREFIX[action]
    : "Dashboard operation failed";

  const { status, statusText = "", data, error } = info ?? {};

  if (error) {
    if (error?.name === "AbortError") return "";
    if (typeof error === "string") {
      const trimmed = error.trim();
      return trimmed ? `${prefix}: ${trimmed}` : `${prefix}.`;
    }
    if (error?.name === "SyntaxError") {
      return `${prefix}: Server returned an invalid response.`;
    }
    const errMsg = typeof error?.message === "string" ? error.message.trim() : "";
    if (
      error?.name === "TypeError" ||
      /failed to fetch|networkerror|load failed/i.test(errMsg)
    ) {
      return `${prefix}: Network error. Check that the backend is running.`;
    }
    if (errMsg) {
      return `${prefix}: ${errMsg}`;
    }
  }

  if (typeof status === "number" && status > 0) {
    return `${prefix}: ${errorDetail(data, status, statusText)}`;
  }

  return `${prefix}.`;
}
