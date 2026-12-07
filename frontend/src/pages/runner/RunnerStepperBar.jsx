import React from "react";

export function RunnerStepperBar({ blueprint, currentRunId, getStatusBadge, setStep, status, stepNumber }) {
  return (
    <>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          background: "var(--bg-card)",
          border: "1px solid var(--border-subtle)",
          borderRadius: "var(--radius-lg)",
          padding: "12px 20px",
          marginBottom: "22px",
          flexWrap: "wrap",
          gap: "12px"
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "14px", flexWrap: "wrap" }}>
          <button
            type="button"
            onClick={() => status !== "processing" && setStep("source")}
            style={{
              background: "none",
              border: "none",
              display: "flex",
              alignItems: "center",
              gap: "8px",
              cursor: status === "processing" ? "default" : "pointer",
              color: stepNumber === 1 ? "var(--accent-primary)" : "var(--text-main)",
              fontFamily: "var(--font-mono)",
              fontSize: "0.78rem",
              fontWeight: 700
            }}
          >
            <span
              style={{
                width: "22px",
                height: "22px",
                borderRadius: "4px",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                background: stepNumber >= 1 ? "rgba(0, 229, 153, 0.16)" : "var(--bg-card-alt)",
                border: stepNumber === 1 ? "1px solid var(--accent-primary)" : "1px solid var(--border-subtle)",
                color: stepNumber >= 1 ? "var(--accent-primary)" : "var(--text-dim)"
              }}
            >
              1
            </span>
            <span>1. REPOSITORY SOURCE</span>
          </button>

          <span style={{ color: "var(--text-faint)", fontFamily: "var(--font-mono)" }}>//</span>

          <button
            type="button"
            disabled={!blueprint || status === "processing"}
            onClick={() => blueprint && setStep("blueprint")}
            style={{
              background: "none",
              border: "none",
              display: "flex",
              alignItems: "center",
              gap: "8px",
              cursor: blueprint && status !== "processing" ? "pointer" : "default",
              color: stepNumber === 2 ? "var(--accent-primary)" : blueprint ? "var(--text-main)" : "var(--text-dim)",
              fontFamily: "var(--font-mono)",
              fontSize: "0.78rem",
              fontWeight: 700
            }}
          >
            <span
              style={{
                width: "22px",
                height: "22px",
                borderRadius: "4px",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                background: stepNumber >= 2 ? "rgba(0, 229, 153, 0.16)" : "var(--bg-card-alt)",
                border: stepNumber === 2 ? "1px solid var(--accent-primary)" : "1px solid var(--border-subtle)",
                color: stepNumber >= 2 ? "var(--accent-primary)" : "var(--text-dim)"
              }}
            >
              2
            </span>
            <span>2. STACK DETECTION & BLUEPRINT</span>
          </button>

          <span style={{ color: "var(--text-faint)", fontFamily: "var(--font-mono)" }}>//</span>

          <button
            type="button"
            disabled={!currentRunId}
            onClick={() => currentRunId && setStep("runtime")}
            style={{
              background: "none",
              border: "none",
              display: "flex",
              alignItems: "center",
              gap: "8px",
              cursor: currentRunId ? "pointer" : "default",
              color: stepNumber === 3 ? "var(--accent-primary)" : currentRunId ? "var(--text-main)" : "var(--text-dim)",
              fontFamily: "var(--font-mono)",
              fontSize: "0.78rem",
              fontWeight: 700
            }}
          >
            <span
              style={{
                width: "22px",
                height: "22px",
                borderRadius: "4px",
                display: "inline-flex",
                alignItems: "center",
                justifyContent: "center",
                background: stepNumber === 3 ? "rgba(0, 229, 153, 0.16)" : "var(--bg-card-alt)",
                border: stepNumber === 3 ? "1px solid var(--accent-primary)" : "1px solid var(--border-subtle)",
                color: stepNumber === 3 ? "var(--accent-primary)" : "var(--text-dim)"
              }}
            >
              3
            </span>
            <span>3. LIVE EXECUTION</span>
          </button>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
          {getStatusBadge()}
        </div>
      </div>
    </>
  );
}
