/**
 * Classify a terminal log line into its CSS severity class.
 * Priority: hint -> error -> warning -> success -> info -> "".
 */
export function getTerminalLineClass(text) {
  if (typeof text !== "string" || !text) return "";
  if (text.includes("[HINT]")) return "line-hint";
  if (
    text.includes("[ERROR]") ||
    text.includes("[Hata]") ||
    text.includes("Critical Error") ||
    text.includes("Failed") ||
    text.includes("❌")
  ) {
    return "line-error";
  }
  if (
    text.includes("[WARN]") ||
    text.includes("[RETRY]") ||
    text.includes("WARNING") ||
    text.includes("⚠️")
  ) {
    return "line-warning";
  }
  if (
    text.includes("[SUCCESS]") ||
    text.includes("[OK]") ||
    text.includes("live at") ||
    text.includes("Success") ||
    text.includes("✅")
  ) {
    return "line-success";
  }
  if (text.includes("--> Step") || text.startsWith("$ ") || text.includes("[INFO]")) {
    return "line-info";
  }
  return "";
}
