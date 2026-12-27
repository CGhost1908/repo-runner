import test from "node:test";
import assert from "node:assert/strict";
import {
  LABELS,
  buildDiscoverParams,
  buildDiscoverUrl,
  daysAgo,
  extractRetryAfter,
  formatDiscoverNetworkError,
  formatStars,
  normalizeFilterText,
  normalizeRepo,
  normalizeRepoList,
  parseDiscoverResponseError,
  safeHttpUrl,
  splitRepoFullName,
  canLoadMore,
  MAX_DISCOVER_PAGE,
  mergeRepoPages,
} from "./discoverHelpers.js";

test("normalizeFilterText trims and collapses internal whitespace and handles non-strings", () => {
  assert.equal(normalizeFilterText("  fast   api  "), "fast api");
  assert.equal(normalizeFilterText("   "), "");
  assert.equal(normalizeFilterText(null), "");
  assert.equal(normalizeFilterText(undefined), "");
  assert.equal(normalizeFilterText(42), "");
});

test("buildDiscoverParams and buildDiscoverUrl normalize filters and omit empty optional params", () => {
  const params = buildDiscoverParams({
    label: "  help   wanted ",
    language: " TypeScript ",
    query: "  cli   tool ",
  });
  assert.equal(params.get("label"), "help wanted");
  assert.equal(params.get("language"), "TypeScript");
  assert.equal(params.get("q"), "cli tool");

  assert.equal(
    buildDiscoverUrl({ label: "beginner", language: "   ", query: "" }),
    "/api/discover/issues?label=beginner"
  );
});

test("buildDiscoverParams falls back to default label when label is missing or blank", () => {
  const params = buildDiscoverParams({ label: "   ", language: null, query: undefined });
  assert.equal(params.get("label"), LABELS[0]);
  assert.equal(params.has("language"), false);
  assert.equal(params.has("q"), false);
  assert.equal(buildDiscoverParams(null).get("label"), LABELS[0]);
});

test("formatStars formats valid counts including zero", () => {
  assert.equal(formatStars(0), "0");
  assert.equal(formatStars(42), "42");
  assert.equal(formatStars(12345), "12,345");
  assert.equal(formatStars("9876"), "9,876");
});

test("formatStars returns em-dash safely for null, undefined, NaN, negative, or boolean inputs", () => {
  assert.equal(formatStars(null), "—");
  assert.equal(formatStars(undefined), "—");
  assert.equal(formatStars(""), "—");
  assert.equal(formatStars(NaN), "—");
  assert.equal(formatStars(Infinity), "—");
  assert.equal(formatStars(-5), "—");
  assert.equal(formatStars(true), "—");
  assert.equal(formatStars("not-a-number"), "—");
});

test("daysAgo formats today and past days deterministically", () => {
  const now = Date.UTC(2026, 11, 8, 12, 0, 0);
  assert.equal(daysAgo("2026-12-08T10:00:00Z", now), "today");
  assert.equal(daysAgo("2026-12-09T00:00:00Z", now), "today");
  assert.equal(daysAgo("2026-12-05T12:00:00Z", now), "3d ago");
  assert.equal(daysAgo(new Date(Date.UTC(2026, 11, 1, 12, 0, 0)), now), "7d ago");
});

test("daysAgo returns '?' safely on missing or invalid dates without NaN", () => {
  const now = Date.UTC(2026, 11, 8, 12, 0, 0);
  assert.equal(daysAgo(null, now), "?");
  assert.equal(daysAgo(undefined, now), "?");
  assert.equal(daysAgo("", now), "?");
  assert.equal(daysAgo("   ", now), "?");
  assert.equal(daysAgo("not-a-date", now), "?");
  assert.equal(daysAgo(12345, now), "?");
});

test("extractRetryAfter reads detail.retry_after and Retry-After numeric or HTTP-date headers", () => {
  const now = Date.UTC(2026, 11, 8, 12, 0, 0);
  assert.equal(extractRetryAfter({ retry_after: 12.2 }, null, now), 13);
  assert.equal(extractRetryAfter(null, new Headers({ "Retry-After": "45" }), now), 45);
  assert.equal(extractRetryAfter(null, { "retry-after": "Wed, 08 Dec 2026 12:01:00 GMT" }, now), 60);
  assert.equal(extractRetryAfter(null, { "Retry-After": "0" }, now), 0);
});

test("parseDiscoverResponseError handles 429 rate limits with and without detail message", () => {
  const withMsg = parseDiscoverResponseError({
    status: 429,
    data: { detail: { message: "Rate limit exceeded", retry_after: 30.4 } },
  });
  assert.deepEqual(withMsg, { message: "Rate limit exceeded", retryAfter: 31 });

  const withoutMsg = parseDiscoverResponseError({
    status: 429,
    headers: new Headers({ "Retry-After": "15" }),
  });
  assert.equal(withoutMsg.retryAfter, 15);
  assert.match(withoutMsg.message, /15 sn/);
});

test("parseDiscoverResponseError handles 403 rate limits vs ordinary 403 errors", () => {
  const rate403 = parseDiscoverResponseError({
    status: 403,
    headers: { "Retry-After": "20" },
    data: null,
  });
  assert.equal(rate403.retryAfter, 20);
  assert.match(rate403.message, /rate limit/i);

  const auth403 = parseDiscoverResponseError({
    status: 403,
    data: { detail: "Bu istek yerel olmayan kaynaktan geldi" },
  });
  assert.deepEqual(auth403, {
    message: "Bu istek yerel olmayan kaynaktan geldi",
    retryAfter: 0,
  });
});

test("parseDiscoverResponseError formats non-JSON HTML and plain-text error responses", () => {
  const htmlErr = parseDiscoverResponseError({
    status: 502,
    statusText: "Bad Gateway",
    data: null,
    rawText: "<!DOCTYPE html><html><body>502 Bad Gateway</body></html>",
  });
  assert.equal(htmlErr.retryAfter, 0);
  assert.match(htmlErr.message, /non-JSON response.*HTTP 502/);

  const textErr = parseDiscoverResponseError({
    status: 500,
    data: null,
    rawText: "upstream timeout",
  });
  assert.match(textErr.message, /upstream timeout/);
});

test("parseDiscoverResponseError formats 422 detail arrays and HTTP status fallback", () => {
  const valErr = parseDiscoverResponseError({
    status: 422,
    data: { detail: [{ msg: "invalid label" }, { msg: "invalid page" }] },
  });
  assert.equal(valErr.message, "invalid label; invalid page");

  const fallback = parseDiscoverResponseError({ status: 503, statusText: "Service Unavailable" });
  assert.equal(fallback.message, "Service Unavailable");
});

test("formatDiscoverNetworkError handles TypeError/Failed to fetch, SyntaxError, and AbortError", () => {
  assert.equal(formatDiscoverNetworkError(new TypeError("Failed to fetch")), "Could not reach the server (network error or backend not running)");
  assert.equal(formatDiscoverNetworkError(new Error("NetworkError when attempting to fetch resource.")), "Could not reach the server (network error or backend not running)");
  assert.equal(formatDiscoverNetworkError(new SyntaxError("Unexpected token '<'")), "The server sent an invalid (non-JSON) response");

  const abortErr = new Error("Aborted");
  abortErr.name = "AbortError";
  assert.equal(formatDiscoverNetworkError(abortErr), "");
});

test("safeHttpUrl permits http/https URLs and rejects unsafe or invalid URLs", () => {
  assert.equal(safeHttpUrl(" https://github.com/org/repo "), "https://github.com/org/repo");
  assert.equal(safeHttpUrl("http://localhost:8000/repo"), "http://localhost:8000/repo");
  assert.equal(safeHttpUrl("javascript:alert(1)"), "");
  assert.equal(safeHttpUrl("data:text/html,<h1>x</h1>"), "");
  assert.equal(safeHttpUrl("not a url"), "");
  assert.equal(safeHttpUrl(null), "");
});

test("splitRepoFullName splits valid owner/name and rejects malformed values", () => {
  assert.deepEqual(splitRepoFullName(" pallets / flask "), { owner: "pallets", name: "flask" });
  assert.deepEqual(splitRepoFullName("invalid-no-slash"), { owner: "", name: "" });
  assert.deepEqual(splitRepoFullName("owner/"), { owner: "", name: "" });
  assert.deepEqual(splitRepoFullName("/repo"), { owner: "", name: "" });
  assert.deepEqual(splitRepoFullName("a/b/c"), { owner: "", name: "" });
  assert.deepEqual(splitRepoFullName(null), { owner: "", name: "" });
});

test("normalizeRepo and normalizeRepoList guard against missing/null fields and invalid items", () => {
  assert.deepEqual(normalizeRepoList(null), []);
  const repos = normalizeRepoList([
    null,
    "bad",
    {
      full_name: "acme/widget",
      url: "javascript:alert(1)",
      stars: null,
      pushed_at: undefined,
      language: null,
      description: "  Demo repo  ",
      has_recipe: 1,
      issues: [
        null,
        { number: 7, title: "  Fix bug ", url: "https://github.com/acme/widget/issues/7", comments: -2 },
        { number: 9, title: "", url: "ftp://bad", comments: "4" },
      ],
    },
  ]);

  assert.equal(repos.length, 1);
  assert.equal(repos[0].full_name, "acme/widget");
  assert.equal(repos[0].owner, "acme");
  assert.equal(repos[0].name, "widget");
  assert.equal(repos[0].url, "");
  assert.equal(repos[0].stars, null);
  assert.equal(repos[0].pushed_at, null);
  assert.equal(repos[0].language, "");
  assert.equal(repos[0].description, "Demo repo");
  assert.equal(repos[0].has_recipe, true);
  assert.equal(repos[0].issues.length, 2);
  assert.deepEqual(repos[0].issues[0], {
    number: 7,
    title: "Fix bug",
    url: "https://github.com/acme/widget/issues/7",
    comments: 0,
  });
  assert.deepEqual(repos[0].issues[1], {
    number: 9,
    title: "(Untitled issue)",
    url: "",
    comments: 4,
  });
});

test("normalizeRepo keeps repo size and a valid runnability check", () => {
  const repo = normalizeRepo({
    full_name: "o/r", size_kb: 2048, check: { verdict: "runnable", framework: "fastapi" },
  });
  assert.equal(repo.size_kb, 2048);
  assert.deepEqual(repo.check, { verdict: "runnable", framework: "fastapi" });
});

test("normalizeRepo drops malformed size and check", () => {
  const repo = normalizeRepo({ full_name: "o/r", size_kb: "big", check: "yes" });
  assert.equal(repo.size_kb, 0);
  assert.equal(repo.check, null);
  assert.equal(normalizeRepo({ full_name: "o/r", check: { framework: "x" } }).check, null);
});

test("buildDiscoverUrl adds page only after the first page", () => {
  assert.equal(buildDiscoverUrl({ label: "beginner" }), "/api/discover/issues?label=beginner");
  assert.equal(buildDiscoverUrl({ label: "beginner", page: 1 }), "/api/discover/issues?label=beginner");
  assert.equal(buildDiscoverUrl({ label: "beginner", page: 3 }), "/api/discover/issues?label=beginner&page=3");
  assert.equal(buildDiscoverUrl({ label: "beginner", page: "x" }), "/api/discover/issues?label=beginner");
});

test("mergeRepoPages appends new repos and merges issues of repeated repos", () => {
  const a = [{ full_name: "o/a", issues: [{ number: 1 }] }, { full_name: "o/b", issues: [{ number: 5 }] }];
  const b = [{ full_name: "o/b", issues: [{ number: 5 }, { number: 6 }] }, { full_name: "o/c", issues: [] }];
  const merged = mergeRepoPages(a, b);
  assert.deepEqual(merged.map((r) => r.full_name), ["o/a", "o/b", "o/c"]);
  assert.deepEqual(merged[1].issues.map((i) => i.number), [5, 6]);
  assert.deepEqual(a[1].issues.map((i) => i.number), [5]); // inputs untouched
});

test("canLoadMore stops at GitHub's last search page or an empty page", () => {
  assert.equal(canLoadMore(1, 20), true);
  assert.equal(canLoadMore(3, 0), false);
  assert.equal(canLoadMore(MAX_DISCOVER_PAGE, 20), false);
});
