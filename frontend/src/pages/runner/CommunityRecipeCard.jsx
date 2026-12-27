import React from "react";

// Topluluk tarifi baskasinin yazdigi komutlar demek: calistirmadan once hepsi gosterilir, kullanici onaylar.
export function CommunityRecipeCard({ recipe, approved, setApproved }) {
  if (!recipe) return null;
  return (
    <div
      role="region"
      aria-label="Community recipe approval"
      style={{
        border: "1px solid rgba(245, 158, 11, 0.45)",
        background: "rgba(245, 158, 11, 0.08)",
        borderRadius: "8px",
        padding: "14px 16px"
      }}
    >
      <div style={{ fontWeight: 600, color: "#f59e0b", marginBottom: "6px" }}>
        Community recipe — review before running
      </div>
      <p style={{ fontSize: "0.82rem", color: "var(--text-muted)", marginBottom: "10px" }}>
        These commands were shared by another user for <strong style={{ color: "#fff" }}>{recipe.repo}</strong>
        {recipe.commit ? ` @ ${recipe.commit.slice(0, 7)}` : ""}
        {recipe.same_commit ? " (same commit as yours)." : " (a different commit — it may not match your checkout)."}{" "}
        They will run on your machine.
      </p>
      <p style={{ fontSize: "0.82rem", marginBottom: "10px" }}>
        {recipe.total_runs > 0
          ? `Worked on ${recipe.success_runs} of ${recipe.total_runs} machines that ran it.`
          : "No one has reported running this recipe yet."}
      </p>
      <pre
        style={{
          background: "rgba(0,0,0,0.35)",
          padding: "10px",
          borderRadius: "6px",
          fontSize: "0.8rem",
          whiteSpace: "pre-wrap",
          wordBreak: "break-all",
          margin: "0 0 10px"
        }}
      >
        {recipe.commands.map((c) => `$ ${c}`).join("\n")}
      </pre>
      {recipe.env_keys.length > 0 && (
        <p style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginBottom: "10px" }}>
          Expects environment keys (values are never shared): {recipe.env_keys.join(", ")}
        </p>
      )}
      <label style={{ display: "flex", gap: "8px", alignItems: "center", fontSize: "0.85rem", cursor: "pointer" }}>
        <input type="checkbox" checked={approved} onChange={(e) => setApproved(e.target.checked)} />
        I reviewed these commands and want to run them
      </label>
    </div>
  );
}
