import React, { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { startContribution } from "../api/contribute";
import { PrConfirmCard } from "../components/PrConfirmCard";

import {
  DEBOUNCE_MS,
  LABELS,
  LANGUAGES,
  MAX_ISSUES_SHOWN,
  buildDiscoverUrl,
  daysAgo,
  formatDiscoverNetworkError,
  formatStars,
  normalizeRepoList,
  parseDiscoverResponseError,
  splitRepoFullName,
} from "./discoverHelpers";

function RepoCard({ repo, onRun }) {
  const issues = Array.isArray(repo?.issues) ? repo.issues : [];
  const shown = issues.slice(0, MAX_ISSUES_SHOWN);
  const hidden = issues.length - shown.length;
  const [contrib, setContrib] = useState({}); // keyed by issue number
  const setFor = (n, patch) => setContrib((c) => ({ ...c, [n]: { ...c[n], ...patch } }));

  const handleContribute = async (issue) => {
    const { owner, name } = splitRepoFullName(repo?.full_name);
    if (!owner || !name) {
      setFor(issue.number, { loading: false, error: "Geçersiz depo adı" });
      return;
    }
    setFor(issue.number, { loading: true, error: "", result: null, preview: false });
    try {
      const result = await startContribution({
        owner, repo: name, issue_number: issue.number, issue_title: issue.title,
      });
      setFor(issue.number, { loading: false, result });
    } catch (err) {
      const msg = err.status === 401 ? "GITHUB_TOKEN ayarlayın ya da gh auth login çalıştırın" : err.detail || err.message;
      setFor(issue.number, { loading: false, error: msg });
    }
  };

  return (
    <div className="project-card">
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
        {repo.has_recipe
          ? <span className="status-tag status-tag-success">Recipe</span>
          : <span className="status-tag status-tag-never">Untested</span>}
      </div>

      {repo.description && (
        <p style={{ fontSize: "0.82rem", color: "var(--text-muted)", margin: "8px 0" }}>{repo.description}</p>
      )}

      <ul style={{ listStyle: "none", padding: 0, margin: "8px 0", display: "grid", gap: "6px" }}>
        {shown.map((issue) => (
          <li key={issue.number} style={{ fontSize: "0.82rem" }}>
            <a className="discover-issue-link" href={issue.url || undefined} target="_blank" rel="noopener noreferrer">
              #{issue.number} {issue.title}
            </a>
            <span style={{ color: "var(--text-dim)" }}> · {issue.comments} comments</span>{" "}
            <button className="btn btn-sm" disabled={contrib[issue.number]?.loading}
                    onClick={() => handleContribute(issue)}>
              {contrib[issue.number]?.loading ? "Hazırlanıyor…" : "Katkı yap"}
            </button>
            {contrib[issue.number]?.error && (
              <div style={{ color: "var(--text-muted)", marginTop: "4px" }}>{contrib[issue.number].error}</div>
            )}
            {contrib[issue.number]?.result && (
              <div style={{ marginTop: "4px", color: "var(--text-muted)" }}>
                <div>Klasör: {contrib[issue.number].result.path}</div>
                <div>Branch: {contrib[issue.number].result.branch}</div>
                {!contrib[issue.number].preview && (
                  <button className="btn btn-sm" onClick={() => setFor(issue.number, { preview: true })}>
                    Değişiklikleri yaptım, önizle
                  </button>
                )}
                {contrib[issue.number].preview && (
                  <PrConfirmCard contributionId={contrib[issue.number].result.id}
                                 onClose={() => setFor(issue.number, { preview: false })} />
                )}
              </div>
            )}
          </li>
        ))}
        {hidden > 0 && <li style={{ fontSize: "0.78rem", color: "var(--text-dim)" }}>+{hidden} more</li>}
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
    const url = buildDiscoverUrl({ label, language, query: submittedQuery });
    const timer = setTimeout(() => {
      setIsLoading(true);
      setError("");
      fetch(url, { signal: controller.signal })
        .then(async (res) => {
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
              status: res.status,
              statusText: res.statusText,
              data,
              rawText,
              headers: res.headers,
            });
            if (parsedErr.retryAfter > 0) startCooldown(parsedErr.retryAfter);
            throw new Error(parsedErr.message);
          }
          if (jsonError) {
            throw new SyntaxError("Sunucudan geçersiz (JSON dışı) yanıt alındı");
          }
          setRepos(normalizeRepoList(data));
        })
        .catch((err) => {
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

      <div className="projects-grid">
        {isLoading && <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">Searching GitHub…</p></div>}
        {!isLoading && cooldown > 0 && (
          <div className="empty-state" style={{ gridColumn: "1/-1" }}>
            <p className="empty-text">GitHub hız sınırı — {cooldown} sn sonra tekrar dene</p>
          </div>
        )}
        {!isLoading && cooldown === 0 && error && <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">{error}</p></div>}
        {!isLoading && cooldown === 0 && !error && repos.length === 0 && (
          <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">No matching issues.</p></div>
        )}
        {!isLoading && cooldown === 0 && !error && repos.map((r, idx) => <RepoCard key={r.full_name || r.url || idx} repo={r} onRun={handleRun} />)}
      </div>
    </div>
  );
}
