import test from "node:test";
import assert from "node:assert/strict";
import { errorDetail } from "./errors.js";

test("falls back to statusText or HTTP status for undefined, empty object, empty string, or empty array detail", () => {
  assert.equal(errorDetail(undefined, 503, "Service Unavailable"), "Service Unavailable");
  assert.equal(errorDetail({}, 500, ""), "HTTP 500");
  assert.equal(errorDetail({ detail: "" }, 400, "Bad Request"), "Bad Request");
  assert.equal(errorDetail({ detail: [] }, 422, ""), "HTTP 422");
});

test("falls back when detail is a primitive number or boolean", () => {
  assert.equal(errorDetail({ detail: 404 }, 404, "Not Found"), "Not Found");
  assert.equal(errorDetail({ detail: false }, 502, ""), "HTTP 502");
});

test("formats nested 422 loc paths and handles missing loc or msg", () => {
  const data = {
    detail: [
      { loc: ["body", "services", 0, "port"], msg: "geçersiz port değeri" },
      { loc: null, msg: "eksik alan" },
      { loc: ["query", "q"], msg: null }
    ]
  };
  assert.equal(
    errorDetail(data, 422, "Unprocessable Entity"),
    "services.0.port: geçersiz port değeri; eksik alan; query.q: "
  );
});

test("stringifies object detail when message is missing or empty and clips at 300 chars", () => {
  const shortObj = { detail: { code: "E_YETKİ", message: "" } };
  assert.equal(errorDetail(shortObj, 403, "Forbidden"), JSON.stringify(shortObj.detail));

  const longObj = { detail: { hata: "ğüşiöç".repeat(60) } };
  const clipped = errorDetail(longObj, 400, "Bad Request");
  assert.equal(clipped.length, 300);
});

test("handles undefined statusText and status 0 gracefully", () => {
  assert.equal(errorDetail(null, 0, undefined), "HTTP 0");
  assert.equal(errorDetail({ detail: null }, 504), "HTTP 504");
});
