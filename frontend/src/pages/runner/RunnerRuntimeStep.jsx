import React from "react";
import { Terminal } from "../../components/Terminal.jsx";
import { Preview } from "../../components/Preview.jsx";
import { ROLE_STYLES } from "./shared.js";

export function RunnerRuntimeStep({ activePort, blueprint, handleAnalyzeRepo, handleManualCheck, handleStop, isHealthy, logs, portInput, repoInput, runningServices, setActivePort, setLogs, setStep, setViewMode, startExecution, status, toast, viewMode }) {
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
              {runningServices.length > 1 ? (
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
              <Preview
                activePort={activePort}
                isHealthy={isHealthy}
                onRefreshToast={(msg) => toast.show(msg)}
                onManualCheck={handleManualCheck}
              />
            )}
          </div>
        </div>
    </>
  );
}
