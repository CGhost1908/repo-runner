export const SYSTEM_PORT_LIMIT = 1024;
export const MAX_PORT = 65535;
export const REPO_RUNNER_PROTECTED_PORTS = new Set([7000, 7001, 7097, 7098, 7099]);
export const VALID_CATEGORIES = new Set(["all", "repo", "external", "system"]);

/**
 * Parse a strict positive TCP port integer (1..65535).
 * @param {unknown} raw
 * @returns {number | null}
 */
export function parseValidPort(raw) {
  if (typeof raw === "number") {
    return Number.isInteger(raw) && raw >= 1 && raw <= MAX_PORT ? raw : null;
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (!/^\d+$/.test(trimmed)) return null;
    const num = Number(trimmed);
    return Number.isInteger(num) && num >= 1 && num <= MAX_PORT ? num : null;
  }
  return null;
}

/**
 * Validate user input in the pre-flight port checker.
 * @param {unknown} rawPort
 * @returns {{ valid: boolean, port: number | null, error: string }}
 */
export function validatePortInput(rawPort) {
  const port = parseValidPort(rawPort);
  if (port === null) {
    return {
      valid: false,
      port: null,
      error: "Please enter a valid port number between 1 and 65535."
    };
  }
  return { valid: true, port, error: "" };
}

/**
 * Check whether a port or port item is protected (system <1024 or Repo Runner).
 * @param {unknown} portOrItem
 * @param {Iterable<number>} [extraProtectedPorts]
 * @returns {boolean}
 */
export function isProtectedPort(portOrItem, extraProtectedPorts = []) {
  let port = null;
  if (portOrItem && typeof portOrItem === "object") {
    if (portOrItem.is_protected === true) return true;
    port = parseValidPort(portOrItem.port);
  } else {
    port = parseValidPort(portOrItem);
  }
  if (port === null) return false;
  if (port < SYSTEM_PORT_LIMIT) return true;
  if (REPO_RUNNER_PROTECTED_PORTS.has(port)) return true;
  for (const extra of extraProtectedPorts || []) {
    if (parseValidPort(extra) === port) return true;
  }
  return false;
}

/**
 * Return a human-readable protection reason or empty string if not protected.
 * @param {unknown} portOrItem
 * @param {Iterable<number>} [extraProtectedPorts]
 * @returns {string}
 */
export function getPortProtectionReason(portOrItem, extraProtectedPorts = []) {
  const port =
    portOrItem && typeof portOrItem === "object"
      ? parseValidPort(portOrItem.port)
      : parseValidPort(portOrItem);
  if (port !== null && port < SYSTEM_PORT_LIMIT) {
    return `System Protected (<${SYSTEM_PORT_LIMIT})`;
  }
  if (port !== null && REPO_RUNNER_PROTECTED_PORTS.has(port)) {
    return "Repo Runner Protected";
  }
  if (isProtectedPort(portOrItem, extraProtectedPorts)) {
    return "System Protected";
  }
  return "";
}

/**
 * Normalize a single port entry, guarding against null/missing fields.
 * @param {unknown} item
 * @returns {object | null}
 */
export function normalizePortItem(item) {
  if (!item || typeof item !== "object" || Array.isArray(item)) return null;
  const port = parseValidPort(item.port);
  if (port === null) return null;

  const rawPid = item.pid;
  const pid =
    typeof rawPid === "number" && Number.isInteger(rawPid) && rawPid >= 0
      ? rawPid
      : typeof rawPid === "string" && /^\d+$/.test(rawPid.trim())
      ? Number(rawPid.trim())
      : null;

  const category =
    typeof item.category === "string" && VALID_CATEGORIES.has(item.category.trim()) && item.category.trim() !== "all"
      ? item.category.trim()
      : "external";

  const addresses = Array.isArray(item.addresses)
    ? item.addresses.filter((addr) => typeof addr === "string" && addr.trim()).map((addr) => addr.trim())
    : [];

  const isProtected = Boolean(item.is_protected) || isProtectedPort(port);

  return {
    port,
    pid,
    process_name: typeof item.process_name === "string" && item.process_name.trim() ? item.process_name.trim() : "Unknown process",
    repo_name: typeof item.repo_name === "string" ? item.repo_name.trim() : "",
    repo_owner: typeof item.repo_owner === "string" ? item.repo_owner.trim() : "",
    label: typeof item.label === "string" ? item.label.trim() : "",
    category,
    addresses,
    command_line: typeof item.command_line === "string" ? item.command_line.trim() : "",
    is_managed: Boolean(item.is_managed),
    is_protected: isProtected
  };
}

/**
 * Normalize a list of port items, dropping invalid entries.
 * @param {unknown} ports
 * @returns {Array<object>}
 */
export function normalizePortList(ports) {
  if (!Array.isArray(ports)) return [];
  const result = [];
  for (const item of ports) {
    const normalized = normalizePortItem(item);
    if (normalized) result.push(normalized);
  }
  return result;
}

/**
 * Normalize a running repository entry, guarding against null/missing fields.
 * @param {unknown} repo
 * @returns {object | null}
 */
export function normalizeRunningRepo(repo) {
  if (!repo || typeof repo !== "object" || Array.isArray(repo)) return null;
  const port = parseValidPort(repo.port);
  if (port === null) return null;

  const rawPid = repo.pid;
  const pid =
    typeof rawPid === "number" && Number.isInteger(rawPid) && rawPid >= 0
      ? rawPid
      : typeof rawPid === "string" && /^\d+$/.test(rawPid.trim())
      ? Number(rawPid.trim())
      : null;

  return {
    port,
    pid,
    framework: typeof repo.framework === "string" && repo.framework.trim() ? repo.framework.trim() : "APP",
    repo_name: typeof repo.repo_name === "string" && repo.repo_name.trim() ? repo.repo_name.trim() : "Unnamed Repository",
    repo_owner: typeof repo.repo_owner === "string" && repo.repo_owner.trim() ? repo.repo_owner.trim() : "Local",
    process_name: typeof repo.process_name === "string" && repo.process_name.trim() ? repo.process_name.trim() : "Unknown process",
    command_line: typeof repo.command_line === "string" ? repo.command_line.trim() : "",
    workspace_path: typeof repo.workspace_path === "string" ? repo.workspace_path.trim() : "",
    workspace_id: typeof repo.workspace_id === "string" ? repo.workspace_id.trim() : "",
    run_id: typeof repo.run_id === "string" ? repo.run_id.trim() : ""
  };
}

/**
 * Normalize a list of running repositories, dropping invalid entries.
 * @param {unknown} repos
 * @returns {Array<object>}
 */
export function normalizeRunningRepoList(repos) {
  if (!Array.isArray(repos)) return [];
  const result = [];
  for (const repo of repos) {
    const normalized = normalizeRunningRepo(repo);
    if (normalized) result.push(normalized);
  }
  return result;
}

/**
 * Deterministically sort port or repo items by port ascending, then PID, then process/repo name.
 * @param {unknown} items
 * @returns {Array<object>}
 */
export function sortPortItems(items) {
  if (!Array.isArray(items)) return [];
  return items
    .filter((item) => item && typeof item === "object")
    .slice()
    .sort((a, b) => {
      const portA = parseValidPort(a.port) ?? Number.MAX_SAFE_INTEGER;
      const portB = parseValidPort(b.port) ?? Number.MAX_SAFE_INTEGER;
      if (portA !== portB) return portA - portB;

      const pidA = typeof a.pid === "number" && Number.isFinite(a.pid) ? a.pid : Number.MAX_SAFE_INTEGER;
      const pidB = typeof b.pid === "number" && Number.isFinite(b.pid) ? b.pid : Number.MAX_SAFE_INTEGER;
      if (pidA !== pidB) return pidA - pidB;

      const nameA = String(a.process_name || a.repo_name || "");
      const nameB = String(b.process_name || b.repo_name || "");
      return nameA.localeCompare(nameB, "en");
    });
}

/**
 * Filter port items by category and search query (port, PID, process, repo, owner, label).
 * @param {unknown} ports
 * @param {{ category?: unknown, query?: unknown }} [options]
 * @returns {Array<object>}
 */
export function filterPorts(ports, options = {}) {
  if (!Array.isArray(ports)) return [];
  const safeOpts = options && typeof options === "object" ? options : {};
  const category = typeof safeOpts.category === "string" && safeOpts.category.trim() ? safeOpts.category.trim() : "all";
  const query = typeof safeOpts.query === "string" ? safeOpts.query.trim().toLowerCase() : "";

  return ports.filter((item) => {
    if (!item || typeof item !== "object") return false;
    if (category !== "all" && item.category !== category) {
      return false;
    }
    if (!query) return true;

    const portStr = item.port !== null && item.port !== undefined ? String(item.port) : "";
    const pidStr = item.pid !== null && item.pid !== undefined ? String(item.pid) : "";
    const procStr = typeof item.process_name === "string" ? item.process_name.toLowerCase() : "";
    const repoStr = typeof item.repo_name === "string" ? item.repo_name.toLowerCase() : "";
    const ownerStr = typeof item.repo_owner === "string" ? item.repo_owner.toLowerCase() : "";
    const labelStr = typeof item.label === "string" ? item.label.toLowerCase() : "";

    return (
      portStr.includes(query) ||
      pidStr.includes(query) ||
      procStr.includes(query) ||
      repoStr.includes(query) ||
      ownerStr.includes(query) ||
      labelStr.includes(query)
    );
  });
}

/**
 * Format display label for a port row.
 * @param {unknown} item
 * @returns {string}
 */
export function formatPortLabel(item) {
  if (!item || typeof item !== "object") return "Unknown port";
  if (typeof item.repo_name === "string" && item.repo_name.trim()) return item.repo_name.trim();
  if (typeof item.label === "string" && item.label.trim()) return item.label.trim();
  if (typeof item.process_name === "string" && item.process_name.trim()) return item.process_name.trim();
  const port = parseValidPort(item.port);
  return port !== null ? `Port ${port}` : "Unknown port";
}

/**
 * Format process name and PID badge text safely.
 * @param {unknown} item
 * @returns {string}
 */
export function formatProcessBadge(item) {
  if (!item || typeof item !== "object") return "Unknown process";
  const name =
    typeof item.process_name === "string" && item.process_name.trim()
      ? item.process_name.trim()
      : "Unknown process";
  const hasPid = typeof item.pid === "number" && Number.isInteger(item.pid) && item.pid >= 0;
  return hasPid ? `${name} · PID ${item.pid}` : name;
}

/**
 * Format bind addresses safely for display.
 * @param {unknown} addresses
 * @returns {string}
 */
export function formatAddresses(addresses) {
  if (!Array.isArray(addresses)) return "—";
  const cleaned = addresses
    .filter((addr) => typeof addr === "string" && addr.trim())
    .map((addr) => addr.trim());
  return cleaned.length > 0 ? cleaned.join(", ") : "—";
}

/**
 * Format pre-flight /api/ports/check/{port} response into a safe status object.
 * @param {unknown} checkResult
 * @returns {{ port: number | null, inUse: boolean, isProtected: boolean, canFree: boolean, message: string } | null}
 */
export function formatPreFlightStatus(checkResult) {
  if (!checkResult || typeof checkResult !== "object" || Array.isArray(checkResult)) {
    return null;
  }
  const port = parseValidPort(checkResult.port);
  const inUse = Boolean(checkResult.in_use);
  const protectedFlag = Boolean(checkResult.is_protected) || (port !== null && isProtectedPort(port));
  const portLabel = port !== null ? String(port) : "?";

  if (!inUse) {
    return {
      port,
      inUse: false,
      isProtected: protectedFlag,
      canFree: false,
      message: `Port ${portLabel} is AVAILABLE for new applications`
    };
  }

  const procs = Array.isArray(checkResult.processes)
    ? checkResult.processes
        .filter((p) => p && typeof p === "object")
        .map((p) => {
          const name =
            typeof p.process_name === "string" && p.process_name.trim()
              ? p.process_name.trim()
              : "Unknown process";
          const hasPid = typeof p.pid === "number" && Number.isInteger(p.pid) && p.pid >= 0;
          return hasPid ? `${name} (PID ${p.pid})` : name;
        })
    : [];

  const procText = procs.length > 0 ? procs.join(", ") : "an active process";

  return {
    port,
    inUse: true,
    isProtected: protectedFlag,
    canFree: !protectedFlag && port !== null,
    message: `Port ${portLabel} is IN USE by ${procText}`
  };
}

/**
 * Extract readable text from a backend error detail payload.
 * @param {unknown} detail
 * @returns {string}
 */
function extractErrorDetail(detail) {
  if (typeof detail === "string") return detail.trim();
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((entry) => {
        if (typeof entry === "string") return entry.trim();
        if (entry && typeof entry === "object" && typeof entry.msg === "string") return entry.msg.trim();
        return "";
      })
      .filter(Boolean);
    return msgs.join("; ");
  }
  if (detail && typeof detail === "object") {
    if (typeof detail.detail === "string") return detail.detail.trim();
    if (typeof detail.message === "string") return detail.message.trim();
  }
  return "";
}

/**
 * Format HTTP or network errors during pre-flight port inspection into a user-friendly message.
 * @param {unknown} errOrStatus
 * @param {unknown} [detail]
 * @returns {string}
 */
export function formatPortCheckError(errOrStatus, detail = null) {
  if (typeof errOrStatus === "number" && Number.isFinite(errOrStatus)) {
    const detailText = extractErrorDetail(detail);
    if (detailText) return `Port check failed (HTTP ${errOrStatus}): ${detailText}`;
    if (errOrStatus >= 500) {
      return `Port check failed due to a server error (HTTP ${errOrStatus}).`;
    }
    return `Port check failed (HTTP ${errOrStatus}).`;
  }

  if (errOrStatus && typeof errOrStatus === "object") {
    const name = typeof errOrStatus.name === "string" ? errOrStatus.name : "";
    const msg = typeof errOrStatus.message === "string" ? errOrStatus.message.trim() : "";

    if (
      name === "TypeError" ||
      /failed to fetch|networkerror|load failed/i.test(msg)
    ) {
      return "Unable to reach Repo Runner backend to check port availability.";
    }
    if (name === "SyntaxError") {
      return "Received an invalid response while checking port availability.";
    }
    if (msg) {
      return `Port check failed: ${msg}`;
    }
  }

  if (typeof errOrStatus === "string" && errOrStatus.trim()) {
    return `Port check failed: ${errOrStatus.trim()}`;
  }

  return "Failed to check port availability.";
}
