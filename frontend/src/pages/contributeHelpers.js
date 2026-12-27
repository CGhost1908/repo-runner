// Pure helpers for the Discover contribution flow (fork → edit → pull request).

/**
 * @param {string} owner
 * @param {string} repo
 * @param {number|string} issueNumber
 * @returns {string}
 */
export function contributionKey(owner, repo, issueNumber) {
  return `${owner}/${repo}#${issueNumber}`;
}

/**
 * Index saved contribution records by "owner/repo#issue" so each issue row can find its own.
 * @param {unknown} records
 * @returns {Record<string, object>}
 */
export function indexContributions(records) {
  if (!Array.isArray(records)) return {};
  return records.reduce((acc, rec) => {
    if (!rec || typeof rec !== "object") return acc;
    const { owner, repo, issue_number: n } = rec;
    if (!owner || !repo || n === undefined || n === null) return acc;
    return { ...acc, [contributionKey(owner, repo, n)]: rec };
  }, {});
}

/**
 * Which step the issue row should show.
 * idle: not started · editing: fork and branch ready, waiting for code changes · done: PR opened
 * @param {{ status?: string, pr_url?: string } | undefined} record
 * @returns {"idle" | "editing" | "done"}
 */
export function contributionStep(record) {
  if (!record) return "idle";
  if (record.status === "pr_opened" && record.pr_url) return "done";
  return "editing";
}

/**
 * @param {unknown} err
 * @returns {string}
 */
export function formatContributeError(err) {
  if (!err || typeof err !== "object") return "Something went wrong";
  if (err.status === 401) {
    return "Sign in to GitHub first: run `gh auth login` or set GITHUB_TOKEN.";
  }
  return err.detail || err.message || "Something went wrong";
}

const BADGES = {
  verified: { label: "Verified", tone: "success", withFramework: true },
  runnable: { label: "Runnable", tone: "running", withFramework: true },
  out_of_scope: { label: "Not runnable", tone: "failed", withFramework: true },
  unknown: { label: "Needs setup", tone: "stopped" },
  too_large: { label: "Too large to check", tone: "never" },
  error: { label: "Check failed", tone: "failed" },
};

/**
 * Discover badge for a runnability check result.
 * @param {{ verdict?: string, framework?: string } | null | undefined} check
 * @returns {{ label: string, tone: string }}
 */
export function checkBadge(check) {
  const badge = check && BADGES[check.verdict];
  if (!badge) return { label: "Not checked", tone: "never" };
  const label = badge.withFramework && check.framework ? `${badge.label} · ${check.framework}` : badge.label;
  return { label, tone: badge.tone };
}

/**
 * @param {{ verdict?: string } | null | undefined} check
 * @returns {boolean}
 */
export function isRunnableCheck(check) {
  return check?.verdict === "verified" || check?.verdict === "runnable";
}

const VERIFICATION_TEXT = {
  passed: "The project ran and passed its health check after your last change.",
  stale: "You changed files after the last successful run. Run it again to make sure it still works.",
  failed: "The last run failed. Fix it, or confirm below that you want to send the PR anyway.",
  never: "You have not run the project yet. Run it once to check your change works.",
};

/**
 * @param {{ status?: string } | null | undefined} verification
 * @returns {{ ok: boolean, text: string }}
 */
export function verificationNotice(verification) {
  const status = verification?.status;
  return { ok: status === "passed", text: VERIFICATION_TEXT[status] || VERIFICATION_TEXT.never };
}

/**
 * @param {string} path
 * @returns {string}
 */
export function runnerUrlForPath(path) {
  return `/runner?path=${encodeURIComponent(path)}`;
}
