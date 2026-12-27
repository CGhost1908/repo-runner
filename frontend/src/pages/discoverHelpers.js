export const LANGUAGES = ["", "Python", "JavaScript", "TypeScript", "Go", "Rust", "Java", "C#", "Ruby", "PHP"];
export const LABELS = ["good first issue", "help wanted", "first-timers-only", "beginner"];
export const MAX_ISSUES_SHOWN = 4;
export const DEBOUNCE_MS = 600;
// GitHub search returns at most 1000 results: 10 pages of 100 issues.
export const MAX_DISCOVER_PAGE = 10;

/**
 * Trim and collapse internal whitespace for filter inputs.
 * @param {unknown} value
 * @returns {string}
 */
export function normalizeFilterText(value) {
  if (typeof value !== "string") return "";
  return value.trim().replace(/\s+/g, " ");
}

/**
 * Build URLSearchParams for /api/discover/issues from UI filters.
 * @param {{ label?: unknown, language?: unknown, query?: unknown, page?: unknown }} [filters]
 * @returns {URLSearchParams}
 */
export function buildDiscoverParams(filters = {}) {
  const safe = filters && typeof filters === "object" ? filters : {};
  const label = normalizeFilterText(safe.label) || LABELS[0];
  const language = normalizeFilterText(safe.language);
  const query = normalizeFilterText(safe.query);

  const params = new URLSearchParams({ label });
  if (language) params.append("language", language);
  if (query) params.append("q", query);
  const page = Number(safe.page);
  if (Number.isInteger(page) && page > 1) params.append("page", String(Math.min(page, MAX_DISCOVER_PAGE)));
  return params;
}

/**
 * Build the /api/discover/issues request URL from UI filters.
 * @param {{ label?: unknown, language?: unknown, query?: unknown }} [filters]
 * @returns {string}
 */
export function buildDiscoverUrl(filters = {}) {
  return `/api/discover/issues?${buildDiscoverParams(filters).toString()}`;
}

/**
 * Format repository star count safely for display.
 * @param {unknown} stars
 * @returns {string}
 */
export function formatStars(stars) {
  if (stars === null || stars === undefined || stars === "") return "—";
  if (typeof stars === "boolean") return "—";
  const num = Number(stars);
  if (!Number.isFinite(num) || num < 0) return "—";
  return Math.floor(num).toLocaleString("en-US");
}

/**
 * Format an ISO timestamp as relative days ago, safe against missing/invalid dates.
 * @param {unknown} iso
 * @param {number} [nowMs]
 * @returns {string}
 */
export function daysAgo(iso, nowMs = Date.now()) {
  if (!iso || !Number.isFinite(nowMs)) return "?";
  let ms = NaN;
  if (iso instanceof Date) {
    ms = iso.getTime();
  } else if (typeof iso === "string") {
    const trimmed = iso.trim();
    if (!trimmed) return "?";
    ms = Date.parse(trimmed);
  }
  if (!Number.isFinite(ms)) return "?";
  const days = Math.floor((nowMs - ms) / 86400000);
  return days <= 0 ? "today" : `${days}d ago`;
}

/**
 * Read a header value from Headers or a plain object (case-insensitive).
 * @param {unknown} headers
 * @param {string} name
 * @returns {string}
 */
function readHeader(headers, name) {
  if (!headers || typeof headers !== "object") return "";
  if (typeof headers.get === "function") {
    return headers.get(name) || "";
  }
  const lower = name.toLowerCase();
  for (const [k, v] of Object.entries(headers)) {
    if (k.toLowerCase() === lower && v !== undefined && v !== null) {
      return String(v);
    }
  }
  return "";
}

/**
 * Extract positive retry_after seconds from error detail or Retry-After header.
 * @param {unknown} detail
 * @param {unknown} [headers]
 * @param {number} [nowMs]
 * @returns {number}
 */
export function extractRetryAfter(detail, headers = null, nowMs = Date.now()) {
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const raw = Number(detail.retry_after);
    if (Number.isFinite(raw) && raw > 0) {
      return Math.ceil(raw);
    }
  }
  const headerVal = readHeader(headers, "Retry-After").trim();
  if (!headerVal) return 0;
  const asNum = Number(headerVal);
  if (Number.isFinite(asNum) && asNum > 0) {
    return Math.ceil(asNum);
  }
  const parsedDate = Date.parse(headerVal);
  if (Number.isFinite(parsedDate) && Number.isFinite(nowMs)) {
    const diffSec = Math.ceil((parsedDate - nowMs) / 1000);
    if (diffSec > 0) return diffSec;
  }
  return 0;
}

/**
 * Format an HTTP error response (rate-limit 403/429, JSON detail, or non-JSON text/HTML).
 * @param {{ status?: number, statusText?: string, data?: unknown, rawText?: string, headers?: unknown, nowMs?: number }} [res]
 * @returns {{ message: string, retryAfter: number }}
 */
export function parseDiscoverResponseError(res = {}) {
  const status = Number.isFinite(Number(res.status)) ? Number(res.status) : 0;
  const statusText = typeof res.statusText === "string" ? res.statusText.trim() : "";
  const data = res.data;
  const rawText = typeof res.rawText === "string" ? res.rawText.trim() : "";
  const detail = data && typeof data === "object" ? data.detail : undefined;

  let baseMsg = "";
  if (typeof detail === "string" && detail.trim()) {
    baseMsg = detail.trim();
  } else if (Array.isArray(detail) && detail.length > 0) {
    baseMsg = detail
      .map((item) => {
        if (typeof item === "string") return item;
        const msg = item?.msg ?? "";
        return msg ? String(msg) : JSON.stringify(item);
      })
      .filter(Boolean)
      .join("; ")
      .slice(0, 300);
  } else if (detail && typeof detail === "object") {
    if (typeof detail.message === "string" && detail.message.trim()) {
      baseMsg = detail.message.trim();
    } else if (Object.keys(detail).length > 0) {
      baseMsg = JSON.stringify(detail).slice(0, 300);
    }
  } else if (data && typeof data === "object" && typeof data.message === "string" && data.message.trim()) {
    baseMsg = data.message.trim();
  }

  const isRateStatus = status === 429 || status === 403;
  const retryAfter = isRateStatus ? extractRetryAfter(detail, res.headers, res.nowMs) : 0;
  const isRateLimit =
    status === 429 ||
    (status === 403 && (retryAfter > 0 || /rate.?limit|hız sınırı|abuse/i.test(baseMsg)));

  if (isRateLimit) {
    if (baseMsg) {
      return { message: baseMsg, retryAfter };
    }
    const suffix = retryAfter > 0 ? `${retryAfter} sn sonra tekrar deneyin` : `HTTP ${status}`;
    return { message: `GitHub rate limit reached (${suffix})`, retryAfter };
  }

  if (!baseMsg && rawText && (!data || typeof data !== "object")) {
    const looksHtml = /^<!doctype|^<html/i.test(rawText);
    const code = status ? `HTTP ${status}` : "HTTP error";
    const message = looksHtml
      ? `Server returned a non-JSON response (${code})`
      : `Server returned a non-JSON response (${code}): ${rawText.slice(0, 120)}`;
    return { message, retryAfter: 0 };
  }

  const fallback = statusText || (status ? `HTTP ${status}` : "HTTP error");
  return { message: baseMsg || fallback, retryAfter: 0 };
}

/**
 * Format fetch/network/parse exceptions into user-readable messages.
 * Returns "" for AbortError so callers can ignore cancelled requests.
 * @param {unknown} err
 * @returns {string}
 */
export function formatDiscoverNetworkError(err) {
  if (!err) return "Unknown network error";
  if (typeof err === "object" && err.name === "AbortError") return "";
  const rawMsg =
    typeof err === "string"
      ? err.trim()
      : typeof err === "object" && typeof err.message === "string"
        ? err.message.trim()
        : String(err);

  if (
    (typeof err === "object" && err instanceof TypeError) ||
    /failed to fetch|networkerror|load failed|fetch failed|econnrefused|network request failed/i.test(rawMsg)
  ) {
    return "Could not reach the server (network error or backend not running)";
  }
  if (
    (typeof err === "object" && err instanceof SyntaxError) ||
    /unexpected token|json dışı|non-json|not valid json/i.test(rawMsg)
  ) {
    return "The server sent an invalid (non-JSON) response";
  }
  return rawMsg || "Something went wrong";
}

/**
 * Validate that a URL uses http: or https: and return normalized href, else "".
 * @param {unknown} url
 * @returns {string}
 */
export function safeHttpUrl(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (!trimmed) return "";
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return "";
    }
    return parsed.href;
  } catch {
    return "";
  }
}

/**
 * Safely split "owner/name" into { owner, name }.
 * @param {unknown} fullName
 * @returns {{ owner: string, name: string }}
 */
export function splitRepoFullName(fullName) {
  if (typeof fullName !== "string") return { owner: "", name: "" };
  const trimmed = fullName.trim();
  const slashIdx = trimmed.indexOf("/");
  if (slashIdx <= 0 || slashIdx === trimmed.length - 1) {
    return { owner: "", name: "" };
  }
  const owner = trimmed.slice(0, slashIdx).trim();
  const name = trimmed.slice(slashIdx + 1).trim();
  if (!owner || !name || name.includes("/")) {
    return { owner: "", name: "" };
  }
  return { owner, name };
}

/**
 * Normalize a single issue item safely.
 * @param {unknown} raw
 * @returns {{ number: number, title: string, url: string, comments: number } | null}
 */
export function normalizeIssue(raw) {
  if (!raw || typeof raw !== "object") return null;
  const num = Number(raw.number);
  const number = Number.isFinite(num) && num > 0 ? Math.floor(num) : 0;
  const title = typeof raw.title === "string" && raw.title.trim() ? raw.title.trim() : "(Untitled issue)";
  const url = safeHttpUrl(raw.url);
  const commentsNum = Number(raw.comments);
  const comments = Number.isFinite(commentsNum) && commentsNum >= 0 ? Math.floor(commentsNum) : 0;
  return { number, title, url, comments };
}

/**
 * Normalize a repository entry so RepoCard never crashes on missing/null fields.
 * @param {unknown} raw
 * @returns {object | null}
 */
export function normalizeRepo(raw) {
  if (!raw || typeof raw !== "object") return null;
  let fullName = typeof raw.full_name === "string" ? raw.full_name.trim() : "";
  if (!fullName && typeof raw.owner === "string" && typeof raw.name === "string") {
    const o = raw.owner.trim();
    const n = raw.name.trim();
    if (o && n) fullName = `${o}/${n}`;
  }
  const { owner, name } = splitRepoFullName(fullName);
  const url = safeHttpUrl(raw.url);
  const language = typeof raw.language === "string" ? raw.language.trim() : "";
  const description = typeof raw.description === "string" ? raw.description.trim() : "";
  const starsNum = raw.stars === null || raw.stars === undefined || raw.stars === "" || typeof raw.stars === "boolean"
    ? NaN
    : Number(raw.stars);
  const stars = Number.isFinite(starsNum) && starsNum >= 0 ? Math.floor(starsNum) : null;
  const pushed_at = typeof raw.pushed_at === "string" && raw.pushed_at.trim() ? raw.pushed_at.trim() : null;
  const has_recipe = Boolean(raw.has_recipe);
  const sizeNum = Number(raw.size_kb);
  const size_kb = Number.isFinite(sizeNum) && sizeNum >= 0 ? Math.floor(sizeNum) : 0;
  const check = raw.check && typeof raw.check === "object" && typeof raw.check.verdict === "string"
    ? raw.check
    : null;
  const issues = Array.isArray(raw.issues)
    ? raw.issues.map(normalizeIssue).filter(Boolean)
    : [];

  return {
    full_name: fullName || (owner && name ? `${owner}/${name}` : "unknown/repo"),
    owner,
    name,
    url,
    language,
    description,
    stars,
    pushed_at,
    has_recipe,
    size_kb,
    check,
    issues,
  };
}

/**
 * Normalize an API /api/discover/issues payload into an array of safe repo objects.
 * @param {unknown} data
 * @returns {Array<object>}
 */
export function normalizeRepoList(data) {
  if (!Array.isArray(data)) return [];
  return data.map(normalizeRepo).filter(Boolean);
}

/**
 * Append a further result page: new repos go to the end, a repo seen again gains its new issues.
 * @param {Array<{ full_name: string, issues: Array<{ number: number }> }>} current
 * @param {Array<{ full_name: string, issues: Array<{ number: number }> }>} next
 * @returns {Array<object>}
 */
export function mergeRepoPages(current, next) {
  const incoming = new Map(next.map((r) => [r.full_name, r]));
  const updated = current.map((repo) => {
    const again = incoming.get(repo.full_name);
    if (!again) return repo;
    const known = new Set(repo.issues.map((i) => i.number));
    return { ...repo, issues: [...repo.issues, ...again.issues.filter((i) => !known.has(i.number))] };
  });
  const listed = new Set(current.map((r) => r.full_name));
  return [...updated, ...next.filter((r) => !listed.has(r.full_name))];
}

/**
 * @param {number} page the page just loaded
 * @param {number} reposOnPage repos that page returned
 * @returns {boolean}
 */
export function canLoadMore(page, reposOnPage) {
  return reposOnPage > 0 && page < MAX_DISCOVER_PAGE;
}
