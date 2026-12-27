import React, { useState, useEffect } from "react";
import { useNavigate, useOutletContext } from "react-router-dom";
import {
  validatePortInput,
  normalizePortList,
  normalizeRunningRepoList,
  sortPortItems,
  filterPorts,
  formatPortLabel,
  formatProcessBadge,
  formatAddresses,
  formatPreFlightStatus,
  formatPortCheckError,
  isProtectedPort,
  getPortProtectionReason
} from "./activePortsHelpers.js";

export function ActivePorts() {
  const navigate = useNavigate();
  const { toast, portsData, onRefreshPorts, onFreePort, freeingPortNum } = useOutletContext();

  const [filterCategory, setFilterCategory] = useState("all"); // all, repo, external, system
  const [searchQuery, setSearchQuery] = useState("");
  const [customPort, setCustomPort] = useState("");
  const [customCheck, setCustomCheck] = useState(null);
  const [checkError, setCheckError] = useState("");
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    if (onRefreshPorts) onRefreshPorts();
  }, []);

  const runningRepos = sortPortItems(normalizeRunningRepoList(portsData?.running_repos));
  const allPorts = sortPortItems(normalizePortList(portsData?.ports));
  const suggestedFreePort = portsData?.suggested_free_port || 8000;

  const handleInspectPort = async (e) => {
    e.preventDefault();
    const validation = validatePortInput(customPort);
    if (!validation.valid) {
      setCustomCheck(null);
      setCheckError(validation.error);
      if (toast) toast.show(validation.error);
      return;
    }
    setCheckError("");
    setChecking(true);
    try {
      const res = await fetch(`/api/ports/check/${validation.port}`);
      const rawText = await res.text();
      let payload = null;
      if (rawText) {
        try {
          payload = JSON.parse(rawText);
        } catch (parseErr) {
          if (res.ok) throw parseErr;
        }
      }
      if (!res.ok) {
        const msg = formatPortCheckError(res.status, payload?.detail ?? (rawText || null));
        setCustomCheck(null);
        setCheckError(msg);
        if (toast) toast.show(msg);
        return;
      }
      setCustomCheck(payload);
    } catch (err) {
      const msg = formatPortCheckError(err);
      setCustomCheck(null);
      setCheckError(msg);
      if (toast) toast.show(msg);
    } finally {
      setChecking(false);
    }
  };

  const filteredPorts = filterPorts(allPorts, {
    category: filterCategory,
    query: searchQuery
  });
  const preFlightStatus = formatPreFlightStatus(customCheck);

  return (
    <div className="page-view active">
      <div className="projects-header">
        <div>
          <h2 className="section-title">ACTIVE REPOS & PORTS</h2>
          <p className="section-subtitle">
            Real-time monitoring and conflict resolution for running repositories and local TCP ports (3000 - 9999).
          </p>
        </div>

        <div className="projects-controls">
          <button className="btn btn-secondary" onClick={onRefreshPorts}>
            Refresh Status
          </button>
          <button
            className="btn btn-primary"
            onClick={() => navigate(`/runner?port=${suggestedFreePort}`)}
          >
            Launch on Next Free Port ({suggestedFreePort})
          </button>
        </div>
      </div>

      {/* Summary Metrics Row */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
          gap: "14px",
          marginBottom: "22px"
        }}
      >
        <div className="runner-config-card" style={{ padding: "16px 20px", marginBottom: 0 }}>
          <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", textTransform: "uppercase", fontWeight: 700 }}>
            Running Repositories
          </div>
          <div style={{ fontSize: "1.7rem", fontWeight: 800, color: "#10b981", marginTop: "4px" }}>
            {runningRepos.length}
          </div>
        </div>

        <div className="runner-config-card" style={{ padding: "16px 20px", marginBottom: 0 }}>
          <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", textTransform: "uppercase", fontWeight: 700 }}>
            Total Active Ports
          </div>
          <div style={{ fontSize: "1.7rem", fontWeight: 800, color: "#38bdf8", marginTop: "4px" }}>
            {allPorts.length}
          </div>
        </div>

        <div className="runner-config-card" style={{ padding: "16px 20px", marginBottom: 0 }}>
          <div style={{ fontSize: "0.72rem", color: "var(--text-muted)", textTransform: "uppercase", fontWeight: 700, fontFamily: "var(--font-mono)" }}>
            Next Free User Port
          </div>
          <div style={{ fontSize: "1.7rem", fontWeight: 800, color: "#00e599", marginTop: "4px", fontFamily: "var(--font-mono)" }}>
            :{suggestedFreePort}
          </div>
        </div>
      </div>

      {/* Custom Port Pre-Flight Checker */}
      <div className="runner-config-card" style={{ padding: "16px 20px", marginBottom: "22px" }}>
        <form
          onSubmit={handleInspectPort}
          style={{ display: "flex", alignItems: "center", gap: "12px", flexWrap: "wrap" }}
        >
          <span style={{ fontWeight: 700, fontSize: "0.9rem", color: "#fff" }}>
            Pre-Flight Port Checker:
          </span>
          <input
            type="number"
            className="text-input"
            placeholder="Enter port number (e.g. 8000)"
            style={{ width: "220px" }}
            value={customPort}
            onChange={(e) => setCustomPort(e.target.value)}
          />
          <button type="submit" className="btn btn-secondary" disabled={checking}>
            {checking ? "Checking..." : "Check Port Availability"}
          </button>

          {checkError && (
            <div
              role="alert"
              style={{
                display: "flex",
                alignItems: "center",
                gap: "12px",
                background: "rgba(239, 68, 68, 0.12)",
                border: "1px solid rgba(239, 68, 68, 0.35)",
                borderRadius: "8px",
                padding: "8px 14px",
                fontSize: "0.84rem",
                color: "#fca5a5",
                fontWeight: 700
              }}
            >
              {checkError}
            </div>
          )}

          {preFlightStatus && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "12px",
                background: preFlightStatus.inUse ? "rgba(245, 158, 11, 0.12)" : "rgba(16, 185, 129, 0.12)",
                border: preFlightStatus.inUse ? "1px solid rgba(245, 158, 11, 0.35)" : "1px solid rgba(16, 185, 129, 0.35)",
                borderRadius: "8px",
                padding: "8px 14px"
              }}
            >
              {preFlightStatus.inUse ? (
                <>
                  <span style={{ fontSize: "0.84rem", color: "#fbbf24", fontWeight: 700 }}>
                    {preFlightStatus.message}
                  </span>
                  {preFlightStatus.canFree && (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={freeingPortNum === preFlightStatus.port}
                      onClick={async () => {
                        await onFreePort(preFlightStatus.port);
                        try {
                          const res = await fetch(`/api/ports/check/${preFlightStatus.port}`);
                          if (res.ok) {
                            setCustomCheck(await res.json());
                            setCheckError("");
                          } else {
                            setCheckError(formatPortCheckError(res.status));
                          }
                        } catch (err) {
                          setCheckError(formatPortCheckError(err));
                        }
                      }}
                    >
                      Free Port {preFlightStatus.port}
                    </button>
                  )}
                </>
              ) : (
                <span style={{ fontSize: "0.84rem", color: "#10b981", fontWeight: 700 }}>
                  {preFlightStatus.message}
                </span>
              )}
            </div>
          )}
        </form>
      </div>

      {/* Section 1: Running Repositories */}
      <div style={{ marginBottom: "28px" }}>
        <h3 style={{ fontSize: "1.02rem", fontWeight: 700, color: "#fff", marginBottom: "12px" }}>
          Running Repositories ({runningRepos.length})
        </h3>

        {runningRepos.length === 0 ? (
          <div className="runner-config-card" style={{ padding: "24px", textAlign: "center", color: "var(--text-muted)" }}>
            No managed repositories are currently running on any port.
          </div>
        ) : (
          <div className="projects-grid">
            {runningRepos.map((repo) => (
              <div
                key={repo.port}
                className="project-card"
                style={{ border: "1px solid rgba(16, 185, 129, 0.4)" }}
              >
                <div className="project-card-top">
                  <div
                    className="project-type-badge"
                    style={{
                      background: "rgba(16, 185, 129, 0.15)",
                      color: "#34d399",
                      border: "1px solid rgba(16, 185, 129, 0.35)"
                    }}
                  >
                    :{repo.port} · {(repo.framework || "APP").toUpperCase()}
                  </div>
                  <span
                    style={{
                      fontSize: "0.72rem",
                      fontWeight: 700,
                      padding: "3px 9px",
                      borderRadius: "999px",
                      color: "#10b981",
                      background: "rgba(16, 185, 129, 0.14)",
                      border: "1px solid rgba(16, 185, 129, 0.35)"
                    }}
                  >
                    LIVE
                  </span>
                </div>

                <div className="project-card-body">
                  <h3 className="project-card-title">{repo.repo_name}</h3>
                  <div style={{ fontSize: "0.8rem", color: "var(--text-muted)", marginBottom: "8px" }}>
                    Owner: <strong style={{ color: "var(--accent-primary)" }}>{repo.repo_owner}</strong>
                    {" · "}Process: <strong style={{ color: "#e2e8f0" }}>{formatProcessBadge(repo)}</strong>
                  </div>
                  <p className="project-card-path" title={repo.command_line || repo.workspace_path}>
                    {repo.command_line || repo.workspace_path}
                  </p>
                </div>

                <div className="project-card-footer" style={{ gap: "8px", flexWrap: "wrap" }}>
                  <a
                    href={`http://localhost:${repo.port}`}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-primary btn-sm"
                    style={{ textDecoration: "none" }}
                  >
                    Open App (:{repo.port})
                  </a>
                  {repo.workspace_path && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() =>
                        navigate(
                          `/runner?path=${encodeURIComponent(repo.workspace_path)}&port=${repo.port}${
                            repo.run_id ? `&run_id=${repo.run_id}` : ""
                          }`
                        )
                      }
                    >
                      Runner Console
                    </button>
                  )}
                  {repo.workspace_id && (
                    <button
                      type="button"
                      className="btn btn-outline btn-sm"
                      onClick={() => navigate(`/projects/${encodeURIComponent(repo.workspace_id)}`)}
                    >
                      Details
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={freeingPortNum === repo.port}
                    onClick={() => onFreePort(repo.port)}
                  >
                    {freeingPortNum === repo.port ? "Stopping..." : "Stop & Free Port"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Section 2: All Active Ports Table / Grid */}
      <div>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: "12px",
            marginBottom: "14px"
          }}
        >
          <h3 style={{ fontSize: "1.02rem", fontWeight: 700, color: "#fff", margin: 0 }}>
            All Active Listening Ports ({filteredPorts.length})
          </h3>

          <div style={{ display: "flex", gap: "10px", alignItems: "center", flexWrap: "wrap" }}>
            <div className="filter-pills">
              <button
                className={`filter-pill ${filterCategory === "all" ? "active" : ""}`}
                onClick={() => setFilterCategory("all")}
              >
                All ({allPorts.length})
              </button>
              <button
                className={`filter-pill ${filterCategory === "repo" ? "active" : ""}`}
                onClick={() => setFilterCategory("repo")}
              >
                Running Repos
              </button>
              <button
                className={`filter-pill ${filterCategory === "external" ? "active" : ""}`}
                onClick={() => setFilterCategory("external")}
              >
                External Processes
              </button>
              <button
                className={`filter-pill ${filterCategory === "system" ? "active" : ""}`}
                onClick={() => setFilterCategory("system")}
              >
                System Protected
              </button>
            </div>

            <input
              type="text"
              className="text-input"
              placeholder="Filter by port, PID, repo, or process..."
              style={{ width: "250px", padding: "7px 12px", fontSize: "0.82rem" }}
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
          </div>
        </div>

        {filteredPorts.length === 0 ? (
          <div className="runner-config-card" style={{ padding: "24px", textAlign: "center", color: "var(--text-muted)" }}>
            No matching active ports found.
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
            {filteredPorts.map((item) => (
              <div
                key={item.port}
                className="runner-config-card"
                style={{
                  padding: "14px 18px",
                  marginBottom: 0,
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  gap: "16px",
                  flexWrap: "wrap",
                  borderLeft: item.is_protected
                    ? "3px solid #f59e0b"
                    : item.is_managed
                    ? "3px solid #00e599"
                    : "3px solid #38bdf8",
                  borderTopLeftRadius: 0,
                  borderBottomLeftRadius: 0
                }}
              >
                <div style={{ minWidth: "260px", flex: 1 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: "12px", flexWrap: "wrap" }}>
                    <span
                      style={{
                        fontFamily: "var(--font-mono)",
                        fontSize: "1.05rem",
                        fontWeight: 800,
                        color: item.is_protected ? "#fbbf24" : item.is_managed ? "#00e599" : "#38bdf8"
                      }}
                    >
                      :{item.port}
                    </span>
                    <span style={{ fontWeight: 700, fontSize: "0.94rem", color: "#fff" }}>
                      {formatPortLabel(item)}
                    </span>
                    <span
                      style={{
                        fontSize: "0.75rem",
                        background: "rgba(255,255,255,0.06)",
                        padding: "2px 8px",
                        borderRadius: "4px",
                        color: "#cbd5e1",
                        fontFamily: "var(--font-mono)"
                      }}
                    >
                      {formatProcessBadge(item)}
                    </span>
                    <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                      Bind: {formatAddresses(item.addresses)}
                    </span>
                  </div>

                  {item.command_line && (
                    <div
                      style={{
                        fontSize: "0.74rem",
                        color: "var(--text-muted)",
                        fontFamily: "var(--font-mono)",
                        marginTop: "6px",
                        wordBreak: "break-all"
                      }}
                    >
                      Command: {item.command_line}
                    </div>
                  )}
                </div>

                <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                  <a
                    href={`http://localhost:${item.port}`}
                    target="_blank"
                    rel="noreferrer"
                    className="btn btn-secondary btn-sm"
                    style={{ textDecoration: "none" }}
                  >
                    Open (:{item.port})
                  </a>

                  {!isProtectedPort(item) ? (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={freeingPortNum === item.port}
                      onClick={() => onFreePort(item.port)}
                    >
                      {freeingPortNum === item.port ? "Releasing..." : "Kill Process & Free Port"}
                    </button>
                  ) : (
                    <span
                      style={{
                        fontFamily: "var(--font-mono)",
                        fontSize: "0.72rem",
                        color: "#fbbf24",
                        fontWeight: 700,
                        padding: "4px 10px"
                      }}
                    >
                      {getPortProtectionReason(item) || "System Protected"}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
