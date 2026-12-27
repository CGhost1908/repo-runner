import React, { useState } from "react";
import { useNavigate } from "react-router-dom";
import { openContributionFolder } from "../api/contribute";
import { contributionStep, formatContributeError, runnerUrlForPath } from "../pages/contributeHelpers";
import { PrConfirmCard } from "./PrConfirmCard";

function Step({ number, title, state, children }) {
  return (
    <li className={`contrib-step contrib-step--${state}`}>
      <span className="contrib-step-num">{state === "done" ? "✓" : number}</span>
      <div className="contrib-step-body">
        <div className="contrib-step-title">{title}</div>
        {children}
      </div>
    </li>
  );
}

// Fork → edit → pull request, shown under the issue the user picked.
export function ContributionPanel({ record, onRecord }) {
  const [reviewing, setReviewing] = useState(false);
  const [notice, setNotice] = useState("");
  const navigate = useNavigate();
  const step = contributionStep(record);
  const runFork = () => navigate(runnerUrlForPath(record.path));

  const openFolder = async () => {
    setNotice("");
    try {
      await openContributionFolder(record.id);
      setNotice("Folder opened in your file manager.");
    } catch (err) {
      setNotice(formatContributeError(err));
    }
  };

  const copyPath = async () => {
    try {
      await navigator.clipboard.writeText(record.path);
      setNotice("Path copied.");
    } catch {
      setNotice("Could not copy; select the path and copy it manually.");
    }
  };

  const reviewState = step === "done" ? "done" : reviewing ? "active" : "todo";

  return (
    <ol className="contrib-panel">
      <Step number={1} title="Fork and branch ready" state="done">
        <div className="contrib-kv">
          <span>Fork</span>
          <a className="contrib-mono" href={`https://github.com/${record.fork_full_name}`}
             target="_blank" rel="noopener noreferrer">{record.fork_full_name}</a>
          <span>Branch</span><span className="contrib-mono">{record.branch}</span>
        </div>
      </Step>

      <Step number={2} title="Make your changes" state={step === "done" || reviewing ? "done" : "active"}>
        <p className="contrib-hint">
          Run the fork first to see the app working. Then edit the code with your own editor and run it again
          to check your change.
        </p>
        <div className="contrib-path">
          <code className="contrib-mono">{record.path}</code>
        </div>
        <div className="contrib-actions">
          <button className="btn btn-primary btn-sm" onClick={runFork}>Run this fork</button>
          <button className="btn-secondary-sm" onClick={openFolder}>Open folder</button>
          <button className="btn-secondary-sm" onClick={copyPath}>Copy path</button>
          {step !== "done" && !reviewing && (
            <button className="btn-secondary-sm" onClick={() => setReviewing(true)}>
              Review changes →
            </button>
          )}
        </div>
        {notice && <p className="contrib-hint">{notice}</p>}
      </Step>

      <Step number={3} title="Review and open the pull request" state={reviewState}>
        {step === "done" && (
          <p className="contrib-hint">
            Pull request opened:{" "}
            <a href={record.pr_url} target="_blank" rel="noopener noreferrer">{record.pr_url}</a>
          </p>
        )}
        {step !== "done" && reviewing && (
          <PrConfirmCard
            contributionId={record.id}
            onOpened={(updated) => { setReviewing(false); onRecord(updated); }}
            onClose={() => setReviewing(false)}
            onRun={runFork}
          />
        )}
      </Step>
    </ol>
  );
}
