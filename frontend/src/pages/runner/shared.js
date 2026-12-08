// Kutuphane, CLI, tarayici eklentisi ve GAE araclari calistirilacak bir web uygulamasi degil: dogru cikti bunu soylemek.
export const OUT_OF_SCOPE = {
  gae_platform: "Platform requiring the Google App Engine SDK and dev_appserver; may also need extra services like Redis/Elasticsearch. Automatic start is not supported.",
  library: "This repository is a library: it is meant to be imported by other code, not run as an app.",
  cli: "This repository is a command-line tool: it runs in a terminal and does not serve a web page.",
  browser_extension: "Bu depo bir tarayıcı eklentisidir: tarayıcıya yüklenir ve HTTP sunucusu açmaz."
};

function normalizeFrameworkKey(framework) {
  if (typeof framework !== "string") return "";
  return framework.trim().toLowerCase();
}

export function isDesktopFramework(framework) {
  return normalizeFrameworkKey(framework) === "desktop";
}

export function isDesktopRun(blueprint, runMeta = null) {
  return (
    isDesktopFramework(blueprint?.framework) ||
    Boolean(runMeta?.is_desktop) ||
    isDesktopFramework(runMeta?.framework)
  );
}

export function isOutOfScopeFramework(framework) {
  const key = normalizeFrameworkKey(framework);
  return Boolean(key && Object.prototype.hasOwnProperty.call(OUT_OF_SCOPE, key));
}

export function outOfScopeMessage(framework) {
  const key = normalizeFrameworkKey(framework);
  return key && Object.prototype.hasOwnProperty.call(OUT_OF_SCOPE, key) ? OUT_OF_SCOPE[key] : "";
}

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
