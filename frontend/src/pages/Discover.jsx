import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

const LANGUAGES = ["", "Python", "JavaScript", "TypeScript", "Go", "Rust", "Java", "C#", "Ruby", "PHP"];
const LABELS = ["good first issue", "help wanted", "first-timers-only", "beginner"];
const MAX_ISSUES_SHOWN = 4;

function daysAgo(iso) {
  if (!iso) return "?";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  return days <= 0 ? "today" : `${days}d ago`;
}

function RepoCard({ repo, onRun }) {
  const shown = repo.issues.slice(0, MAX_ISSUES_SHOWN);
  const hidden = repo.issues.length - shown.length;
  return (
    <div className="project-card">
      <div className="project-card-header" style={{ minWidth: 0 }}>
        <div style={{ minWidth: 0, flex: 1 }}>
          <a className="project-title" href={repo.url} target="_blank" rel="noopener noreferrer"
             style={{ fontSize: "1.05rem" }}>
            {repo.full_name}
          </a>
          <div className="project-owner" style={{ marginTop: "4px" }}>
            {repo.language || "—"} · ★ {repo.stars.toLocaleString()} · pushed {daysAgo(repo.pushed_at)}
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
            <a className="discover-issue-link" href={issue.url} target="_blank" rel="noopener noreferrer">
              #{issue.number} {issue.title}
            </a>
            <span style={{ color: "var(--text-dim)" }}> · {issue.comments} comments</span>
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

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ label });
    if (language) params.append("language", language);
    if (submittedQuery) params.append("q", submittedQuery);
    setIsLoading(true);
    setError("");
    fetch(`/api/discover/issues?${params.toString()}`, { signal: controller.signal })
      .then(async (res) => {
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        setRepos(data);
      })
      .catch((err) => {
        if (err.name !== "AbortError") setError(err.message);
      })
      .finally(() => setIsLoading(false));
    return () => controller.abort();
  }, [language, label, submittedQuery]);

  const handleRun = (repo) => navigate(`/runner?path=${encodeURIComponent(repo.url)}`);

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
        {!isLoading && error && <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">{error}</p></div>}
        {!isLoading && !error && repos.length === 0 && (
          <div className="empty-state" style={{ gridColumn: "1/-1" }}><p className="empty-text">No matching issues.</p></div>
        )}
        {!isLoading && !error && repos.map((r) => <RepoCard key={r.full_name} repo={r} onRun={handleRun} />)}
      </div>
    </div>
  );
}
