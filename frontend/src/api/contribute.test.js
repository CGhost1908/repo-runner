import test, { afterEach } from "node:test";
import assert from "node:assert/strict";
import { request } from "./contribute.js";

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

test("request throws readable error on 422 validation list", async () => {
  globalThis.fetch = async () => ({
    ok: false,
    status: 422,
    statusText: "Unprocessable Entity",
    json: async () => ({
      detail: [{ loc: ["body", "repo_url"], msg: "field required", type: "value_error.missing" }]
    })
  });

  await assert.rejects(
    () => request("/api/contribute/start", { method: "POST" }),
    (err) => {
      assert.equal(err.status, 422);
      assert.equal(err.detail, "repo_url: field required");
      assert.ok(!err.detail.includes("[object Object]"));
      return true;
    }
  );
});

test("request returns JSON data on 200", async () => {
  const expected = { id: "contrib-1", status: "started" };
  globalThis.fetch = async () => ({
    ok: true,
    status: 200,
    statusText: "OK",
    json: async () => expected
  });

  const data = await request("/api/contribute/start", { method: "POST" });
  assert.deepEqual(data, expected);
});
