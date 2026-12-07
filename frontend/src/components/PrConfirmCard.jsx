import React, { useEffect, useState } from "react";
import { getPreview, openPullRequest } from "../api/contribute";

export function PrConfirmCard({ contributionId, onClose }) {
  const [preview, setPreview] = useState(null);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [prUrl, setPrUrl] = useState("");

  useEffect(() => {
    let active = true;
    getPreview(contributionId)
      .then((p) => {
        if (!active) return;
        setPreview(p);
        setTitle(p.title || "");
        setBody(p.body || "");
      })
      .catch((err) => active && setError(err.detail || err.message))
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [contributionId]);

  const files = preview ? preview.changed_files || [] : [];
  const canSubmit = confirmed && files.length > 0 && !submitting && !prUrl;

  const submit = async () => {
    setSubmitting(true);
    setError("");
    try {
      const res = await openPullRequest(contributionId, { title, body, confirmed: true });
      setPrUrl(res.pr_url);
    } catch (err) {
      setError(err.detail || err.message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="project-card" style={{ marginTop: "8px", fontSize: "0.82rem" }}>
      {loading && <p>Önizleme yükleniyor…</p>}
      {preview && (
        <div style={{ display: "grid", gap: "8px" }}>
          <div style={{ color: "var(--text-muted)" }}>{preview.base} ← {preview.branch}</div>
          <input type="text" className="repos-search-input" value={title} aria-label="PR başlığı"
                 onChange={(e) => setTitle(e.target.value)} />
          <textarea className="repos-search-input" rows={4} value={body} aria-label="PR açıklaması"
                    onChange={(e) => setBody(e.target.value)} />
          {files.length === 0 ? (
            <p style={{ color: "var(--text-dim)" }}>Henüz değişiklik yok</p>
          ) : (
            <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {files.map((f) => (
                <li key={f.path}><span className="status-tag">{f.status}</span> {f.path}</li>
              ))}
            </ul>
          )}
          <pre style={{ maxHeight: "200px", overflow: "auto", margin: 0 }}>{preview.diff_summary}</pre>
          <label>
            <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />{" "}
            Bu PR'ı kendi hesabımla açmayı onaylıyorum
          </label>
        </div>
      )}
      {error && <p style={{ color: "var(--text-muted)" }}>{error}</p>}
      {prUrl && (
        <p><a href={prUrl} target="_blank" rel="noopener noreferrer">{prUrl}</a></p>
      )}
      <div className="project-card-actions" style={{ marginTop: "8px" }}>
        <button className="btn btn-primary btn-sm" disabled={!canSubmit} onClick={submit}>
          {submitting ? "Açılıyor…" : "PR aç"}
        </button>
        <button className="btn btn-sm" onClick={onClose}>Vazgeç</button>
      </div>
    </div>
  );
}
