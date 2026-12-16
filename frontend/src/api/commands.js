import { request } from "./contribute.js";

// Commands the backend will run for the enabled service tiers (blank ones dropped).
export const commandsOf = (services) =>
  (services || [])
    .filter((s) => s && s.enabled)
    .flatMap((s) => [s.install_command, s.run_command])
    .filter((c) => typeof c === "string" && c.trim());

// Deterministic risk rules on the backend: risky commands and the fingerprint an approval binds to.
export const assessCommands = (commands) =>
  request("/api/commands/assess", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ commands }),
  });
