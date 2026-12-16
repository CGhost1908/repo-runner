import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { listContributions, startContribution } from "../api/contribute";
import { checkRunnable } from "../api/discover";
import { ContributionPanel } from "../components/ContributionPanel";
import {
  checkBadge, contributionKey, contributionStep, formatContributeError, indexContributions, isRunnableCheck,
} from "./contributeHelpers";

import {
  DEBOUNCE_MS,
  LABELS,
  LANGUAGES,
  MAX_DISCOVER_PAGE,
  MAX_ISSUES_SHOWN,
  buildDiscoverUrl,
  canLoadMore,
  daysAgo,
  formatDiscoverNetworkError,
  formatStars,
  mergeRepoPages,
  normalizeRepoList,
  parseDiscoverResponseError,
  splitRepoFullName,
} from "./discoverHelpers";

function RunnabilityBadge({ check, isChecking, onCheck }) {
  if (isChecking) return <span className="status-tag status-tag-running">Checking…</span>;
  if (!check || check.verdict === "error") {
    return (
      <button className="btn-secondary-sm runnability-check-btn" onClick={onCheck}
              title="Clone the repo (shallow) and detect whether Repo Runner can start it">
        {check ? "Retry check" : "Check runnability"}
      </button>
    );
  }
  const badge = checkBadge(check);
  return <span className={`status-tag status-tag-${badge.tone}`} title={check.reason || ""}>{badge.label}</span>;
}

function IssueRow({ issue, record, isOpen, isLoading, error, onContribute, onToggle }) {
  const step = contributionStep(record);
  const actionLabel = isLoading ? "Preparing fork…" : step === "idle" ? "Contribute" : isOpen ? "Hide" : "Continue";
  const statusLabel = step === "done" ? "PR opened" : step === "editing" ? "In progress" : null;

  return (
    <li className={`issue-row ${isOpen ? "is-open" : ""}`}>
      <div className="issue-row-main">
        <a className="discover-issue-link" href={issue.url || undefined} target="_blank" rel="noopener noreferrer">
          <span className="issue-row-number">#{issue.number}</span> {issue.title}
        </a>
        <div className="issue-row-meta">
          <span>{issue.comments} comments</span>
          {statusLabel && <span className={`issue-row-status issue-row-status--${step}`}>{statusLabel}</span>}
        </div>
        {error && <p className="contrib-error">{error}</p>}
      </div>
      <button className="btn-secondary-sm issue-row-action" disabled={isLoading}
              onClick={step === "idle" ? onContribute : onToggle}>
        {actionLabel}
      </button>
    </li>
  );
}

const CHECK_CONCURRENCY = 2;

/**
 * One page of /api/discover/issues, normalized. Errors carry retryAfter (seconds) on a rate limit.
 * @param {{ label: string, language: string, query: string, page: number }} filters
 * @param {AbortSignal} [signal]
 * @returns {Promise<Array<object>>}
 */
async function fetchDiscoverPage(filters, signal) {
  const res = await fetch(buildDiscoverUrl(filters), { signal });
  const rawText = await res.text();
  let data = null;
  let jsonError = false;
  if (rawText) {
    try {
      data = JSON.parse(rawText);
    } catch {
      jsonError = true;
    }
  }
  if (!res.ok) {
    const parsedErr = parseDiscoverResponseError({
      status: res.status, statusText: res.statusText, data, rawText, headers: res.headers,
    });
    throw Object.assign(new Error(parsedErr.message), { retryAfter: parsedErr.retryAfter });
  }
  if (jsonError) throw new SyntaxError("The server sent an invalid (non-JSON) response");
  return normalizeRepoList(data);
}

function RepoCard({ repo, onRun, contributions, onRecord, check, isChecking, onCheck }) {
  const issues = Array.isArray(repo?.issues) ? repo.issues : [];
  const shown = issues.slice(0, MAX_ISSUES_SHOWN);
  const hidden = issues.length - shown.length;
  const { owner, name } = splitRepoFullName(repo?.full_name);
  const [ui, setUi] = useState({}); // per issue: { isLoading, error }
  const [openIssue, setOpenIssue] = useState(null);
  const setFor = (n, patch) => setUi((c) => ({ ...c, [n]: { ...c[n], ...patch } }));
  const recordFor = (n) => (owner && name ? contributions[contributionKey(owner, name, n)] : undefined);

  const handleContribute = async (issue) => {
    if (!owner || !name) {
      setFor(issue.number, { error: "Invalid repository name" });
      return;
    }
    setFor(issue.number, { isLoading: true, error: "" });
    try {
      const record = await startContribution({
        owner, repo: name, issue_number: issue.number, issue_title: issue.title,
      });
      onRecord(record);
      setOpenIssue(issue.number);
      setFor(issue.number, { isLoading: false });
    } catch (err) {
      setFor(issue.number, { isLoading: false, error: formatContributeError(err) });
    }
  };

  const openRecord = openIssue !== null ? recordFor(openIssue) : undefined;

  return (
    <div className={`project-card ${openRecord ? "project-card--wide" : ""}`}>
      <div className="project-card-header" style={{ minWidth: 0 }}>
        <div style={{ minWidth: 0, flex: 1 }}>
          <a className="project-title" href={repo.url || undefined} target="_blank" rel="noopener noreferrer"
             style={{ fontSize: "1.05rem" }}>
            {repo.full_name}
          </a>
          <div className="project-owner" style={{ marginTop: "4px" }}>
            {repo.language || "—"} · ★ {formatStars(repo.stars)} · pushed {daysAgo(repo.pushed_at)}
          </div>
        </div>
        <RunnabilityBadge check={check} isChecking={isChecking} onCheck={onCheck} />
      </div>
      {check?.reason && !isRunnableCheck(check) && <p className="runnability-reason">{check.reason}</p>}

      {repo.description && (
        <p style={{ fontSize: "0.82rem", color: "var(--text-muted)", margin: 0 }}>{repo.description}</p>
      )}

      <ul className="issue-list">
        {shown.map((issue) => (
          <React.Fragment key={issue.number}>
            <IssueRow
              issue={issue}
              record={recordFor(issue.number)}
              isOpen={openIssue === issue.number && Boolean(openRecord)}
              isLoading={Boolean(ui[issue.number]?.isLoading)}
              error={ui[issue.number]?.error}
              onContribute={() => handleContribute(issue)}
              onToggle={() => setOpenIssue((n) => (n === issue.number ? null : issue.number))}
            />
            {openIssue === issue.number && openRecord && (
              <li className="issue-panel"><ContributionPanel record={openRecord} onRecord={onRecord} /></li>
            )}
          </React.Fragment>
        ))}
        {hidden > 0 && <li className="issue-list-more">+{hidden} more issues on GitHub</li>}
      </ul>

      <div className="project-card-actions">
        <button className="btn btn-primary btn-sm flex-grow" onClick={() => onRun(repo)}>
          Run this repo
        </button>
      </div>
    </div>
  );
}

export function Discover() {
  const navigate = useNavigate();
  const [language, setLanguage] = useState("");
  const [label, setLabel] = useState(LABELS[0]);
  const [query, setQuery] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState("");
  const [repos, setRepos] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState("");
  const [cooldown, setCooldown] = useState(0);
  const timerRef = useRef(null);
  const [contributions, setContributions] = useState({});
  const [checks, setChecks] = useState({}); // full_name → runnability check result
  const [checking, setChecking] = useState({}); // full_name → true while a check runs
  const [onlyRunnable, setOnlyRunnable] = useState(false);
  const [bulk, setBulk] = useState(null); // { done, total } while "Check all" runs
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState("");
  const filtersKey = JSON.stringify([label, language, submittedQuery]);
  const filtersRef = useRef(filtersKey);
  filtersRef.current = filtersKey;

  // Saved contributions survive page reloads and server restarts; each issue row finds its own.
  useEffect(() => {
    let active = true;
    listContributions()
      .then((list) => active && setContributions(indexContributions(list)))
      .catch(() => {}); // the list is a convenience; Discover still works without it
    return () => { active = false; };
  }, []);

  const handleRecord = (record) =>
    setContributions((c) => ({ ...c, ...indexContributions([record]) }));

  const stopTimer = () => {
    if (timerRef.current) clearInterval(timerRef.current);
    timerRef.current = null;
  };

  const startCooldown = (seconds) => {
    stopTimer();
    setCooldown(seconds);
    timerRef.current = setInterval(() => {
      setCooldown((n) => {
        if (n <= 1) {
          stopTimer();
          return 0;
        }
        return n - 1;
      });
    }, 1000);
  };

  useEffect(() => stopTimer, []);

  useEffect(() => {
    if (cooldown > 0) return undefined; // wait out GitHub's rate limit before sending new requests
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setIsLoading(true);
      setError("");
      setMoreError("");
      fetchDiscoverPage({ label, language, query: submittedQuery, page: 1 }, controller.signal)
        .then((list) => {
          setRepos(list);
          setPage(1);
          setHasMore(canLoadMore(1, list.length));
        })
        .catch((err) => {
          if (err.retryAfter > 0) startCooldown(err.retryAfter);
          const msg = formatDiscoverNetworkError(err);
          if (msg) setError(msg);
        })
        .finally(() => setIsLoading(false));
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [language, label, submittedQuery, cooldown > 0]);

  // Next result page from GitHub, appended to the list; filters stay as they are.
  const loadMore = async () => {
    const next = page + 1;
    const requestedFor = filtersKey;
    setIsLoadingMore(true);
    setMoreError("");
    try {
      const list = await fetchDiscoverPage({ label, language, query: submittedQuery, page: next });
      if (filtersRef.current !== requestedFor) return; // filters changed while loading: drop the late page
      setRepos((current) => mergeRepoPages(current, list));
      setPage(next);
      setHasMore(canLoadMore(next, list.length));
    } catch (err) {
      setMoreError(err.retryAfter > 0
        ? `GitHub rate limit reached. Try again in ${err.retryAfter}s.`
        : formatDiscoverNetworkError(err) || "Could not load more repos.");
    } finally {
      setIsLoadingMore(false);
    }
  };

  const checkFor = (repo) =>
    checks[repo.full_name] || repo.check || (repo.has_recipe ? { verdict: "verified" } : null);

  const runCheck = async (repo) => {
    setChecking((c) => ({ ...c, [repo.full_name]: true }));
    try {
      const result = await checkRunnable(repo);
      setChecks((c) => ({ ...c, [repo.full_name]: result }));
    } catch (err) {
      setChecks((c) => ({ ...c, [repo.full_name]: { verdict: "error", reason: formatContributeError(err) } }));
    } finally {
      setChecking((c) => ({ ...c, [repo.full_name]: false }));
    }
  };

  const unchecked = repos.filter((r) => {
    const ch = checkFor(r);
    return !ch || ch.verdict === "error";
  });

  const checkAll = async () => {
    const queue = [...unchecked];
    let done = 0;
    setBulk({ done, total: queue.length });
    const worker = async () => {
      while (queue.length) {
        await runCheck(queue.shift());
        done += 1;
        setBulk({ done, total: queue.length + done });
      }
    };
    await Promise.all(Array.from({ length: CHECK_CONCURRENCY }, worker));
    setBulk(null);
  };

  const visibleRepos = onlyRunnable ? repos.filter((r) => isRunnableCheck(checkFor(r))) : repos;

  const handleRun = (repo) => {
    if (!repo?.url) return;
    navigate(`/runner?path=${encodeURIComponent(repo.url)}`);
  };

  return (
    <div className="page-view active">
      <div className="section-topbar">
        <div>
          <h2 className="section-title">DISCOVER</h2>
          <p className="section-subtitle">Open-source repos with beginner-friendly issues, ready to run</p>
        </div>
      </div>

      <div className="repos-toolbar">
        <form className="repos-search-box" onSubmit={(e) => { e.preventDefault(); setSubmittedQuery(query); }}>
          <input
            type="text"
            className="repos-search-input"
            placeholder="Keyword (e.g. docs, cli, api) — press Enter"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </form>
        <div className="repos-filter-group">
          {LABELS.map((l) => (
            <button key={l} className={`filter-btn ${label === l ? "active" : ""}`} onClick={() => setLabel(l)}>
              {l}
            </button>
          ))}
        </div>
        <select className="sort-select" value={language} onChange={(e) => setLanguage(e.target.value)}
                aria-label="Language">
          {LANGUAGES.map((l) => <option key={l} value={l}>{l || "All languages"}</option>)}
        </select>
      </div>

      <div className="runnability-bar">
        <div className="runnability-bar-text">
          <strong>Can I run it?</strong> Repo Runner clones each repo (shallow) and detects its stack, so you only
          pick issues in projects that start with one click.
        </div>
        <div className="runnability-bar-actions">
          <label className="contrib-confirm">
            <input type="checkbox" checked={onlyRunnable} onChange={(e) => setOnlyRunnable(e.target.checked)} />
            Only runnable
          </label>
          <button className="btn btn-primary btn-sm" disabled={Boolean(bulk) || unchecked.length === 0 || isLoading}
                  onClick={checkAll}>
            {bulk ? `Checking ${bulk.done} of ${bulk.total}…` : `Check ${unchecked.length} repos`}
          </button>
        </div>
      </div>

      <div className="projects-grid">
        {isLoading && <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">Searching GitHub…</p></div>}
        {!isLoading && cooldown > 0 && (
          <div className="empty-state" style={{ gridColumn: "1/-1" }}>
            <p className="empty-text">GitHub rate limit reached. Trying again in {cooldown}s</p>
          </div>
        )}
        {!isLoading && cooldown === 0 && error && <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">{error}</p></div>}
        {!isLoading && cooldown === 0 && !error && repos.length === 0 && (
          <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">No matching issues.</p></div>
        )}
        {!isLoading && cooldown === 0 && !error && repos.length > 0 && visibleRepos.length === 0 && (
          <div className="empty-state" style={{ gridColumn: "1/-1" }}>
            <p className="empty-text">No runnable repos checked yet. Check the list, or turn off "Only runnable".</p>
          </div>
        )}
        {!isLoading && cooldown === 0 && !error && visibleRepos.map((r, idx) => (
          <RepoCard key={r.full_name || r.url || idx} repo={r} onRun={handleRun}
                    contributions={contributions} onRecord={handleRecord}
                    check={checkFor(r)} isChecking={Boolean(checking[r.full_name])}
                    onCheck={() => runCheck(r)} />
        ))}
      </div>

      {!isLoading && cooldown === 0 && !error && repos.length > 0 && (
        <div className="discover-more">
          <span className="discover-more-count">
            {repos.length} repos · {page} of {MAX_DISCOVER_PAGE} pages
            {onlyRunnable && ` · ${visibleRepos.length} runnable shown`}
          </span>
          {hasMore ? (
            <button className="btn-secondary-sm" disabled={isLoadingMore} onClick={loadMore}>
              {isLoadingMore ? "Loading…" : "Load more"}
            </button>
          ) : (
            <span className="discover-more-count">No more results</span>
          )}
          {moreError && <p className="contrib-error">{moreError}</p>}
        </div>
      )}
    </div>
  );
}
