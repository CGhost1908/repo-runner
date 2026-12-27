import React, { useState, useEffect } from "react";
import { useOutletContext } from "react-router-dom";
import {
  DEFAULT_SETTINGS,
  formatAltPortsInput,
  formatSettingsError,
  maskApiKey,
  normalizeSettings,
  validateAndBuildSettingsPayload,
} from "./settingsHelpers.js";

export function Settings() {
  const { toast, onRefreshStats } = useOutletContext();
  const [settings, setSettings] = useState(() => normalizeSettings(DEFAULT_SETTINGS));
  const [altPortsInput, setAltPortsInput] = useState(() =>
    formatAltPortsInput(DEFAULT_SETTINGS.alt_ports)
  );
  const [isSaving, setIsSaving] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [saveError, setSaveError] = useState("");

  useEffect(() => {
    const fetchSettings = async () => {
      setLoadError("");
      try {
        const res = await fetch("/api/settings");
        if (res.ok) {
          const data = await res.json();
          const normalized = normalizeSettings(data);
          setSettings(normalized);
          setAltPortsInput(formatAltPortsInput(normalized.alt_ports));
        } else {
          const errData = await res.json().catch(() => ({}));
          const msg = formatSettingsError("fetch", {
            status: res.status,
            statusText: res.statusText,
            data: errData,
          });
          setLoadError(msg);
          toast?.show?.(msg, "error");
        }
      } catch (err) {
        console.error("Fetch settings error:", err);
        const msg = formatSettingsError("fetch", { error: err });
        if (msg) {
          setLoadError(msg);
          toast?.show?.(msg, "error");
        }
      }
    };
    fetchSettings();
  }, []);

  const handleSave = async (e) => {
    e.preventDefault();
    setSaveError("");

    const validation = validateAndBuildSettingsPayload(settings, altPortsInput);
    if (!validation.valid) {
      setSaveError(validation.error);
      toast?.show?.(validation.error, "error");
      return;
    }

    setIsSaving(true);
    try {
      const res = await fetch("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(validation.payload),
      });
      if (res.ok) {
        setSettings(validation.payload);
        setAltPortsInput(formatAltPortsInput(validation.payload.alt_ports));
        toast?.show?.("Settings saved successfully.");
        if (onRefreshStats) onRefreshStats();
      } else {
        const errData = await res.json().catch(() => ({}));
        const msg = formatSettingsError("save", {
          status: res.status,
          statusText: res.statusText,
          data: errData,
        });
        setSaveError(msg);
        toast?.show?.(msg, "error");
      }
    } catch (err) {
      const msg = formatSettingsError("save", { error: err });
      if (msg) {
        setSaveError(msg);
        toast?.show?.(msg, "error");
      }
    } finally {
      setIsSaving(false);
    }
  };

  const activeError = saveError || loadError;
  const maskedOpenAiKey = maskApiKey(settings.openai_key);
  const maskedGeminiKey = maskApiKey(settings.gemini_key);

  return (
    <div className="page-view active">
      <div className="section-topbar">
        <div>
          <h2 className="section-title">Application & AI Settings</h2>
          <p className="section-subtitle">Manage model keys, port pools, and isolation preferences</p>
        </div>
        <button className="btn btn-primary" onClick={handleSave} disabled={isSaving}>
          {isSaving ? "Saving..." : "Save Changes"}
        </button>
      </div>

      {activeError && (
        <div
          role="alert"
          className="empty-state"
          style={{ padding: "14px 18px", marginBottom: "16px", borderColor: "var(--error-color, #f43f5e)" }}
        >
          <p className="empty-text" style={{ color: "var(--error-color, #f43f5e)", margin: 0 }}>
            {activeError}
          </p>
        </div>
      )}

      <form onSubmit={handleSave}>
        <div className="settings-form-grid">
          {/* AI & LLM Settings Card */}
          <div className="settings-group-card">
            <h3 className="settings-group-title">
              AI & LLM Model
            </h3>
            <p className="settings-group-desc">LLM engine used for deep mode analysis and runtime troubleshooting</p>

            <div className="form-row">
              <label className="form-label" htmlFor="settingAiEngine">Default AI Engine</label>
              <select
                id="settingAiEngine"
                className="form-select"
                value={settings.default_ai_engine}
                onChange={(e) => setSettings({ ...settings, default_ai_engine: e.target.value })}
              >
                <option value="ollama">Ollama (Local & Offline - Recommended)</option>
                <option value="openai">OpenAI (GPT-4o / GPT-4o-mini)</option>
                <option value="gemini">Google Gemini (Gemini 2.5 Pro / Flash)</option>
              </select>
            </div>

            <div className="form-row">
              <label className="form-label" htmlFor="settingOllamaUrl">Ollama Server URL</label>
              <input
                id="settingOllamaUrl"
                type="text"
                className="text-input"
                value={settings.ollama_url}
                onChange={(e) => setSettings({ ...settings, ollama_url: e.target.value })}
              />
            </div>

            <div className="form-row">
              <label className="form-label" htmlFor="settingOpenAiKey">OpenAI API Key (Optional)</label>
              <input
                id="settingOpenAiKey"
                type="password"
                className="text-input"
                placeholder="sk-..."
                value={settings.openai_key}
                onChange={(e) => setSettings({ ...settings, openai_key: e.target.value })}
              />
              {maskedOpenAiKey && (
                <span className="field-hint">Configured key: {maskedOpenAiKey}</span>
              )}
            </div>

            <div className="form-row">
              <label className="form-label" htmlFor="settingGeminiKey">Google Gemini API Key (Optional)</label>
              <input
                id="settingGeminiKey"
                type="password"
                className="text-input"
                placeholder="AIza..."
                value={settings.gemini_key}
                onChange={(e) => setSettings({ ...settings, gemini_key: e.target.value })}
              />
              {maskedGeminiKey && (
                <span className="field-hint">Configured key: {maskedGeminiKey}</span>
              )}
            </div>
          </div>

          {/* Networking & Port Settings Card */}
          <div className="settings-group-card">
            <h3 className="settings-group-title">
              Port & Network Configuration
            </h3>
            <p className="settings-group-desc">Ports injected and monitored during application execution</p>

            <div className="form-row">
              <label className="form-label" htmlFor="settingDefaultPort">Default Primary Port</label>
              <input
                id="settingDefaultPort"
                type="number"
                className="text-input"
                value={settings.default_port}
                onChange={(e) => setSettings({ ...settings, default_port: e.target.value })}
              />
            </div>

            <div className="form-row">
              <label className="form-label" htmlFor="settingAltPorts">Alternative Port Pool (Comma-separated)</label>
              <input
                id="settingAltPorts"
                type="text"
                className="text-input"
                value={altPortsInput}
                onChange={(e) => setAltPortsInput(e.target.value)}
              />
              <span className="field-hint">If primary port is occupied, system sequentially tries these ports.</span>
            </div>

            <div className="form-row">
              <label className="form-label" htmlFor="settingPreferredEnv">Preferred Isolation</label>
              <select
                id="settingPreferredEnv"
                className="form-select"
                value={settings.preferred_env}
                onChange={(e) => setSettings({ ...settings, preferred_env: e.target.value })}
              >
                <option value="venv">Virtualenv (.venv) - Fast & Native</option>
                <option value="docker">Docker Container - Full Isolation</option>
              </select>
            </div>

            <div className="form-row">
              <label className="form-label">Workspace Directory</label>
              <input
                type="text"
                className="text-input"
                value={settings.workspace_dir}
                readOnly
              />
            </div>
          </div>
        </div>
      </form>
    </div>
  );
}
