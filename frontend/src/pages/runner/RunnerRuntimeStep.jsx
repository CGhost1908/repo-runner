import React from "react";
import { Terminal } from "../../components/Terminal.jsx";
import { Preview } from "../../components/Preview.jsx";
import { ROLE_STYLES, isDesktopRun } from "./shared.js";

export function RunnerRuntimeStep({ activePort, blueprint, handleAnalyzeRepo, handleManualCheck, handleStop, isHealthy, logs, portInput, repoInput, runMeta, runningServices, setActivePort, setLogs, setStep, setViewMode, startExecution, status, toast, viewMode }) {
  const isDesktop = isDesktopRun(blueprint, runMeta);
  const desktopStatusLabel =
    status === "running" && isHealthy
      ? "Running"
      : status === "processing"
      ? "Starting..."
      : status === "stopped"
      ? "Stopped"
      : status === "error"
      ? "Failed"
      : "Standby";

  return (
    <>
        <div>
          {/* Compact Runtime Control Bar */}
          <div
            className="runner-config-card"
            style={{
              padding: "14px 20px",
              marginBottom: "16px",
              flexDirection: "row",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: "12px"
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: "10px", minWidth: 0, flexWrap: "wrap" }}>
              {isDesktop ? (
                <span
                  style={{
                    background: "rgba(56, 189, 248, 0.12)",
                    color: "#38bdf8",
                    border: "1px solid rgba(56, 189, 248, 0.35)",
                    borderRadius: "5px",
                    padding: "4px 10px",
                    fontFamily: "var(--font-mono)",
                    fontSize: "0.78rem",
                    fontWeight: 800,
                    letterSpacing: "0.06em"
                  }}
                >
                  DESKTOP
                </span>
              ) : runningServices.length > 1 ? (
                <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                  {runningServices.map((svc) => {
                    const pNum = parseInt(svc.port, 10);
                    const isSelected = activePort === pNum;
                    const rStyle = ROLE_STYLES[svc.role] || ROLE_STYLES.backend;
                    return (
                      <button
                        key={svc.id}
                        type="button"
                        onClick={() => setActivePort(pNum)}
                        style={{
                          background: isSelected ? rStyle.bg : "var(--bg-card-alt)",
                          color: isSelected ? rStyle.color : "var(--text-muted)",
                          border: `1px solid ${isSelected ? rStyle.border : "var(--border-subtle)"}`,
                          borderRadius: "5px",
                          padding: "4px 10px",
                          fontFamily: "var(--font-mono)",
                          fontSize: "0.75rem",
                          fontWeight: 700,
                          cursor: "pointer"
                        }}
                        title={`Switch Live Preview to ${svc.name} (:${pNum})`}
                      >
                        {rStyle.label} :{pNum}
                      </button>
                    );
                  })}
                </div>
              ) : (
                <span
                  style={{
                    fontFamily: "var(--font-mono)",
                    fontSize: "0.9rem",
                    fontWeight: 800,
                    color: "var(--accent-primary)"
                  }}
                >
                  :{activePort || portInput}
                </span>
              )}

              <span
                style={{
                  fontFamily: "var(--font-mono)",
                  fontSize: "0.82rem",
                  color: "var(--text-main)",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  maxWidth: "380px"
                }}
                title={repoInput}
              >
                {repoInput}
              </span>
            </div>

            {/* View Switcher & Essential Runtime Controls */}
            <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
              <div className="filter-pills">
                <button
                  type="button"
                  className={`filter-pill ${viewMode === "split" ? "active" : ""}`}
                  onClick={() => setViewMode("split")}
                >
                  Split View
                </button>
                <button
                  type="button"
                  className={`filter-pill ${viewMode === "terminal" ? "active" : ""}`}
                  onClick={() => setViewMode("terminal")}
                >
                  Terminal Only
                </button>
                <button
                  type="button"
                  className={`filter-pill ${viewMode === "preview" ? "active" : ""}`}
                  onClick={() => setViewMode("preview")}
                >
                  Preview Only
                </button>
              </div>

              {(status === "processing" || status === "running") ? (
                <button type="button" className="btn btn-danger btn-sm" onClick={handleStop}>
                  Stop Process
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() =>
                      startExecution({
                        overrideServices: runningServices.length > 0 ? runningServices : null
                      })
                    }
                  >
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
                      <polygon points="5 3 19 12 5 21 5 3"></polygon>
                    </svg>
                    <span>Run Again</span>
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      if (blueprint) {
                        setStep("blueprint");
                      } else {
                        handleAnalyzeRepo(null, repoInput);
                      }
                    }}
                  >
                    Configure Blueprint
                  </button>
                </>
              )}

              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setStep("source")}
              >
                New Repository
              </button>
            </div>
          </div>

          {/* Workspace Panels according to selected View Mode */}
          <div
            className="workspace-grid"
            style={{
              gridTemplateColumns: viewMode === "split" ? "1fr 1fr" : "1fr"
            }}
          >
            {(viewMode === "split" || viewMode === "terminal") && (
              <Terminal
                logs={logs}
                onClear={() => setLogs(["// Terminal cleared."])}
                onCopy={async () => {
                  if (!logs.length) return;
                  try {
                    await navigator.clipboard.writeText(logs.join("\n"));
                    toast.show("Logs copied.");
                  } catch (_) {}
                }}
              />
            )}

            {(viewMode === "split" || viewMode === "preview") && (
              isDesktop ? (
                <div className="panel-box preview-box">
                  <div className="panel-box-header">
                    <div className="header-left">
                      <span className="panel-box-title">Desktop Application Status</span>
                      <span className={`port-tag ${isHealthy && status === "running" ? "port-tag-healthy" : ""}`}>
                        DESKTOP {isHealthy && status === "running" ? "● Running" : `· ${desktopStatusLabel}`}
                      </span>
                    </div>
                    <div className="header-right">
                      <button
                        type="button"
                        className="btn-tool"
                        onClick={handleManualCheck}
                        title="Refresh desktop process status"
                      >
                        Refresh Status
                      </button>
                    </div>
                  </div>
                  <div className="preview-viewport">
                    <div className="preview-empty">
                      <div className="preview-empty-icon">
                        <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
                          <rect x="2" y="3" width="20" height="14" rx="2" ry="2"></rect>
                          <line x1="8" y1="21" x2="16" y2="21"></line>
                          <line x1="12" y1="17" x2="12" y2="21"></line>
                        </svg>
                      </div>
                      <h4 className="preview-empty-title">
                        {status === "running"
                          ? "Running in its own window"
                          : status === "processing"
                          ? "Building and launching desktop app..."
                          : status === "stopped"
                          ? "Desktop process stopped"
                          : status === "error"
                          ? "Desktop launch failed"
                          : "Desktop application ready"}
                      </h4>
                      <p className="preview-empty-subtitle">
                        {status === "running"
                          ? "This native desktop application runs in its own OS window rather than an embedded web preview. Use Stop Process to terminate the process tree."
                          : status === "processing"
                          ? "Compiling or starting the native desktop executable. Once the process is alive, it will open in its own window."
                          : status === "stopped"
                          ? "The desktop process tree was terminated cleanly. Click Run Again to rebuild and launch."
                          : status === "error"
                          ? "Check the terminal logs on the left for toolchain or build errors."
                          : "Launch the application to run it in its own native window."}
                      </p>
                      {(runMeta?.executable || runMeta?.pid || runMeta?.window_title) && (
                        <div
                          style={{
                            marginTop: "12px",
                            padding: "8px 14px",
                            borderRadius: "6px",
                            background: "rgba(255, 255, 255, 0.04)",
                            border: "1px solid var(--border-subtle)",
                            fontFamily: "var(--font-mono)",
                            fontSize: "0.76rem",
                            color: "var(--text-muted)",
                            display: "flex",
                            gap: "12px",
                            flexWrap: "wrap",
                            justifyContent: "center"
                          }}
                        >
                          {runMeta.executable && <span>Binary: {runMeta.executable}</span>}
                          {runMeta.pid && <span>PID: {runMeta.pid}</span>}
                          {runMeta.window_title && <span>Window: {runMeta.window_title}</span>}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              ) : (
                <Preview
                  activePort={activePort}
                  openPath={runMeta?.open_path || ""}
                  openScheme={runMeta?.open_scheme || "http"}
                  isHealthy={isHealthy}
                  onRefreshToast={(msg) => toast.show(msg)}
                  onManualCheck={handleManualCheck}
                />
              )
            )}
          </div>
        </div>
    </>
  );
}
