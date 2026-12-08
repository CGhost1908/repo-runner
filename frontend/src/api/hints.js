const MAX_HINT_LEN = 300;
const INIT_PREFIX = "README init adımı";
const OOM_PREFIX = "Ortamsal (bellek)";
const SECURITY_PREFIX = "Güvenlik:";
// Fix #85: environmental (disk / Docker / clone lock) messages; prefix match only.
const ENV_PREFIXES = ["Ortamsal:", "Ortamsal ("];
// Fix #100: out-of-scope (Fix #99) and required-arg usage (Fix #34) messages; prefix match only.
const SCOPE_PREFIXES = ["Kapsam dışı (", "Kapsam dışı:"];
const USAGE_PREFIX = "Uygulama zorunlu bir argüman bekliyor";

function clip(text) {
  return text.length > MAX_HINT_LEN ? text.slice(0, MAX_HINT_LEN) : text;
}

function stripLogPrefix(line) {
  let s = line.trim();
  if (s.startsWith("[HINT] ")) {
    s = s.slice(7).trim();
  } else if (s.startsWith("[ERROR] Critical Error: ")) {
    s = s.slice(24).trim();
  } else if (s.startsWith("[ERROR] ")) {
    s = s.slice(8).trim();
  }
  return s;
}

/**
 * Extract actionable user-facing hints (init notes, OOM, security, environmental, scope, usage) from detect analysis and run state.
 * @param {object|null|undefined} analysis
 * @param {object|null|undefined} runState
 * @returns {Array<{kind: 'init'|'oom'|'security'|'env'|'scope'|'usage'|'info', text: string}>}
 */
export function runHints(analysis, runState) {
  if (!analysis && !runState) return [];

  const results = [];
  const seen = new Set();

  const push = (kind, raw) => {
    if (typeof raw !== "string") return;
    const text = clip(raw.trim());
    if (!text || seen.has(text)) return;
    seen.add(text);
    results.push({ kind, text });
  };

  if (analysis && typeof analysis === "object") {
    const noteLists = [analysis.detected_files, analysis.notes];
    for (const list of noteLists) {
      if (!Array.isArray(list)) continue;
      for (const item of list) {
        if (typeof item !== "string") continue;
        const s = item.trim();
        if (s.startsWith(INIT_PREFIX)) {
          push("init", s);
        }
      }
    }
  }

  if (runState && typeof runState === "object") {
    const candidates = [];
    if (typeof runState.error === "string") candidates.push(runState.error.trim());
    if (typeof runState.status === "string") candidates.push(runState.status.trim());
    if (Array.isArray(runState.logs)) {
      for (const line of runState.logs) {
        if (typeof line === "string") candidates.push(stripLogPrefix(line));
      }
    }
    for (const s of candidates) {
      if (s.startsWith(OOM_PREFIX)) {
        push("oom", s);
      } else if (ENV_PREFIXES.some((p) => s.startsWith(p))) {
        push("env", s);
      } else if (s.startsWith(SECURITY_PREFIX)) {
        push("security", s);
      } else if (SCOPE_PREFIXES.some((p) => s.startsWith(p))) {
        push("scope", s);
      } else if (s.startsWith(USAGE_PREFIX)) {
        push("usage", s);
      }
    }
  }

  return results;
}
