import React from "react";
import { ROLE_STYLES } from "./shared.js";

export function RunnerServiceTiers({ freeingPortNum, handleAddServiceTier, handleFreePort, handleRemoveServiceTier, hasDuplicatePorts, portCounts, servicePortStatuses, services, updateService }) {
  return (
    <>
            <div
              style={{
                borderTop: "1px solid var(--border-subtle)",
                paddingTop: "14px",
                display: "flex",
                flexDirection: "column",
                gap: "14px"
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
                <div>
                  <div
                    style={{
                      fontFamily: "var(--font-mono)",
                      fontSize: "0.76rem",
                      fontWeight: 700,
                      color: "var(--text-main)",
                      letterSpacing: "0.06em",
                      textTransform: "uppercase"
                    }}
                  >
                    // Service Tiers, Commands & Port Bindings
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "2px" }}>
                    Separate Backend, Frontend, or Worker processes — each with its own working directory, commands, and verified port.
                  </div>
                </div>

                {/* Add Service Tier Buttons */}
                <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    style={{ borderColor: "rgba(56, 189, 248, 0.4)", color: "#38bdf8" }}
                    onClick={() => handleAddServiceTier("frontend")}
                  >
                    + Add Frontend Tier
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    style={{ borderColor: "rgba(0, 229, 153, 0.4)", color: "#00e599" }}
                    onClick={() => handleAddServiceTier("backend")}
                  >
                    + Add Backend Tier
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => handleAddServiceTier("worker")}
                  >
                    + Add Worker / Custom
                  </button>
                </div>
              </div>

              {/* Duplicate Port Warning */}
              {hasDuplicatePorts && (
                <div
                  style={{
                    background: "rgba(244, 63, 94, 0.12)",
                    border: "1px solid rgba(244, 63, 94, 0.4)",
                    borderRadius: "var(--radius-sm)",
                    padding: "10px 14px",
                    color: "#fda4af",
                    fontSize: "0.82rem"
                  }}
                >
                  <strong>Port Assignment Conflict:</strong> Two or more enabled service tiers are assigned to the same port. Please assign a unique port to each service tier.
                </div>
              )}

              {/* Service Tier Cards */}
              {services.map((svc) => {
                const roleMeta = ROLE_STYLES[svc.role] || ROLE_STYLES.backend;
                const pNum = parseInt(svc.port, 10) || 0;
                const pStatus = servicePortStatuses[pNum];
                const isOccupied = Boolean(svc.enabled && pStatus && pStatus.in_use);
                const isDuplicate = Boolean(svc.enabled && pNum && portCounts[pNum] > 1);

                return (
                  <div
                    key={svc.id}
                    style={{
                      background: "var(--bg-card-alt)",
                      border: isOccupied || isDuplicate
                        ? "1px solid rgba(244, 63, 94, 0.55)"
                        : `1px solid ${svc.enabled ? roleMeta.border : "var(--border-subtle)"}`,
                      borderRadius: "var(--radius-md)",
                      padding: "16px",
                      opacity: svc.enabled ? 1 : 0.58,
                      display: "flex",
                      flexDirection: "column",
                      gap: "12px",
                      transition: "all 0.15s ease"
                    }}
                  >
                    {/* Service Card Top Row: Role Selector + Name + Working Dir + Port + Controls */}
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "auto 1fr 150px 210px auto",
                        gap: "12px",
                        alignItems: "center"
                      }}
                    >
                      {/* Role Badge Selector */}
                      <select
                        value={svc.role}
                        onChange={(e) => updateService(svc.id, { role: e.target.value })}
                        style={{
                          background: roleMeta.bg,
                          color: roleMeta.color,
                          border: `1px solid ${roleMeta.border}`,
                          borderRadius: "5px",
                          padding: "7px 10px",
                          fontFamily: "var(--font-mono)",
                          fontSize: "0.74rem",
                          fontWeight: 800,
                          letterSpacing: "0.06em",
                          cursor: "pointer",
                          outline: "none"
                        }}
                      >
                        <option value="backend" style={{ background: "#0d1017", color: "#00e599" }}>
                          BACKEND
                        </option>
                        <option value="frontend" style={{ background: "#0d1017", color: "#38bdf8" }}>
                          FRONTEND
                        </option>
                        <option value="worker" style={{ background: "#0d1017", color: "#f59e0b" }}>
                          WORKER / AUX
                        </option>
                      </select>

                      {/* Service Name Input */}
                      <div>
                        <span className="blueprint-card-label" style={{ display: "block", marginBottom: "3px" }}>
                          Service Label ({(svc.framework || "custom").toUpperCase()})
                        </span>
                        <input
                          type="text"
                          className="text-input"
                          style={{ padding: "6px 10px", fontSize: "0.84rem" }}
                          value={svc.name}
                          onChange={(e) => updateService(svc.id, { name: e.target.value })}
                        />
                      </div>

                      {/* Working Directory Input */}
                      <div>
                        <span className="blueprint-card-label" style={{ display: "block", marginBottom: "3px" }}>
                          Working Dir
                        </span>
                        <input
                          type="text"
                          className="text-input"
                          style={{
                            padding: "6px 10px",
                            fontSize: "0.82rem",
                            fontFamily: "var(--font-mono)"
                          }}
                          placeholder=". or frontend"
                          value={svc.working_dir}
                          onChange={(e) => updateService(svc.id, { working_dir: e.target.value })}
                        />
                      </div>

                      {/* Dedicated Port Input + Live Status Pill Right Next To Commands */}
                      <div>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "3px" }}>
                          <span className="blueprint-card-label">Service Port</span>
                          {svc.enabled && (!pNum || pNum < 1 || pNum > 65535) ? (
                            <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "#fb7185", fontWeight: 700 }}>
                              ▲ REQUIRED
                            </span>
                          ) : svc.enabled && pStatus && !pStatus.in_use && !isDuplicate ? (
                            <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "var(--accent-primary)", fontWeight: 700 }}>
                              ● AVAILABLE
                            </span>
                          ) : svc.enabled && (isOccupied || isDuplicate) ? (
                            <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "#fb7185", fontWeight: 700 }}>
                              ▲ {isDuplicate ? "DUPLICATE" : "OCCUPIED"}
                            </span>
                          ) : null}
                        </div>
                        <input
                          type="number"
                          className="text-input"
                          style={{
                            padding: "6px 10px",
                            fontSize: "0.86rem",
                            fontWeight: 700,
                            fontFamily: "var(--font-mono)",
                            borderColor:
                              isOccupied || isDuplicate || (svc.enabled && (!pNum || pNum < 1 || pNum > 65535))
                                ? "rgba(244, 63, 94, 0.6)"
                                : undefined
                          }}
                          placeholder="8000"
                          value={svc.port}
                          onChange={(e) => updateService(svc.id, { port: e.target.value })}
                        />
                      </div>

                      {/* Enable Checkbox & Remove Tier Button */}
                      <div style={{ display: "flex", alignItems: "center", gap: "8px", paddingTop: "16px" }}>
                        <label
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: "5px",
                            fontFamily: "var(--font-mono)",
                            fontSize: "0.72rem",
                            color: "var(--text-muted)",
                            cursor: "pointer"
                          }}
                        >
                          <input
                            type="checkbox"
                            checked={svc.enabled}
                            onChange={(e) => updateService(svc.id, { enabled: e.target.checked })}
                            style={{ accentColor: roleMeta.color }}
                          />
                          <span>Active</span>
                        </label>

                        {services.length > 1 && (
                          <button
                            type="button"
                            className="btn btn-danger btn-sm"
                            style={{ padding: "5px 9px" }}
                            title="Remove Service Tier"
                            onClick={() => handleRemoveServiceTier(svc.id)}
                          >
                            ✕
                          </button>
                        )}
                      </div>
                    </div>

                    {/* Inline Port Conflict Resolution Banner for this Service Tier */}
                    {isOccupied && pStatus && (
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          flexWrap: "wrap",
                          gap: "10px",
                          background: "rgba(244, 63, 94, 0.1)",
                          border: "1px solid rgba(244, 63, 94, 0.35)",
                          borderRadius: "var(--radius-sm)",
                          padding: "9px 12px"
                        }}
                      >
                        <div style={{ fontSize: "0.79rem", color: "#fda4af" }}>
                          <strong>{roleMeta.label} Port :{pNum} Occupied</strong> by{" "}
                          <strong>{pStatus.processes?.[0]?.process_name || "Process"}</strong> (PID{" "}
                          {pStatus.processes?.[0]?.pid}). Resolve before launching:
                        </div>
                        <div style={{ display: "flex", gap: "8px" }}>
                          {!pStatus.is_protected && (
                            <button
                              type="button"
                              className="btn btn-danger btn-sm"
                              disabled={freeingPortNum === pNum}
                              onClick={() => handleFreePort(pNum)}
                            >
                              {freeingPortNum === pNum ? "Releasing..." : `Free Port :${pNum}`}
                            </button>
                          )}
                          {pStatus.suggested_free_port && pStatus.suggested_free_port !== pNum && (
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              onClick={() => updateService(svc.id, { port: pStatus.suggested_free_port })}
                            >
                              Switch to :{pStatus.suggested_free_port}
                            </button>
                          )}
                        </div>
                      </div>
                    )}

                    {/* Side-by-Side Install & Launch Commands for this Service Tier */}
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "1fr 1.35fr",
                        gap: "12px"
                      }}
                    >
                      <div className="blueprint-command-box" style={{ marginBottom: 0 }}>
                        <div className="blueprint-command-header">
                          <span className="blueprint-command-title">
                            {roleMeta.label} Dependency Install Command
                          </span>
                        </div>
                        <input
                          type="text"
                          className="blueprint-command-input"
                          placeholder="e.g. pip install -r requirements.txt or npm install"
                          value={svc.install_command || ""}
                          onChange={(e) => updateService(svc.id, { install_command: e.target.value })}
                        />
                      </div>

                      <div className="blueprint-command-box" style={{ marginBottom: 0 }}>
                        <div
                          className="blueprint-command-header"
                          style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}
                        >
                          <span className="blueprint-command-title">
                            {roleMeta.label} Launch Command
                          </span>
                          <span
                            style={{
                              fontFamily: "var(--font-mono)",
                              fontSize: "0.7rem",
                              color: roleMeta.color,
                              fontWeight: 700
                            }}
                          >
                            PORT :{svc.port}
                          </span>
                        </div>
                        <input
                          type="text"
                          className="blueprint-command-input"
                          placeholder="e.g. uvicorn main:app --port 8000 or npm run dev -- --port 5173"
                          value={svc.run_command || ""}
                          onChange={(e) => updateService(svc.id, { run_command: e.target.value })}
                        />
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
    </>
  );
}
