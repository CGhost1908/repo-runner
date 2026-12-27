import { errorDetail } from "../../api/errors.js";
import { isDesktopFramework } from "./shared.js";

function parsePositivePort(value) {
  if (typeof value === "boolean" || value === null || value === undefined) return null;
  const num = typeof value === "number" ? value : Number(String(value).trim());
  if (!Number.isInteger(num) || num < 1 || num > 65535) return null;
  return num;
}

/**
 * WebSocket log akışı için protokol ve geliştirme portu kurallarına uygun URL üretir.
 * http -> ws, https -> wss; port 7000 veya 5173 ise 127.0.0.1:7001 hedefine yönlendirir.
 */
export function buildLogsWsUrl(runId, locationLike = globalThis.window?.location) {
  if (runId === null || runId === undefined) return "";
  const id = String(runId).trim();
  if (!id) return "";

  const protocolRaw = typeof locationLike?.protocol === "string" ? locationLike.protocol.trim().toLowerCase() : "";
  const wsProtocol = protocolRaw === "https:" ? "wss:" : "ws:";
  const portRaw = locationLike?.port !== undefined && locationLike?.port !== null ? String(locationLike.port).trim() : "";
  const hostRaw = typeof locationLike?.host === "string" ? locationLike.host.trim() : "";

  const host =
    portRaw === "7000" || portRaw === "5173"
      ? "127.0.0.1:7001"
      : hostRaw || "127.0.0.1:7001";

  return `${wsProtocol}//${host}/ws/logs/${encodeURIComponent(id)}`;
}

/**
 * Gelen WebSocket log olayını ayrıştırır ve durum geçiş sinyallerini normalize eder.
 * Bozuk JSON veya eksik alanlarda çökmeden düz metin fallback üretir.
 */
export function normalizeWsLogEvent(rawData) {
  let message = "";

  if (typeof rawData === "string") {
    try {
      const parsed = JSON.parse(rawData);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        if (typeof parsed.message === "string") {
          message = parsed.message;
        } else if (parsed.message !== undefined && parsed.message !== null) {
          message = String(parsed.message);
        } else if (typeof parsed.error === "string") {
          message = parsed.error;
        }
      } else if (parsed !== undefined && parsed !== null) {
        message = String(parsed);
      }
    } catch {
      message = rawData;
    }
  } else if (rawData && typeof rawData === "object" && !Array.isArray(rawData)) {
    if (typeof rawData.message === "string") {
      message = rawData.message;
    } else if (rawData.message !== undefined && rawData.message !== null) {
      message = String(rawData.message);
    }
  } else if (rawData !== undefined && rawData !== null) {
    message = String(rawData);
  }

  const lower = message.toLowerCase();
  if (message.includes("live at") || lower.includes("running in its own window")) {
    return {
      message,
      nextStatus: "running",
      isHealthy: true,
      isLive: true,
      shouldRefresh: true
    };
  }

  if (message.includes("[ERROR]") || message.includes("Critical Error")) {
    return {
      message,
      nextStatus: "error",
      isHealthy: null,
      isLive: false,
      shouldRefresh: false
    };
  }

  return {
    message,
    nextStatus: null,
    isHealthy: null,
    isLive: null,
    shouldRefresh: false
  };
}

/**
 * Runner arayüz adım adından (source | detecting | blueprint | runtime) 1-3 arası adım numarası üretir.
 */
export function getRunnerStepNumber(step) {
  if (step === "runtime") return 3;
  if (step === "detecting" || step === "blueprint") return 2;
  return 1;
}

/**
 * Backend /api/status/{runId} yanıtını runMeta nesnesi ve UI durum geçişlerine normalize eder.
 */
export function normalizeRunStatusState(data, fallbackPort = null) {
  const safe = data && typeof data === "object" && !Array.isArray(data) ? data : {};
  const runMeta = {
    is_desktop: Boolean(safe.is_desktop),
    framework: typeof safe.framework === "string" && safe.framework.trim() ? safe.framework.trim() : null,
    status: typeof safe.status === "string" && safe.status.trim() ? safe.status.trim() : null,
    pid: safe.pid || null,
    window_title: typeof safe.window_title === "string" && safe.window_title.trim() ? safe.window_title.trim() : null,
    executable: typeof safe.executable === "string" && safe.executable.trim() ? safe.executable.trim() : null,
    open_port: parsePositivePort(safe.open_port) || null,
    open_scheme: safe.open_scheme === "https" ? "https" : "http",
    open_path: typeof safe.open_path === "string" && /^\/[\w\-./]*$/.test(safe.open_path) ? safe.open_path : ""
  };

  const normalizedStatus = runMeta.status ? runMeta.status.toLowerCase() : "";
  const isDesktop = runMeta.is_desktop || isDesktopFramework(runMeta.framework);
  const resolvedPort = !isDesktop ? parsePositivePort(safe.port) || parsePositivePort(fallbackPort) : null;

  if (safe.is_healthy) {
    return {
      runMeta,
      uiStatus: "running",
      isHealthy: true,
      isLive: true,
      activePort: isDesktop ? null : runMeta.open_port || resolvedPort
    };
  }

  if (normalizedStatus === "failed" || normalizedStatus === "error") {
    return {
      runMeta,
      uiStatus: "error",
      isHealthy: false,
      isLive: false,
      activePort: null
    };
  }

  if (normalizedStatus === "stopped") {
    return {
      runMeta,
      uiStatus: "stopped",
      isHealthy: false,
      isLive: false,
      activePort: null
    };
  }

  if (normalizedStatus === "processing" || normalizedStatus === "starting" || normalizedStatus === "pending") {
    return {
      runMeta,
      uiStatus: "processing",
      isHealthy: false,
      isLive: null,
      activePort: null
    };
  }

  return {
    runMeta,
    uiStatus: null,
    isHealthy: null,
    isLive: null,
    activePort: null
  };
}

/**
 * Runner üst çubuğundaki durum rozeti için etiket ve CSS sınıfı döndürür.
 */
export function getRunnerStatusBadgeMeta(status, { isDesktop = false, activePort = null } = {}) {
  const normalized = typeof status === "string" ? status.trim().toLowerCase() : "";
  if (normalized === "processing") {
    return { label: "Provisioning...", className: "status-badge status-processing" };
  }
  if (normalized === "running") {
    return {
      label: isDesktop ? "Live (DESKTOP)" : `Live (:${activePort ?? ""})`,
      className: "status-badge status-running"
    };
  }
  if (normalized === "stopped") {
    return { label: "Stopped", className: "status-badge status-stopped" };
  }
  if (normalized === "error") {
    return { label: "Failed", className: "status-badge status-stopped" };
  }
  return { label: "Standby", className: "status-badge status-ready" };
}

/**
 * Ortam değişkeni payload'ını override nesnesi veya {key, value} dizisinden temizleyip üretir.
 * Anahtar ve değerleri trimler; boş anahtar veya boş değerli girdileri eler.
 */
export function buildEnvVarsPayload(overrideEnvVars = null, envVars = []) {
  const envVarsPayload = {};

  if (overrideEnvVars && typeof overrideEnvVars === "object" && !Array.isArray(overrideEnvVars)) {
    for (const [rawKey, rawVal] of Object.entries(overrideEnvVars)) {
      const key = String(rawKey ?? "").trim();
      if (!key || rawVal === undefined || rawVal === null) continue;
      const val = String(rawVal).trim();
      if (val !== "") {
        envVarsPayload[key] = val;
      }
    }
    return envVarsPayload;
  }

  const list = Array.isArray(overrideEnvVars) ? overrideEnvVars : Array.isArray(envVars) ? envVars : [];
  for (const item of list) {
    if (!item || typeof item !== "object") continue;
    const key = typeof item.key === "string" ? item.key.trim() : String(item.key ?? "").trim();
    const val = item.value !== undefined && item.value !== null ? String(item.value).trim() : "";
    if (key && val !== "") {
      envVarsPayload[key] = val;
    }
  }

  return envVarsPayload;
}

/**
 * Aktif servisler arasından önizleme portunu seçer (frontend önceliği, sonra birincil servis, targetPort, 8000).
 * Desktop modunda önizleme portu olmadığı için null döner.
 */
export function selectPreviewPort(services, { targetPort = null, isDesktop = false, fallbackPort = 8000 } = {}) {
  if (isDesktop) return null;

  const safeFallback = parsePositivePort(fallbackPort) || 8000;
  const safeTarget = parsePositivePort(targetPort);
  const list = Array.isArray(services)
    ? services.filter((s) => s && typeof s === "object" && s.enabled !== false)
    : [];

  const frontendSvc = list.find((s) => s.role === "frontend");
  const frontendPort = parsePositivePort(frontendSvc?.port);
  if (frontendPort) return frontendPort;

  const primaryPort = parsePositivePort(list[0]?.port);
  if (primaryPort) return primaryPort;

  return safeTarget || safeFallback;
}

/**
 * Gösterilecek portu seçer. Backend açılacak adresi sonradan bildirirse (ayrı arayüz ya da uygulamanın kendi portu)
 * bir kez ona geçilir; sonrasında kullanıcının seçtiği port korunur.
 */
export function nextActivePort(prev, pollState, adoptedPort = null) {
  const openPort = pollState?.runMeta?.open_port || null;
  if (openPort && openPort !== adoptedPort) return openPort;
  return prev || pollState?.activePort || null;
}

/**
 * Seçilen önizleme portuna göre önizleme URL'si üretir; desktop veya geçersiz portta boş string döner.
 */
export function selectPreviewUrl(services, { targetPort = null, isDesktop = false, fallbackPort = 8000, host = "127.0.0.1" } = {}) {
  const port = selectPreviewPort(services, { targetPort, isDesktop, fallbackPort });
  if (!port) return "";
  const safeHost = typeof host === "string" && host.trim() ? host.trim() : "127.0.0.1";
  return `http://${safeHost}:${port}`;
}

const ACTION_FALLBACKS = {
  detect: "Could not analyze repository.",
  run: "Failed to start repository execution.",
  stop: "Failed to stop execution.",
  status: "Could not fetch run status.",
  free_port: "Could not free port."
};

/**
 * Tespit, çalıştırma, durdurma ve port boşaltma hatalarını tutarlı, okunur mesaja dönüştürür.
 */
export function formatRunnerError(action, err) {
  const fallback = ACTION_FALLBACKS[action] || "Runner operation failed.";

  if (typeof err === "string") {
    return err.trim() || fallback;
  }

  if (err && typeof err === "object" && (err.status !== undefined || err.data !== undefined)) {
    const detail = errorDetail(err.data, err.status || 0, err.statusText || "");
    if (detail) return detail;
  }

  if (err?.name === "AbortError") {
    return `${fallback} Request timed out or was cancelled.`;
  }

  if (err?.name === "SyntaxError") {
    return `${fallback} Received invalid JSON response from server.`;
  }

  if (err?.name === "TypeError") {
    const detail = typeof err.message === "string" && err.message.trim() ? ` (${err.message.trim()})` : "";
    return `${fallback} Could not reach backend server${detail}.`;
  }

  if (typeof err?.message === "string" && err.message.trim()) {
    return err.message.trim();
  }

  return fallback;
}
