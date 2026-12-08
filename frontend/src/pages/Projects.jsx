import React, { useState, useEffect } from "react";
import { useNavigate, useOutletContext } from "react-router-dom";
import {
  buildDirectRunPayload,
  buildProjectsUrl,
  buildRunnerUrl,
  filterProjects,
  formatFramework,
  formatProjectsError,
  formatTimestamp,
  getStatusMeta,
  normalizeProjectList,
  sortProjects,
} from "./projectsHelpers.js";

export function Projects() {
  const navigate = useNavigate();
  const { toast, onRefreshStats } = useOutletContext();
  const [projects, setProjects] = useState([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [sortBy, setSortBy] = useState("recent");
  const [statusFilter, setStatusFilter] = useState("all");
  const [loadError, setLoadError] = useState("");

  const fetchProjects = async () => {
    setLoadError("");
    try {
      const res = await fetch(buildProjectsUrl({ sortBy, statusFilter }));
      if (res.ok) {
        const data = await res.json();
        setProjects(normalizeProjectList(data));
      } else {
        const errData = await res.json().catch(() => ({}));
        setLoadError(formatProjectsError("fetch", { status: res.status, statusText: res.statusText, data: errData }));
      }
    } catch (err) {
      console.error("Fetch projects error:", err);
      const msg = formatProjectsError("fetch", { error: err });
      if (msg) setLoadError(msg);
    }
  };

  useEffect(() => {
    fetchProjects();
  }, [sortBy, statusFilter]);

  const handleDelete = async (project) => {
    const displayName = project.name || project.id;
    if (!window.confirm(`Are you sure you want to delete '${displayName}' and its workspace?`)) return;
    try {
      const res = await fetch(`/api/projects/${encodeURIComponent(project.id)}`, { method: "DELETE" });
      if (res.ok) {
        toast.show(`Project '${displayName}' deleted.`);
        fetchProjects();
        if (onRefreshStats) onRefreshStats();
      } else {
        const errData = await res.json().catch(() => ({}));
        alert(formatProjectsError("delete", { status: res.status, statusText: res.statusText, data: errData }));
      }
    } catch (err) {
      alert(formatProjectsError("delete", { error: err }));
    }
  };

  const handleLaunch = (projectPath) => {
    navigate(buildRunnerUrl(projectPath));
    toast.show("Project loaded into Runner.");
  };

  const handleDirectRun = async (project) => {
    const payload = buildDirectRunPayload(project);
    const targetPort = payload.port;
    try {
      const checkRes = await fetch(`/api/ports/check/${targetPort}`);
      if (checkRes.ok) {
        const checkData = await checkRes.json();
        if (checkData.in_use) {
          toast.show(`Port ${targetPort} is currently occupied. Please free it or switch ports first.`);
          navigate(buildRunnerUrl(project.path, { port: targetPort }));
          return;
        }
      }
    } catch (_) {}

    toast.show(`Starting '${project.name}' with saved instructions...`);

    try {
      const res = await fetch("/api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });

      if (res.ok) {
        const data = await res.json();
        navigate(buildRunnerUrl(project.path, { runId: data.run_id, port: targetPort }));
      } else {
        const errData = await res.json().catch(() => ({}));
        alert(formatProjectsError("run", { status: res.status, statusText: res.statusText, data: errData }));
      }
    } catch (err) {
      alert(formatProjectsError("run", { error: err }));
    }
  };

  const filteredProjects = sortProjects(filterProjects(projects, searchQuery), sortBy);

  const renderStatusBadge = (status) => {
    const meta = getStatusMeta(status);
    return <span className={meta.className}>{meta.label}</span>;
  };

  return (
    <div className="page-view active">
      <div className="section-topbar">
        <div>
          <h2 className="section-title">MY REPOS</h2>
          <p className="section-subtitle">Executed and configured repositories</p>
        </div>
        <button className="btn btn-secondary-sm" onClick={fetchProjects}>
          Refresh List
        </button>
      </div>

      {/* Toolbar: Search, Filters, Sorting */}
      <div className="repos-toolbar">
        <div className="repos-search-box">
          <input
            type="text"
            className="repos-search-input"
            placeholder="Search repository name or owner..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
        </div>

        <div className="repos-filter-group">
          <button
            className={`filter-btn ${statusFilter === "all" ? "active" : ""}`}
            onClick={() => setStatusFilter("all")}
          >
            All ({projects.length})
          </button>
          <button
            className={`filter-btn ${statusFilter === "SUCCESS" ? "active" : ""}`}
            onClick={() => setStatusFilter("SUCCESS")}
          >
            Success
          </button>
          <button
            className={`filter-btn ${statusFilter === "FAILED" ? "active" : ""}`}
            onClick={() => setStatusFilter("FAILED")}
          >
            Failed
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <span style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>Sort by:</span>
          <select
            className="sort-select"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
          >
            <option value="recent">Recently Run</option>
            <option value="name_asc">Name (A - Z)</option>
            <option value="name_desc">Name (Z - A)</option>
            <option value="status">Status (Success First)</option>
            <option value="created">Created Date</option>
          </select>
        </div>
      </div>

      {/* Load Error Banner */}
      {loadError && (
        <div
          role="alert"
          className="empty-state"
          style={{ padding: "14px 18px", marginBottom: "16px", borderColor: "var(--error-color, #f43f5e)" }}
        >
          <p className="empty-text" style={{ color: "var(--error-color, #f43f5e)", margin: 0 }}>
            {loadError}
          </p>
        </div>
      )}

      {/* Projects Grid */}
      <div className="projects-grid">
        {filteredProjects.length === 0 ? (
          <div className="empty-state" style={{ gridColumn: "1/-1", padding: "48px 24px" }}>
            <p className="empty-text">
              {searchQuery ? "No repositories match your search criteria." : "No executed repositories found. Start from the Runner tab."}
            </p>
          </div>
        ) : (
          filteredProjects.map((p) => {
            const hasRecipe = p.saved_recipe && p.saved_recipe.run_command;
            return (
              <div key={p.id} className="project-card">
                {/* Header: Project Name & Framework */}
                <div
                  className="project-card-header"
                  style={{ cursor: "pointer", minWidth: 0 }}
                  onClick={() => navigate(`/projects/${encodeURIComponent(p.id)}`)}
                >
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <span className="project-title" style={{ fontSize: "1.05rem" }}>
                      {p.name}
                    </span>
                    {/* Repo Owner Subtitle */}
                    <div className="project-owner" style={{ marginTop: "4px" }}>
                      <span style={{ color: "var(--text-dim)", marginRight: "4px" }}>Owner:</span>
                      {p.repo_url ? (
                        <a
                          href={p.repo_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(e) => e.stopPropagation()}
                        >
                          {p.owner}
                        </a>
                      ) : (
                        <span>{p.owner}</span>
                      )}
                    </div>
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: "6px" }}>
                    <span className="project-badge">{formatFramework(p.framework)}</span>
                    {renderStatusBadge(p.last_run_status)}
                  </div>
                </div>

                {/* Execution Info */}
                <div className="project-time-info">
                  <span>Last Run: <strong>{formatTimestamp(p.last_run_at)}</strong></span>
                </div>

                {/* Saved Recipe Box */}
                {hasRecipe ? (
                  <div className="project-recipe-box" title={`Saved Command: ${p.saved_recipe.run_command}`}>
                    <span style={{ color: "var(--accent-primary)", fontWeight: 700 }}>SAVED:</span>
                    <span>{p.saved_recipe.run_command}</span>
                  </div>
                ) : (
                  <div className="project-path" title={p.path}>
                    {p.path}
                  </div>
                )}

                {/* Action Buttons */}
                <div className="project-card-actions">
                  {hasRecipe ? (
                    <button
                      className="btn btn-primary btn-sm flex-grow"
                      onClick={() => handleDirectRun(p)}
                      title="Launch directly using saved instructions"
                    >
                      Quick Run (:{p.saved_recipe.port || 8000})
                    </button>
                  ) : (
                    <button
                      className="btn btn-primary btn-sm flex-grow"
                      onClick={() => handleLaunch(p.path)}
                      title="Configure and run in Runner"
                    >
                      Configure & Run
                    </button>
                  )}
                  <button
                    className="btn btn-secondary-sm"
                    onClick={() => navigate(`/projects/${encodeURIComponent(p.id)}`)}
                  >
                    Details
                  </button>
                  <button
                    className="btn btn-secondary-sm"
                    style={{ color: "#f43f5e" }}
                    onClick={() => handleDelete(p)}
                  >
                    Delete
                  </button>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
