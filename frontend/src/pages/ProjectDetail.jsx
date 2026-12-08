import React, { useState, useEffect } from "react";
import { useParams, useNavigate, useOutletContext } from "react-router-dom";
import {
  buildDirectRunPayload,
  buildRunnerUrl,
  formatCreatedAt,
  formatFrameworkBadge,
  formatLastRunAt,
  formatProjectDetailError,
  getRunStatusMeta,
  normalizePort,
  normalizeProjectDetail,
} from "./projectDetailHelpers.js";

export function ProjectDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { toast, onRefreshStats } = useOutletContext();
  const [project, setProject] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    const fetchProject = async () => {
      setLoadError("");
      try {
        const res = await fetch("/api/projects");
        if (res.ok) {
          const list = await res.json();
          const found = Array.isArray(list) ? list.find((p) => p && p.id === id) : null;
          setProject(normalizeProjectDetail(found));
        } else {
          const errData = await res.json().catch(() => ({}));
          const msg = formatProjectDetailError("fetch", {
            status: res.status,
            statusText: res.statusText,
            data: errData,
          });
          setProject(null);
          setLoadError(msg);
          toast?.show?.(msg, "error");
        }
      } catch (err) {
        console.error("Fetch project detail error:", err);
        const msg = formatProjectDetailError("fetch", { error: err });
        setProject(null);
        if (msg) {
          setLoadError(msg);
          toast?.show?.(msg, "error");
        }
      } finally {
        setLoading(false);
      }
    };
    fetchProject();
  }, [id]);

  const handleLaunch = () => {
    if (!project) return;
    navigate(buildRunnerUrl(project.path));
    toast.show("Project loaded into Runner.");
  };

  const handleDirectRun = async () => {
    if (!project) return;
    const payload = buildDirectRunPayload(project);
    const targetPort = payload.port;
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
        alert(formatProjectDetailError("run", { status: res.status, statusText: res.statusText, data: errData }));
      }
    } catch (err) {
      alert(formatProjectDetailError("run", { error: err }));
    }
  };

  const handleDelete = async () => {
    if (!project) return;
    if (!window.confirm(`Are you sure you want to delete project '${project.name}'?`)) return;
    try {
      const res = await fetch(`/api/projects/${encodeURIComponent(project.id)}`, { method: "DELETE" });
      if (res.ok) {
        toast.show("Project deleted.");
        if (onRefreshStats) onRefreshStats();
        navigate("/projects");
      } else {
        const errData = await res.json().catch(() => ({}));
        toast.show(
          formatProjectDetailError("delete", { status: res.status, statusText: res.statusText, data: errData }),
          "error"
        );
      }
    } catch (err) {
      toast.show(formatProjectDetailError("delete", { error: err }), "error");
    }
  };

  const handleShareRecipe = async () => {
    if (!project) return;
    if (!window.confirm("Share this recipe's commands publicly? Environment values are never shared, only key names.")) return;
    try {
      const res = await fetch(`/api/recipes/publish/${encodeURIComponent(project.id)}`, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (res.ok) toast.show("Recipe shared with the community.");
      else {
        toast.show(
          formatProjectDetailError("share", { status: res.status, statusText: res.statusText, data }),
          "error"
        );
      }
    } catch (err) {
      toast.show(formatProjectDetailError("share", { error: err }), "error");
    }
  };

  if (loading) {
    return (
      <div className="page-view active" style={{ padding: "40px", textAlign: "center" }}>
        <p style={{ color: "var(--text-muted)" }}>Loading project details...</p>
      </div>
    );
  }

  if (!project) {
    return (
      <div className="page-view active">
        <div
          className="card-box"
          role={loadError ? "alert" : undefined}
          style={{ maxWidth: "600px", margin: "40px auto", textAlign: "center" }}
        >
          <h2>{loadError ? "Could Not Load Project" : "Project Not Found"}</h2>
          <p style={{ color: loadError ? "var(--error-color, #f43f5e)" : "var(--text-muted)", margin: "12px 0 24px" }}>
            {loadError || `The project "${id}" could not be located in your local workspace.`}
          </p>
          <button className="btn btn-primary" onClick={() => navigate("/projects")}>
            Back to My Repos
          </button>
        </div>
      </div>
    );
  }

  const createdDate = formatCreatedAt(project.created_at);
  const lastRunDate = formatLastRunAt(project.last_run_at);
  const statusMeta = getRunStatusMeta(project.last_run_status);
  const hasRecipe = project.saved_recipe && project.saved_recipe.run_command;

  return (
    <div className="page-view active">
      <div className="section-topbar">
        <div style={{ display: "flex", alignItems: "center", gap: "16px" }}>
          <button
            className="btn btn-secondary-sm"
            onClick={() => navigate("/projects")}
            title="Back to My Repos"
          >
            ← My Repos
          </button>
          <div>
            <h2 className="section-title">{project.name}</h2>
            <p className="section-subtitle">
              Owner: <strong>{project.owner || "Local"}</strong>
              {project.repo_url && (
                <>
                  {" · "}
                  <a href={project.repo_url} target="_blank" rel="noopener noreferrer" style={{ color: "var(--accent-primary)" }}>
                    GitHub Repository
                  </a>
                </>
              )}
            </p>
          </div>
        </div>
        <div style={{ display: "flex", gap: "12px" }}>
          {hasRecipe && (
            <button
              className="btn btn-primary"
              style={{ background: "linear-gradient(135deg, #10b981 0%, #059669 100%)", borderColor: "#10b981" }}
              onClick={handleDirectRun}
            >
              Quick Run (Saved Recipe)
            </button>
          )}
          <button className="btn btn-primary" onClick={handleLaunch}>
            Open in Runner
          </button>
          {hasRecipe && project.last_run_status === "SUCCESS" && project.repo_url && (
            <button className="btn btn-secondary-sm" onClick={handleShareRecipe}>
              Share Recipe
            </button>
          )}
          <button className="btn btn-secondary-sm" style={{ color: "#ef4444" }} onClick={handleDelete}>
            Delete
          </button>
        </div>
      </div>

      <div className="settings-form-grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <div className="settings-group-card">
          <h3 className="settings-group-title">
            Repository Metadata & History
          </h3>
          <p className="settings-group-desc">File system location, execution status, and environment details</p>

          <div className="env-info-list" style={{ marginTop: "16px" }}>
            <div className="env-info-item">
              <span className="env-info-key">Project Name:</span>
              <span className="env-info-val" style={{ fontWeight: 700 }}>{project.name}</span>
            </div>
            <div className="env-info-item">
              <span className="env-info-key">Repository Owner:</span>
              <span className="env-info-val">{project.owner || "Local"}</span>
            </div>
            <div className="env-info-item">
              <span className="env-info-key">Last Execution Status:</span>
              <span className="env-info-val">
                <span className={statusMeta.className}>{statusMeta.label}</span>
              </span>
            </div>
            <div className="env-info-item">
              <span className="env-info-key">Last Run Time:</span>
              <span className="env-info-val">{lastRunDate}</span>
            </div>
            <div className="env-info-item">
              <span className="env-info-key">Detected Stack:</span>
              <span className="env-info-val">
                <span className="pill-badge pill-success">{formatFrameworkBadge(project.framework)}</span>
              </span>
            </div>
            <div className="env-info-item">
              <span className="env-info-key">Dockerfile:</span>
              <span className="env-info-val">{project.has_dockerfile ? "Detected (Docker ready)" : "None"}</span>
            </div>
            <div className="env-info-item">
              <span className="env-info-key">Created At:</span>
              <span className="env-info-val">{createdDate}</span>
            </div>
          </div>
        </div>

        <div className="settings-group-card">
          <h3 className="settings-group-title">
            Saved Execution Instructions
          </h3>
          <p className="settings-group-desc">Verified runner parameters automatically persisted from previous runs</p>

          <div className="form-row" style={{ marginTop: "16px" }}>
            <label className="form-label">Absolute Disk Path</label>
            <input type="text" className="text-input" value={project.path} readOnly />
          </div>

          <div className="form-row">
            <label className="form-label">Saved Run Command</label>
            <input
              type="text"
              className="text-input"
              value={project.saved_recipe?.run_command || "No saved instructions yet"}
              readOnly
              style={{ fontFamily: "monospace", color: project.saved_recipe?.run_command ? "#a5b4fc" : "var(--text-dim)" }}
            />
          </div>

          <div className="form-row">
            <label className="form-label">Saved Install Command</label>
            <input
              type="text"
              className="text-input"
              value={project.saved_recipe?.install_command || "pip install -r requirements.txt"}
              readOnly
              style={{ fontFamily: "monospace" }}
            />
          </div>

          <div className="form-row">
            <label className="form-label">Target Port</label>
            <input
              type="text"
              className="text-input"
              value={String(normalizePort(project.saved_recipe?.port, 8000))}
              readOnly
            />
          </div>
        </div>
      </div>
    </div>
  );
}
