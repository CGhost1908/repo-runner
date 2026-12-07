import test from "node:test";
import assert from "node:assert/strict";
import { errorDetail } from "./errors.js";

test("returns non-empty string detail unchanged", () => {
  assert.equal(errorDetail({ detail: "Project not found" }, 404, "Not Found"), "Project not found");
});

test("formats a 422 list with 1 item", () => {
  const data = { detail: [{ loc: ["body", "repo_url"], msg: "field required", type: "value_error" }] };
  assert.equal(errorDetail(data, 422, "Unprocessable Entity"), "repo_url: field required");
});

test("formats a 422 list with 2 items", () => {
  const data = {
    detail: [
      { loc: ["body", "repo_url"], msg: "field required" },
      { loc: ["body", "port"], msg: "value is not a valid integer" }
    ]
  };
  assert.equal(
    errorDetail(data, 422, "Unprocessable Entity"),
    "repo_url: field required; port: value is not a valid integer"
  );
});

test("uses msg alone when loc is empty after removing body", () => {
  const data = { detail: [{ loc: ["body"], msg: "invalid request" }] };
  assert.equal(errorDetail(data, 422, "Unprocessable Entity"), "invalid request");
});

test("returns object message when detail is an object with message", () => {
  const data = { detail: { message: "Rate limit exceeded", retry_after: 60 } };
  assert.equal(errorDetail(data, 429, "Too Many Requests"), "Rate limit exceeded");
});

test("falls back to statusText when detail is null", () => {
  assert.equal(errorDetail(null, 502, "Bad Gateway"), "Bad Gateway");
});

test("falls back to HTTP status when detail is null and statusText is empty", () => {
  assert.equal(errorDetail(null, 500, ""), "HTTP 500");
});

test("truncates a long object detail to at most 300 characters", () => {
  const data = { detail: { payload: "x".repeat(500) } };
  const result = errorDetail(data, 400, "Bad Request");
  assert.ok(result.length <= 300);
  assert.equal(result.length, 300);
});

test("preserves Turkish 403 middleware message unchanged", () => {
  const msg = "Bu istek yerel olmayan kaynaktan geldiği için reddedildi";
  assert.equal(errorDetail({ detail: msg }, 403, "Forbidden"), msg);
});
