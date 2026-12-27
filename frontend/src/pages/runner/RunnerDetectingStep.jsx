import React from "react";

export function RunnerDetectingStep({ repoInput, scanStep }) {
  return (
    <>
        <div style={{ maxWidth: "760px", margin: "0 auto" }}>
          <div className="runner-config-card">
            <div className="detection-scanning-box">
              <div className="radar-wrapper">
                <div className="radar-circle"></div>
                <div className="radar-circle inner"></div>
                <div className="radar-sweep"></div>
                <div className="radar-ripple"></div>
                <div className="radar-circle center-dot"></div>
              </div>

              <h3 style={{ fontFamily: "var(--font-display)", fontSize: "1.2rem", color: "#fff", marginBottom: "6px" }}>
                Technology Stack Detection in Progress
              </h3>
              <p style={{ fontSize: "0.84rem", color: "var(--text-muted)", marginBottom: "16px" }}>
                Scanning repository structure, manifests, and service tiers for:{" "}
                <strong style={{ color: "var(--accent-primary)", fontFamily: "var(--font-mono)" }}>{repoInput}</strong>
              </p>

              <div className="scanning-steps">
                <div className={`scanning-step-item ${scanStep >= 1 ? (scanStep === 1 ? "active" : "done") : ""}`}>
                  {scanStep > 1 ? "✓" : <div className="scanning-spinner" />}
                  <span>Step 1: Locating repository directory & Git metadata</span>
                </div>
                <div className={`scanning-step-item ${scanStep >= 2 ? (scanStep === 2 ? "active" : "done") : ""}`}>
                  {scanStep > 2 ? "✓" : scanStep === 2 ? <div className="scanning-spinner" /> : "·"}
                  <span>Step 2: Inspecting Backend & Frontend dependency manifests</span>
                </div>
                <div className={`scanning-step-item ${scanStep >= 3 ? (scanStep === 3 ? "active" : "done") : ""}`}>
                  {scanStep > 3 ? "✓" : scanStep === 3 ? <div className="scanning-spinner" /> : "·"}
                  <span>Step 3: Synthesizing per-service launch commands & port bindings</span>
                </div>
                <div className={`scanning-step-item ${scanStep >= 4 ? (scanStep === 4 ? "active" : "done") : ""}`}>
                  {scanStep === 4 ? <div className="scanning-spinner" /> : "·"}
                  <span>Step 4: Scanning .env templates, API keys & required AI / Ollama models</span>
                </div>
              </div>
            </div>
          </div>
        </div>
    </>
  );
}
