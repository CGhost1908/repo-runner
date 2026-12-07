import React from "react";
import { RunnerAiRequirements } from "./RunnerAiRequirements.jsx";
import { RunnerServiceTiers } from "./RunnerServiceTiers.jsx";
import { RunnerEnvVars } from "./RunnerEnvVars.jsx";
import { CommunityRecipeCard } from "./CommunityRecipeCard.jsx";

// Kutuphane ve CLI araclari calistirilacak bir web uygulamasi degil: dogru cikti bunu soylemek.
export const OUT_OF_SCOPE = {
  gae_platform: "Platform requiring the Google App Engine SDK and dev_appserver; may also need extra services like Redis/Elasticsearch. Automatic start is not supported.",
  library: "This repository is a library: it is meant to be imported by other code, not run as an app.",
  cli: "This repository is a command-line tool: it runs in a terminal and does not serve a web page.",
  browser_extension: "Bu depo bir tarayıcı eklentisidir: tarayıcıya yüklenir ve HTTP sunucusu açmaz."
};

export function RunnerBlueprintStep({ recipeApproved, setRecipeApproved, blueprint, copiedCmdKey, enabledServices, envVars, execEnv, freeingPortNum, handleAddCustomEnvVar, handleAddServiceTier, handleCopyCommand, handleFreePort, handleRemoveCustomEnvVar, handleRemoveServiceTier, hasDuplicatePorts, isLaunchBlocked, occupiedServicePorts, portCounts, portInput, revealedSecrets, servicePortStatuses, services, setExecEnv, setShowDefaultEnvVars, setShowOptionalModels, setStep, showDefaultEnvVars, showOptionalModels, startExecution, toggleSecretVisibility, updateEnvVar, updateService }) {
  return (
    <>
        <div style={{ maxWidth: "940px", margin: "0 auto" }}>
          <div className="runner-config-card">
            <div>
              <h2 style={{ fontFamily: "var(--font-display)", fontSize: "1.25rem", color: "#fff", marginBottom: "4px" }}>
                Step 2: Stack Blueprint & Service Configuration
              </h2>
              <p style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                Configure Backend, Frontend, and Auxiliary service commands along with their dedicated target ports before execution.
              </p>
            </div>

            <div className="blueprint-hero" style={{ marginBottom: 0 }}>
              <div>
                <div className="blueprint-hero-title">{blueprint.project_name}</div>
                <div className="blueprint-hero-subtitle">
                  Primary Stack:{" "}
                  <strong style={{ color: "var(--accent-primary)" }}>
                    {(blueprint.framework || "unknown").toUpperCase()}
                  </strong>
                  {blueprint.repo_owner && (
                    <span>
                      {" "}· Owner: <strong style={{ color: "#fff" }}>{blueprint.repo_owner}</strong>
                    </span>
                  )}
                  <span>
                    {" "}· Active Tiers: <strong style={{ color: "#38bdf8" }}>{enabledServices.length}</strong>
                  </span>
                </div>
              </div>
              <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
                {blueprint.cached && <span className="port-tag">Saved Recipe Active</span>}
                <span
                  className="port-tag"
                  style={{
                    backgroundColor: "rgba(56, 189, 248, 0.12)",
                    color: "#38bdf8",
                    borderColor: "rgba(56, 189, 248, 0.3)"
                  }}
                >
                  {enabledServices.length > 1 ? "Multi-Service Topology" : "Single-Service Topology"}
                </span>
              </div>
            </div>

            {/* Global Environment & Manifests Row */}
            <div className="blueprint-grid" style={{ marginBottom: 0, gridTemplateColumns: "1fr 1fr 1fr" }}>
              <div className="blueprint-card">
                <span className="blueprint-card-label">Primary Entrypoint</span>
                <div className="blueprint-card-value">{blueprint.entrypoint || "Auto-detected"}</div>
              </div>

              <div className="blueprint-card">
                <span className="blueprint-card-label">Isolation Environment</span>
                <div className="blueprint-card-value" style={{ gap: "14px" }}>
                  <label className="radio-label">
                    <input
                      type="radio"
                      name="execEnv"
                      checked={execEnv === "venv"}
                      onChange={() => setExecEnv("venv")}
                    />
                    <span>Virtualenv (.venv)</span>
                  </label>
                  <label className="radio-label">
                    <input
                      type="radio"
                      name="execEnv"
                      checked={execEnv === "docker"}
                      onChange={() => setExecEnv("docker")}
                    />
                    <span>Docker</span>
                  </label>
                </div>
              </div>

              <div className="blueprint-card">
                <span className="blueprint-card-label">Container Status</span>
                <div className="blueprint-card-value">
                  {blueprint.has_dockerfile
                    ? "Dockerfile Detected"
                    : blueprint.framework === "dotnet"
                    ? "Host .NET SDK Runtime"
                    : "Host Virtualenv / Node Runtime"}
                </div>
              </div>
            </div>

            {blueprint.detected_files && blueprint.detected_files.length > 0 && (
              <div>
                <span className="blueprint-card-label" style={{ display: "block", marginBottom: "6px" }}>
                  Detected Manifests & Entry Files:
                </span>
                <div className="chips-container">
                  {blueprint.detected_files.map((file, idx) => (
                    <span key={idx} className="file-chip">
                      {file}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {OUT_OF_SCOPE[blueprint.framework] && (
              <div role="status" style={{ border: "1px solid var(--border-subtle)", borderRadius: "8px", padding: "12px 16px", fontSize: "0.85rem" }}>
                <strong style={{ color: "#fff" }}>Nothing to launch. </strong>
                {OUT_OF_SCOPE[blueprint.framework]} You can still add a service tier below with your own command.
              </div>
            )}

            {/* ================================================================= */}
            {/* AI & OLLAMA MODEL REQUIREMENTS (DETECTED IN STEP 2)               */}
            {/* ================================================================= */}
            <RunnerAiRequirements {...{ blueprint, copiedCmdKey, handleCopyCommand, setShowOptionalModels, showOptionalModels }} />

            {/* ================================================================= */}
            {/* SERVICE ARCHITECTURE TIERS (BACKEND / FRONTEND / WORKER)          */}
            {/* ================================================================= */}
            <RunnerServiceTiers {...{ freeingPortNum, handleAddServiceTier, handleFreePort, handleRemoveServiceTier, hasDuplicatePorts, portCounts, servicePortStatuses, services, updateService }} />

            {/* ================================================================= */}
            {/* DETECTED API KEYS & ENVIRONMENT VARIABLES (OPTIONAL)              */}
            {/* ================================================================= */}
            <RunnerEnvVars {...{ envVars, handleAddCustomEnvVar, handleRemoveCustomEnvVar, revealedSecrets, setShowDefaultEnvVars, showDefaultEnvVars, toggleSecretVisibility, updateEnvVar }} />

            <CommunityRecipeCard recipe={blueprint.community_recipe} approved={recipeApproved} setApproved={setRecipeApproved} />

            {/* Clean Step 2 Footer Actions */}
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                paddingTop: "14px",
                borderTop: "1px solid var(--border-subtle)"
              }}
            >
              <button type="button" className="btn btn-secondary" onClick={() => setStep("source")}>
                ← Back to Source
              </button>

              <button
                type="button"
                className="btn btn-primary btn-lg"
                disabled={isLaunchBlocked || enabledServices.length === 0 || (blueprint.community_recipe && !recipeApproved)}
                title={
                  isLaunchBlocked
                    ? "Resolve occupied or duplicate service ports above before launching."
                    : blueprint.community_recipe && !recipeApproved
                    ? "Review and approve the community recipe commands above first."
                    : "Launch all enabled service tiers"
                }
                onClick={() => startExecution()}
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
                  <polygon points="5 3 19 12 5 21 5 3"></polygon>
                </svg>
                <span>
                  {occupiedServicePorts.length > 0
                    ? `Port :${occupiedServicePorts[0].port} Occupied — Resolve Conflict Above`
                    : hasDuplicatePorts
                    ? "Duplicate Service Ports — Assign Unique Ports"
                    : enabledServices.length > 1
                    ? `Confirm & Launch ${enabledServices.length} Services (${enabledServices
                        .map((s) => `${s.role.toUpperCase()} :${s.port}`)
                        .join(" + ")})`
                    : `Confirm & Launch ${enabledServices[0]?.role?.toUpperCase() || "Application"} (:${
                        enabledServices[0]?.port || portInput
                      })`}
                </span>
              </button>
            </div>
          </div>
        </div>
    </>
  );
}
