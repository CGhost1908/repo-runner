import { request } from "./contribute";

// Shallow-clones the repo on the backend and detects whether Repo Runner can start it.
export const checkRunnable = ({ full_name, pushed_at, size_kb }) =>
  request("/api/discover/check", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ full_name, pushed_at, size_kb }),
  });
