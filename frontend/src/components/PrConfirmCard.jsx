import React, { useEffect, useState } from "react";
import { getPreview, openPullRequest } from "../api/contribute";
import { formatContributeError, verificationNotice } from "../pages/contributeHelpers";

// Step 3 of the contribution flow: review the local changes and open the pull request.
export function PrConfirmCard({ contributionId, onOpened, onClose, onRun }) {
  const [preview, setPreview] = useState(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [acceptUnverified, setAcceptUnverified] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const load = () => {
    let active = true;
    setLoading(true);
    setError("");
    getPreview(contributionId)
      .then((p) => {
        if (!active) return;
        setPreview(p);
        setTitle((t) => t || p.title || "");
        setBody((b) => b || p.body || "");
      })
      .catch((err) => active && setError(formatContributeError(err)))
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  };

  useEffect(load, [contributionId]);

  const files = preview ? preview.changed_files || [] : [];
  const notice = verificationNotice(preview?.verification);
  const canSubmit = confirmed && (notice.ok || acceptUnverified) && files.length > 0 && title.trim() && !submitting;

  const submit = async () => {
    setSubmitting(true);
    setError("");
    try {
      const record = await openPullRequest(contributionId, {
        title, body, confirmed: true, confirmed_unverified: !notice.ok && acceptUnverified,
      });
      onOpened?.(record);
    } catch (err) {
      setError(formatContributeError(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="contrib-review">
      {loading && <p className="contrib-hint">Reading your changes…</p>}
      {preview && (
        <>
          <div className="contrib-branch-line">
            <span className="contrib-mono">{preview.base}</span>
            <span className="contrib-arrow">←</span>
            <span className="contrib-mono">{preview.branch}</span>
          </div>

          {files.length === 0 ? (
            <div className="contrib-empty">
              No changes yet. Edit the files in the folder above, save them, then refresh.
              <button className="btn-secondary-sm" onClick={load}>Refresh</button>
            </div>
          ) : (
            <>
              <ul className="contrib-files">
                {files.map((f) => (
                  <li key={f.path}><span className="contrib-file-status">{f.status}</span>{f.path}</li>
                ))}
              </ul>
              {preview.diff_summary && <pre className="contrib-diff">{preview.diff_summary}</pre>}
            </>
          )}

          {files.length > 0 && (
            <div className={`contrib-verify ${notice.ok ? "is-ok" : "is-warn"}`}>
              <span>{notice.ok ? "✓ " : "! "}{notice.text}</span>
              {!notice.ok && (
                <div className="contrib-actions">
                  <button className="btn-secondary-sm" onClick={onRun}>Run this fork</button>
                  <button className="btn-secondary-sm" onClick={load}>Check again</button>
                </div>
              )}
            </div>
          )}

          <label className="contrib-field">
            <span>Pull request title</span>
            <input type="text" className="repos-search-input" value={title}
                   onChange={(e) => setTitle(e.target.value)} />
          </label>
          <label className="contrib-field">
            <span>Description</span>
            <textarea className="repos-search-input" rows={4} value={body}
                      onChange={(e) => setBody(e.target.value)} />
          </label>
          <label className="contrib-confirm">
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
            I want to open this pull request from my GitHub account
          </label>
          {files.length > 0 && !notice.ok && (
            <label className="contrib-confirm">
              <input type="checkbox" checked={acceptUnverified}
                     onChange={(e) => setAcceptUnverified(e.target.checked)} />
              Send it without a successful run
            </label>
          )}
        </>
      )}
      {error && <p className="contrib-error">{error}</p>}
      <div className="contrib-actions">
        <button className="btn btn-primary btn-sm" disabled={!canSubmit} onClick={submit}>
          {submitting ? "Opening…" : "Open pull request"}
        </button>
        <button className="btn-secondary-sm" onClick={onClose}>Back</button>
      </div>
    </div>
  );
}
