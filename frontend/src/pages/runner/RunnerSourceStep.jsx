import React from "react";

export function RunnerSourceStep({ analyzeError, handleAnalyzeRepo, handleInstantLaunch, recentRepos, repoInput, setRepoInput }) {
  return (
    <>
        <div style={{ maxWidth: "880px", margin: "0 auto" }}>
          <form onSubmit={(e) => handleAnalyzeRepo(e)} className="runner-config-card">
            <div>
              <h2 style={{ fontFamily: "var(--font-display)", fontSize: "1.35rem", color: "#fff", marginBottom: "4px" }}>
                Step 1: Select Repository Source
              </h2>
              <p style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
                Enter a GitHub repository URL or local project path to run stack detection and configure service tiers (Backend, Frontend, Ports) in the next step.
              </p>
            </div>

            <div className="input-field-group">
              <label className="field-label" htmlFor="repoInput">
                Repository URL or Local Path
              </label>
              <input
                id="repoInput"
                type="text"
                className="text-input"
                placeholder="https://github.com/owner/repository or C:/path/to/project"
                value={repoInput}
                onChange={(e) => setRepoInput(e.target.value)}
                autoFocus
              />
            </div>

            {analyzeError && (
              <div
                style={{
                  background: "rgba(244, 63, 94, 0.1)",
                  border: "1px solid rgba(244, 63, 94, 0.35)",
                  borderRadius: "var(--radius-sm)",
                  padding: "10px 14px",
                  color: "#fda4af",
                  fontSize: "0.82rem"
                }}
              >
                {analyzeError}
              </div>
            )}

            <div style={{ display: "flex", justifyContent: "flex-end", gap: "10px", paddingTop: "6px" }}>
              <button
                type="submit"
                className="btn btn-primary btn-lg"
                disabled={!repoInput.trim()}
              >
                <span>Detect Stack & Analyze →</span>
              </button>
            </div>
          </form>

          {/* Quick Launch from Recent Repos */}
          {recentRepos.length > 0 && (
            <div style={{ marginTop: "24px" }}>
              <div
                style={{
                  fontFamily: "var(--font-mono)",
                  fontSize: "0.72rem",
                  fontWeight: 700,
                  textTransform: "uppercase",
                  letterSpacing: "0.08em",
                  color: "var(--text-dim)",
                  marginBottom: "10px"
                }}
              >
                // Recent Repositories (My Repos)
              </div>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
                  gap: "12px"
                }}
              >
                {recentRepos.map((r) => {
                  const hasRecipe = r.saved_recipe && r.saved_recipe.run_command;
                  return (
                    <div
                      key={r.id}
                      className="runner-config-card"
                      style={{
                        padding: "14px 16px",
                        marginBottom: 0,
                        gap: "10px",
                        justifyContent: "space-between",
                        minWidth: 0,
                        overflow: "hidden"
                      }}
                    >
                      <div style={{ minWidth: 0 }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", minWidth: 0 }}>
                          <strong style={{ fontFamily: "var(--font-display)", fontSize: "0.95rem", color: "#fff", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                            {r.name}
                          </strong>
                          <span className="project-badge" style={{ flexShrink: 0 }}>{(r.framework || "APP").toUpperCase()}</span>
                        </div>
                        <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.72rem", color: "var(--text-dim)", marginTop: "3px", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          Owner: {r.owner || "Local"}
                        </div>
                      </div>

                      <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={(e) => handleAnalyzeRepo(e, r.path)}
                        >
                          Detect & Inspect
                        </button>
                        {hasRecipe && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => handleInstantLaunch(r)}
                          >
                            Quick Run (:{r.saved_recipe.port || 8000})
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
    </>
  );
}
