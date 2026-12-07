export const ROLE_STYLES = {
  backend: {
    label: "BACKEND",
    color: "#00e599",
    bg: "rgba(0, 229, 153, 0.12)",
    border: "rgba(0, 229, 153, 0.35)"
  },
  frontend: {
    label: "FRONTEND",
    color: "#38bdf8",
    bg: "rgba(56, 189, 248, 0.12)",
    border: "rgba(56, 189, 248, 0.35)"
  },
  worker: {
    label: "WORKER / AUX",
    color: "#f59e0b",
    bg: "rgba(245, 158, 11, 0.12)",
    border: "rgba(245, 158, 11, 0.35)"
  }
};

export function syncPortInCommand(cmdStr, newPortRaw) {
  if (!cmdStr) return cmdStr;
  const val = newPortRaw === null || newPortRaw === undefined ? "" : String(newPortRaw).trim();
  return cmdStr
    .replace(/(--port=)\d*/g, `$1${val}`)
    .replace(/(--port\s+)\d*/g, `$1${val}`)
    .replace(/(--server\.port=)\d*/g, `$1${val}`)
    .replace(/(--server\.port\s+)\d*/g, `$1${val}`)
    .replace(/(-p\s+)\d*/g, `$1${val}`)
    .replace(/(\bPORT=)\d*/g, `$1${val}`)
    .replace(/(http\.server\s+)\d*/g, `$1${val}`)
    .replace(/((?:0\.0\.0\.0|127\.0\.0\.1|localhost):)\d*/g, `$1${val}`);
}
