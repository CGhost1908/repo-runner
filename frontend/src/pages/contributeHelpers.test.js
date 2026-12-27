import test from "node:test";
import assert from "node:assert/strict";
import {
  checkBadge,
  contributionKey,
  contributionStep,
  formatContributeError,
  indexContributions,
  isRunnableCheck,
  runnerUrlForPath,
  verificationNotice,
} from "./contributeHelpers.js";

test("contributionKey joins owner, repo and issue number", () => {
  assert.equal(contributionKey("o", "r", 7), "o/r#7");
  assert.equal(contributionKey("o", "r", "7"), "o/r#7");
});

test("indexContributions maps records by key and skips invalid entries", () => {
  const a = { id: "a", owner: "o", repo: "r", issue_number: 1 };
  const b = { id: "b", owner: "o", repo: "r", issue_number: 2 };
  const index = indexContributions([a, null, "x", { id: "c" }, b]);
  assert.deepEqual(Object.keys(index).sort(), ["o/r#1", "o/r#2"]);
  assert.equal(index["o/r#2"], b);
});

test("indexContributions tolerates non-array input", () => {
  assert.deepEqual(indexContributions(null), {});
  assert.deepEqual(indexContributions({ id: "a" }), {});
});

test("contributionStep follows the record status", () => {
  assert.equal(contributionStep(undefined), "idle");
  assert.equal(contributionStep({ status: "prepared" }), "editing");
  assert.equal(contributionStep({ status: "pr_opened", pr_url: "https://github.com/o/r/pull/1" }), "done");
  assert.equal(contributionStep({ status: "pr_opened" }), "editing");
  assert.equal(contributionStep({ status: "weird" }), "editing");
});

test("formatContributeError explains missing GitHub sign-in", () => {
  assert.match(formatContributeError({ status: 401 }), /gh auth login/);
});

test("formatContributeError prefers server detail, then message", () => {
  assert.equal(formatContributeError({ status: 502, detail: "GitHub API 500" }), "GitHub API 500");
  assert.equal(formatContributeError(new Error("Failed to fetch")), "Failed to fetch");
  assert.equal(formatContributeError(null), "Something went wrong");
});

test("checkBadge describes each runnability verdict", () => {
  assert.deepEqual(checkBadge(null), { label: "Not checked", tone: "never" });
  assert.equal(checkBadge({ verdict: "verified", framework: "flask" }).label, "Verified · flask");
  assert.equal(checkBadge({ verdict: "verified", framework: "flask" }).tone, "success");
  assert.equal(checkBadge({ verdict: "runnable", framework: "fastapi" }).label, "Runnable · fastapi");
  assert.equal(checkBadge({ verdict: "out_of_scope", framework: "library" }).label, "Not runnable · library");
  assert.equal(checkBadge({ verdict: "out_of_scope", framework: "library" }).tone, "failed");
  assert.equal(checkBadge({ verdict: "unknown" }).label, "Needs setup");
  assert.equal(checkBadge({ verdict: "too_large" }).label, "Too large to check");
  assert.equal(checkBadge({ verdict: "error" }).label, "Check failed");
  assert.equal(checkBadge({ verdict: "weird" }).label, "Not checked");
});

test("isRunnableCheck accepts verified and runnable only", () => {
  assert.equal(isRunnableCheck({ verdict: "verified" }), true);
  assert.equal(isRunnableCheck({ verdict: "runnable" }), true);
  assert.equal(isRunnableCheck({ verdict: "unknown" }), false);
  assert.equal(isRunnableCheck(undefined), false);
});

test("verificationNotice explains whether the change was run", () => {
  assert.equal(verificationNotice({ status: "passed" }).ok, true);
  for (const status of ["stale", "failed", "never"]) {
    const n = verificationNotice({ status });
    assert.equal(n.ok, false);
    assert.ok(n.text.length > 10);
  }
  assert.equal(verificationNotice(undefined).ok, false);
});

test("runnerUrlForPath encodes the folder for the Runner page", () => {
  assert.equal(runnerUrlForPath("C:\\w\\contrib a"), "/runner?path=C%3A%5Cw%5Ccontrib%20a");
});
