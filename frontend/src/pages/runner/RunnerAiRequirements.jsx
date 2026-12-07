import React from "react";

export function RunnerAiRequirements({ blueprint, copiedCmdKey, handleCopyCommand, setShowOptionalModels, showOptionalModels }) {
  return (
    <>
            {blueprint.ai_requirements &&
              (blueprint.ai_requirements.uses_ollama ||
                (blueprint.ai_requirements.ollama_models && blueprint.ai_requirements.ollama_models.length > 0) ||
                (blueprint.ai_requirements.ai_libraries && blueprint.ai_requirements.ai_libraries.length > 0)) && (() => {
                const aiReq = blueprint.ai_requirements;
                const allModels = aiReq.ollama_models || [];
                const primaryModels = allModels.filter((m) => m.is_primary);
                const optionalModels = allModels.filter((m) => !m.is_primary);
                const displayedModels =
                  showOptionalModels || primaryModels.length === 0
                    ? allModels
                    : primaryModels;
                const missingCount = (primaryModels.length > 0 ? primaryModels : allModels).filter(
                  (m) => !m.installed
                ).length;
                const quickPullCmd = aiReq.missing_pull_command || aiReq.combined_pull_command;

                return (
                  <div
                    style={{
                      borderTop: "1px solid var(--border-subtle)",
                      paddingTop: "14px",
                      display: "flex",
                      flexDirection: "column",
                      gap: "12px"
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        flexWrap: "wrap",
                        gap: "10px"
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
                        <span
                          style={{
                            fontFamily: "var(--font-mono)",
                            fontSize: "0.76rem",
                            fontWeight: 700,
                            color: "var(--text-main)",
                            letterSpacing: "0.06em",
                            textTransform: "uppercase"
                          }}
                        >
                          // AI & Ollama Model Requirements
                        </span>
                        {allModels.length > 0 && (
                          <span
                            style={{
                              fontFamily: "var(--font-mono)",
                              fontSize: "0.68rem",
                              fontWeight: 700,
                              padding: "2px 8px",
                              borderRadius: "4px",
                              background:
                                missingCount > 0
                                  ? "rgba(245, 158, 11, 0.14)"
                                  : "rgba(0, 229, 153, 0.14)",
                              color: missingCount > 0 ? "#fbbf24" : "var(--accent-primary)",
                              border:
                                missingCount > 0
                                  ? "1px solid rgba(245, 158, 11, 0.35)"
                                  : "1px solid rgba(0, 229, 153, 0.35)"
                            }}
                          >
                            {missingCount > 0
                              ? `${missingCount} REQUIRED MODEL${missingCount > 1 ? "S" : ""} NOT INSTALLED`
                              : "ALL REQUIRED MODELS INSTALLED"}
                          </span>
                        )}
                        {aiReq.uses_ollama && (
                          <span
                            style={{
                              fontFamily: "var(--font-mono)",
                              fontSize: "0.68rem",
                              fontWeight: 700,
                              padding: "2px 8px",
                              borderRadius: "4px",
                              background: aiReq.ollama_installed
                                ? "rgba(56, 189, 248, 0.12)"
                                : "rgba(244, 63, 94, 0.14)",
                              color: aiReq.ollama_installed ? "#38bdf8" : "#fb7185",
                              border: aiReq.ollama_installed
                                ? "1px solid rgba(56, 189, 248, 0.3)"
                                : "1px solid rgba(244, 63, 94, 0.35)"
                            }}
                          >
                            {aiReq.ollama_installed
                              ? aiReq.ollama_running
                                ? "● OLLAMA DAEMON ACTIVE (:11434)"
                                : "● OLLAMA INSTALLED (AUTO-SERVE READY)"
                              : "▲ OLLAMA CLI NOT FOUND"}
                          </span>
                        )}
                      </div>

                      {optionalModels.length > 0 && primaryModels.length > 0 && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setShowOptionalModels((prev) => !prev)}
                        >
                          {showOptionalModels
                            ? `Hide Optional Router Models (${optionalModels.length})`
                            : `Show +${optionalModels.length} Optional Router Models`}
                        </button>
                      )}
                    </div>

                    {/* If Ollama CLI is not installed on host */}
                    {aiReq.uses_ollama && !aiReq.ollama_installed && (
                      <div
                        style={{
                          background: "rgba(244, 63, 94, 0.1)",
                          border: "1px solid rgba(244, 63, 94, 0.35)",
                          borderRadius: "var(--radius-sm)",
                          padding: "10px 14px",
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          flexWrap: "wrap",
                          gap: "10px"
                        }}
                      >
                        <div style={{ fontSize: "0.8rem", color: "#fda4af" }}>
                          <strong>Ollama is required</strong> by this project but was not found on your system. Install Ollama first:
                          <code
                            style={{
                              marginLeft: "8px",
                              padding: "2px 7px",
                              background: "rgba(0,0,0,0.35)",
                              borderRadius: "4px",
                              fontFamily: "var(--font-mono)",
                              color: "#fff"
                            }}
                          >
                            {aiReq.ollama_install_command}
                          </code>
                        </div>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => handleCopyCommand(aiReq.ollama_install_command, "ollama-install")}
                        >
                          {copiedCmdKey === "ollama-install" ? "✓ Copied" : "Copy Install Cmd"}
                        </button>
                      </div>
                    )}

                    {/* Combined Pull Command Banner */}
                    {quickPullCmd && (
                      <div
                        style={{
                          background:
                            missingCount > 0
                              ? "rgba(245, 158, 11, 0.08)"
                              : "rgba(0, 229, 153, 0.06)",
                          border:
                            missingCount > 0
                              ? "1px solid rgba(245, 158, 11, 0.35)"
                              : "1px solid rgba(0, 229, 153, 0.28)",
                          borderRadius: "var(--radius-md)",
                          padding: "12px 14px",
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          flexWrap: "wrap",
                          gap: "12px"
                        }}
                      >
                        <div style={{ flex: 1, minWidth: "240px" }}>
                          <div
                            style={{
                              fontFamily: "var(--font-mono)",
                              fontSize: "0.7rem",
                              fontWeight: 700,
                              color: missingCount > 0 ? "#fbbf24" : "var(--accent-primary)",
                              textTransform: "uppercase",
                              marginBottom: "4px"
                            }}
                          >
                            {missingCount > 0
                              ? "Run this command in your terminal to install required Ollama models:"
                              : "Required Ollama models pull command:"}
                          </div>
                          <div
                            style={{
                              fontFamily: "var(--font-mono)",
                              fontSize: "0.84rem",
                              color: "#fff",
                              background: "rgba(0, 0, 0, 0.35)",
                              padding: "7px 11px",
                              borderRadius: "5px",
                              border: "1px solid var(--border-subtle)",
                              overflowX: "auto"
                            }}
                          >
                            $ {quickPullCmd}
                          </div>
                        </div>
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => handleCopyCommand(quickPullCmd, "combined-pull")}
                        >
                          {copiedCmdKey === "combined-pull" ? "✓ Command Copied" : "Copy Model Install Command"}
                        </button>
                      </div>
                    )}

                    {/* Individual Required Models Table / Cards */}
                    {displayedModels.length > 0 && (
                      <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
                        {displayedModels.map((m) => {
                          const isEmbed = m.role === "embedding";
                          const copyKey = `model-${m.name}`;
                          return (
                            <div
                              key={m.name}
                              style={{
                                display: "grid",
                                gridTemplateColumns: "auto 1fr auto auto",
                                gap: "12px",
                                alignItems: "center",
                                background: "var(--bg-card-alt)",
                                border: m.installed
                                  ? "1px solid rgba(0, 229, 153, 0.28)"
                                  : "1px solid rgba(245, 158, 11, 0.4)",
                                borderRadius: "var(--radius-sm)",
                                padding: "10px 14px"
                              }}
                            >
                              {/* Role Badge */}
                              <span
                                style={{
                                  fontFamily: "var(--font-mono)",
                                  fontSize: "0.68rem",
                                  fontWeight: 800,
                                  padding: "3px 8px",
                                  borderRadius: "4px",
                                  background: isEmbed
                                    ? "rgba(168, 85, 247, 0.15)"
                                    : "rgba(56, 189, 248, 0.14)",
                                  color: isEmbed ? "#c084fc" : "#38bdf8",
                                  border: isEmbed
                                    ? "1px solid rgba(168, 85, 247, 0.35)"
                                    : "1px solid rgba(56, 189, 248, 0.35)",
                                  textTransform: "uppercase"
                                }}
                              >
                                {isEmbed ? "EMBEDDING" : "LLM"}
                              </span>

                              {/* Model Name & Source */}
                              <div>
                                <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                                  <strong
                                    style={{
                                      fontFamily: "var(--font-mono)",
                                      fontSize: "0.9rem",
                                      color: "#fff"
                                    }}
                                  >
                                    {m.name}
                                  </strong>
                                  <span
                                    style={{
                                      fontFamily: "var(--font-mono)",
                                      fontSize: "0.65rem",
                                      fontWeight: 700,
                                      color: m.installed ? "var(--accent-primary)" : "#fbbf24"
                                    }}
                                  >
                                    {m.installed ? "● INSTALLED" : "▲ NOT INSTALLED"}
                                  </span>
                                  {!m.is_primary && (
                                    <span
                                      style={{
                                        fontFamily: "var(--font-mono)",
                                        fontSize: "0.64rem",
                                        color: "var(--text-dim)"
                                      }}
                                    >
                                      (optional router model)
                                    </span>
                                  )}
                                </div>
                                {m.source && (
                                  <div
                                    style={{
                                      fontFamily: "var(--font-mono)",
                                      fontSize: "0.7rem",
                                      color: "var(--text-dim)",
                                      marginTop: "2px"
                                    }}
                                  >
                                    Detected in: {m.source}
                                  </div>
                                )}
                              </div>

                              {/* Exact CLI Command */}
                              <code
                                style={{
                                  fontFamily: "var(--font-mono)",
                                  fontSize: "0.78rem",
                                  color: "#e2e8f0",
                                  background: "rgba(0, 0, 0, 0.35)",
                                  padding: "5px 10px",
                                  borderRadius: "4px",
                                  border: "1px solid var(--border-subtle)"
                                }}
                              >
                                {m.pull_command}
                              </code>

                              {/* Copy Command Button */}
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => handleCopyCommand(m.pull_command, copyKey)}
                              >
                                {copiedCmdKey === copyKey ? "✓ Copied" : "Copy Cmd"}
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Detected AI Libraries */}
                    {aiReq.ai_libraries && aiReq.ai_libraries.length > 0 && (
                      <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
                        <span
                          style={{
                            fontFamily: "var(--font-mono)",
                            fontSize: "0.72rem",
                            color: "var(--text-muted)"
                          }}
                        >
                          Detected AI Libraries (auto-installed in Step 3):
                        </span>
                        {aiReq.ai_libraries.map((lib) => (
                          <span key={lib} className="file-chip" style={{ fontSize: "0.7rem" }}>
                            {lib}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })()}
    </>
  );
}
