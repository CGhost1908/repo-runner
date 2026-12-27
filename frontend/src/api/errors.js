/**
 * Format an API error payload into a readable string.
 * @param {unknown} data
 * @param {number} status
 * @param {string} [statusText]
 * @returns {string}
 */
export function errorDetail(data, status, statusText) {
  const d = data?.detail;
  if (typeof d === "string" && d) {
    return d;
  }
  if (Array.isArray(d) && d.length > 0) {
    return d
      .map((item) => {
        const loc = Array.isArray(item?.loc)
          ? item.loc.filter((part) => part !== "body").join(".")
          : "";
        const msg = item?.msg ?? "";
        return loc ? `${loc}: ${msg}` : String(msg);
      })
      .join("; ");
  }
  if (d && typeof d === "object" && !Array.isArray(d)) {
    const text =
      typeof d.message === "string" && d.message
        ? d.message
        : JSON.stringify(d);
    return text.slice(0, 300);
  }
  return statusText || `HTTP ${status}`;
}
