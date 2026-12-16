import React from "react";

// Riskli komut kapisi: backend'in deterministik kurallarina uyan komutlar onaylanmadan calismaz.
export function RiskyCommandCard({ info, approved, setApproved }) {
  if (!info || !info.risks || info.risks.length === 0) return null;
  return (
    <div
      role="region"
      aria-label="Risky command approval"
      style={{
        border: "1px solid rgba(239, 68, 68, 0.5)",
        background: "rgba(239, 68, 68, 0.08)",
        borderRadius: "8px",
        padding: "14px 16px"
      }}
    >
      <div style={{ fontWeight: 600, color: "#ef4444", marginBottom: "6px" }}>
        Risky commands — approve before running
      </div>
      <p style={{ fontSize: "0.82rem", color: "var(--text-muted)", marginBottom: "10px" }}>
        These commands can change your system outside the repository or run code downloaded from the internet.
      </p>
      <ul style={{ fontSize: "0.82rem", margin: "0 0 10px", paddingLeft: "18px" }}>
        {info.risks.map((r, i) => (
          <li key={`${r.rule}-${i}`} style={{ marginBottom: "4px" }}>
            <code style={{ wordBreak: "break-all" }}>{r.command}</code> — {r.reason}
          </li>
        ))}
      </ul>
      <label style={{ display: "flex", gap: "8px", alignItems: "center", fontSize: "0.85rem", cursor: "pointer" }}>
        <input type="checkbox" checked={approved} onChange={(e) => setApproved(e.target.checked)} />
        I understand the risk and want to run these commands
      </label>
    </div>
  );
}
