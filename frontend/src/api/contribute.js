import { errorDetail } from "./errors.js";

export async function request(url, options) {
  const res = await fetch(url, options);
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = errorDetail(data, res.status, res.statusText);
    const err = new Error(detail);
    err.status = res.status;
    err.detail = detail;
    throw err;
  }
  return data;
}

const postJson = (url, body) =>
  request(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const startContribution = ({ owner, repo, issue_number, issue_title }) =>
  postJson("/api/contribute/start", { owner, repo, issue_number, issue_title });

export const getPreview = (id) => request(`/api/contribute/${encodeURIComponent(id)}/preview`);

export const openPullRequest = (id, { title, body, confirmed }) =>
  postJson(`/api/contribute/${encodeURIComponent(id)}/pr`, { title, body, confirmed });

export const listContributions = () => request("/api/contribute");

export const openContributionFolder = (id) =>
  postJson(`/api/contribute/${encodeURIComponent(id)}/open`, {});
