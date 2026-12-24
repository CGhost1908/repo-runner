import React, { useState, useEffect, useRef } from "react";
import { useSearchParams, useOutletContext } from "react-router-dom";
import { runHints } from "../api/hints.js";
import { Terminal } from "../components/Terminal.jsx";
import { Preview } from "../components/Preview.jsx";

import { isDesktopFramework, isDesktopRun, isOutOfScopeFramework, syncPortInCommand } from "./runner/shared.js";
import {
  buildEnvVarsPayload,
  buildLogsWsUrl,
  formatRunnerError,
  getRunnerStatusBadgeMeta,
  getRunnerStepNumber,
  normalizeRunStatusState,
  normalizeWsLogEvent,
  selectPreviewPort,
  nextActivePort
} from "./runner/runnerHelpers.js";
import { RunnerStepperBar } from "./runner/RunnerStepperBar.jsx";
import { RunnerBlueprintStep } from "./runner/RunnerBlueprintStep.jsx";
import { RunnerSourceStep } from "./runner/RunnerSourceStep.jsx";
import { RunnerDetectingStep } from "./runner/RunnerDetectingStep.jsx";
import { RunnerRuntimeStep } from "./runner/RunnerRuntimeStep.jsx";
import { assessCommands, commandsOf } from "../api/commands";

export function Runner({ setIsLive }) {
  const [searchParams] = useSearchParams();
  const { toast, onRefreshStats, onRefreshPorts } = useOutletContext();

  // Progressive Flow: "source" (1) -> "detecting" (2a) -> "blueprint" (2b) -> "runtime" (3)
  const [step, setStep] = useState("source");
  const [scanStep, setScanStep] = useState(1);

  // Step 1 State
  const [repoInput, setRepoInput] = useState("");
  const [portInput, setPortInput] = useState(8000);
  const [freeingPortNum, setFreeingPortNum] = useState(null);
  const [recentRepos, setRecentRepos] = useState([]);

  // Step 2 (Stack Detection & Multi-Service Blueprint) State
  const [analyzeError, setAnalyzeError] = useState("");
  const [blueprint, setBlueprint] = useState(null);
  const [services, setServices] = useState([]);
  const [servicePortStatuses, setServicePortStatuses] = useState({});
  const [execEnv, setExecEnv] = useState("venv");
  const [envVars, setEnvVars] = useState([]);
  const [showDefaultEnvVars, setShowDefaultEnvVars] = useState(false);
  const [revealedSecrets, setRevealedSecrets] = useState({});
  const [copiedCmdKey, setCopiedCmdKey] = useState(null);
  const [showOptionalModels, setShowOptionalModels] = useState(false);
  const [recipeApproved, setRecipeApproved] = useState(false);
  const [riskInfo, setRiskInfo] = useState(null);
  const [riskApproved, setRiskApproved] = useState(false);
  // Yeni analiz sonucu yeni tarif demek: onceki onay tasinmaz.
  useEffect(() => setRecipeApproved(false), [blueprint]);

  const handleCopyCommand = (cmd, key) => {
    if (!cmd) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(cmd).catch(() => {});
    }
    setCopiedCmdKey(key);
    if (toast) toast.show(`Copied command: ${cmd}`);
    setTimeout(() => {
      setCopiedCmdKey((prev) => (prev === key ? null : prev));
    }, 2000);
  };

  // Step 3 (Live Runtime) State
  const [currentRunId, setCurrentRunId] = useState(null);
  const [status, setStatus] = useState("ready"); // ready, processing, running, stopped, error
  const [logs, setLogs] = useState([]);
  const [isHealthy, setIsHealthy] = useState(false);
  const [activePort, setActivePort] = useState(null);
  const [runMeta, setRunMeta] = useState(null);
  const [runningServices, setRunningServices] = useState([]);
  const [viewMode, setViewMode] = useState("split"); // split, terminal, preview

  const activeWsRef = useRef(null);
  const pollerRef = useRef(null);
  const adoptedPortRef = useRef(null);

  // Load recent repos for quick selection in Step 1
  useEffect(() => {
    fetch("/api/projects?sort_by=recent")
      .then((res) => (res.ok ? res.json() : []))
      .then((data) => setRecentRepos((data || []).slice(0, 4)))
      .catch(() => {});
  }, []);

  // Handle incoming query params (/runner?path=...&run_id=...&port=...)
  useEffect(() => {
    const pathParam = searchParams.get("path");
    const runIdParam = searchParams.get("run_id");
    const portParam = searchParams.get("port");

    const resolvedPort = portParam ? parseInt(portParam, 10) || 8000 : 8000;
    if (portParam) {
      setPortInput(resolvedPort);
    }
    if (pathParam) {
      setRepoInput(pathParam);
    }
    if (runIdParam) {
      setPortInput(resolvedPort);
      setActivePort(resolvedPort);
      setCurrentRunId(runIdParam);
      setStatus("running");
      setStep("runtime");
      setLogs([`--> Connected to live execution for: ${pathParam || runIdParam}`]);
      connectWs(runIdParam, resolvedPort);
    } else if (pathParam) {
      handleAnalyzeRepo(null, pathParam, resolvedPort);
    }
  }, [searchParams]);

  // Cleanup WebSocket & poller on unmount
  useEffect(() => {
    return () => {
      if (activeWsRef.current) activeWsRef.current.close();
      if (pollerRef.current) clearInterval(pollerRef.current);
    };
  }, []);

  // Check port availability for a specific port number
  const checkSinglePort = async (p) => {
    const portNum = parseInt(p, 10);
    if (!portNum || portNum < 1 || portNum > 65535) return null;
    try {
      const res = await fetch(`/api/ports/check/${portNum}`);
      if (res.ok) {
        const data = await res.json();
        setServicePortStatuses((prev) => ({ ...prev, [portNum]: data }));
        return data;
      }
    } catch (_) {}
    return null;
  };

  // Whenever services change in Step 2, check all enabled service ports
  useEffect(() => {
    if (step !== "blueprint" || isDesktopFramework(blueprint?.framework)) return;
    const t = setTimeout(() => {
      services.forEach((svc) => {
        if (svc.enabled && svc.port) {
          checkSinglePort(svc.port);
        }
      });
    }, 180);
    return () => clearTimeout(t);
  }, [services, step, blueprint]);

  const handleFreePort = async (portNum) => {
    setFreeingPortNum(portNum);
    try {
      const res = await fetch(`/api/ports/free/${portNum}`, { method: "POST" });
      if (res.ok) {
        if (toast) toast.show(`Port ${portNum} released.`);
        await checkSinglePort(portNum);
        if (onRefreshPorts) onRefreshPorts();
      } else {
        const err = await res.json().catch(() => ({}));
        if (toast) toast.show(formatRunnerError("free_port", { status: res.status, statusText: res.statusText, data: err }));
      }
    } catch (err) {
      if (toast) toast.show(formatRunnerError("free_port", err));
    } finally {
      setFreeingPortNum(null);
    }
  };

  // Update a specific service tier field
  const updateService = (svcId, updates) => {
    setServices((prev) =>
      prev.map((svc) => {
        if (svc.id !== svcId) return svc;
        const next = { ...svc, ...updates };
        if (updates.port !== undefined && next.run_command) {
          next.run_command = syncPortInCommand(next.run_command, updates.port);
        }
        return next;
      })
    );
  };

  const handleAddServiceTier = (roleType) => {
    const usedPorts = new Set(services.map((s) => parseInt(s.port, 10)).filter(Boolean));
    let defaultPort = roleType === "frontend" ? 5173 : roleType === "backend" ? 8000 : 8001;
    while (usedPorts.has(defaultPort) || defaultPort === 7000 || defaultPort === 7001) {
      defaultPort += 1;
    }

    const newId = `${roleType}_${Date.now().toString().slice(-4)}`;
    const template =
      roleType === "frontend"
        ? {
            id: newId,
            role: "frontend",
            name: "Frontend Web Client",
            framework: "vite",
            working_dir: "frontend",
            install_command: "npm install",
            run_command: `npm run dev -- --host 0.0.0.0 --port ${defaultPort}`,
            port: defaultPort,
            enabled: true
          }
        : roleType === "backend"
        ? {
            id: newId,
            role: "backend",
            name: "Backend API Service",
            framework: "fastapi",
            working_dir: "backend",
            install_command: "pip install -r requirements.txt",
            run_command: `uvicorn main:app --host 0.0.0.0 --port ${defaultPort}`,
            port: defaultPort,
            enabled: true
          }
        : {
            id: newId,
            role: "worker",
            name: "Auxiliary / Worker Service",
            framework: "custom",
            working_dir: ".",
            install_command: "",
            run_command: `python worker.py --port ${defaultPort}`,
            port: defaultPort,
            enabled: true
          };

    setServices((prev) => [...prev, template]);
    checkSinglePort(defaultPort);
  };

  const handleRemoveServiceTier = (svcId) => {
    if (services.length <= 1) return;
    setServices((prev) => prev.filter((s) => s.id !== svcId));
  };

  // Environment Variable / API Key helpers for Step 2
  const updateEnvVar = (index, field, val) => {
    setEnvVars((prev) =>
      prev.map((item, idx) => (idx === index ? { ...item, [field]: val } : item))
    );
  };

  const handleAddCustomEnvVar = () => {
    setEnvVars((prev) => [
      {
        key: "",
        value: "",
        default_value: "",
        is_secret: true,
        is_empty: true,
        source: "custom",
        is_custom: true
      },
      ...prev
    ]);
  };

  const handleRemoveCustomEnvVar = (index) => {
    setEnvVars((prev) => prev.filter((_, idx) => idx !== index));
  };

  const toggleSecretVisibility = (keyOrIdx) => {
    setRevealedSecrets((prev) => ({ ...prev, [keyOrIdx]: !prev[keyOrIdx] }));
  };

  // Step 1 -> Step 2: Run Visual Stack Detection & Blueprint Analysis
  const handleAnalyzeRepo = async (e, customPath = null, overridePort = null) => {
    if (e) e.preventDefault();
    const value = (customPath !== null ? customPath : repoInput).trim();
    if (!value) {
      if (toast) toast.show("Please enter a GitHub URL or local repository path.");
      return;
    }
    if (customPath !== null) {
      setRepoInput(value);
    }

    const targetPort = overridePort || parseInt(portInput, 10) || 8000;
    const isUrl = value.startsWith("http://") || value.startsWith("https://") || value.endsWith(".git");

    setAnalyzeError("");
    setScanStep(1);
    setStep("detecting");

    const t1 = setTimeout(() => setScanStep(2), 350);
    const t2 = setTimeout(() => setScanStep(3), 700);
    const t3 = setTimeout(() => setScanStep(4), 1050);

    try {
      const [res] = await Promise.all([
        fetch("/api/detect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            repo_url: isUrl ? value : null,
            local_path: !isUrl ? value : null,
            port: targetPort
          })
        }),
        new Promise((resolve) => setTimeout(resolve, 1350))
      ]);

      clearTimeout(t1);
      clearTimeout(t2);
      clearTimeout(t3);

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(formatRunnerError("detect", { status: res.status, statusText: res.statusText, data: errData }));
      }

      const data = await res.json();
      const detectedPort = data.saved_recipe?.port || targetPort;
      const isDesktopDetected = isDesktopFramework(data.framework);
      setPortInput(detectedPort);
      setBlueprint(data);
      setRunMeta(null);

      // Populate multi-tier services list
      let initialServices = data.services && data.services.length > 0 ? data.services : [];
      // Kutuphane/CLI: bos komutlu varsayilan servis uydurma, kullanici isterse kendi katmanini ekler.
      if (initialServices.length === 0 && !isOutOfScopeFramework(data.framework)) {
        const isFe = ["static_html", "vite", "react", "nextjs", "vue", "astro"].includes(data.framework);
        initialServices = [
          {
            id: isDesktopDetected ? "desktop" : isFe ? "frontend" : "backend",
            role: isFe ? "frontend" : "backend",
            name: isDesktopDetected
              ? `Desktop Application (${(data.framework || "desktop").toUpperCase()})`
              : isFe
              ? `Frontend Service (${(data.framework || "web").toUpperCase()})`
              : `Backend Service (${(data.framework || "app").toUpperCase()})`,
            framework: data.framework || "generic",
            working_dir: ".",
            install_command: data.install_command || "",
            run_command: data.run_command || "",
            port: isDesktopDetected ? "" : detectedPort,
            enabled: true
          }
        ];
      }

      setServices(initialServices);
      setEnvVars(data.env_vars || []);
      setShowDefaultEnvVars(false);
      setRevealedSecrets({});
      setStep("blueprint");
      if (!isDesktopDetected) {
        initialServices.forEach((s) => {
          if (s.port) checkSinglePort(s.port);
        });
      }
    } catch (err) {
      clearTimeout(t1);
      clearTimeout(t2);
      clearTimeout(t3);
      setAnalyzeError(formatRunnerError("detect", err));
      setStep("source");
    }
  };

  // Instant 1-Click Launch for previously verified repos (checks port availability first)
  const handleInstantLaunch = async (repoItem) => {
    const savedServices = repoItem.saved_recipe?.services || [];
    const savedPort = repoItem.saved_recipe?.port || parseInt(portInput, 10) || 8000;
    const portsToVerify =
      savedServices.length > 0
        ? savedServices.filter((s) => s.enabled !== false).map((s) => s.port)
        : [savedPort];

    for (const p of portsToVerify) {
      try {
        const checkRes = await fetch(`/api/ports/check/${p}`);
        if (checkRes.ok) {
          const checkData = await checkRes.json();
          if (checkData.in_use) {
            if (toast) {
              toast.show(`Port ${p} is occupied. Redirecting to Blueprint to resolve port conflict.`);
            }
            await handleAnalyzeRepo(null, repoItem.path, savedPort);
            return;
          }
        }
      } catch (_) {}
    }

    setRepoInput(repoItem.path);
    setPortInput(savedPort);
    await startExecution({
      targetValue: repoItem.path,
      targetPort: savedPort,
      overrideEnvVars: repoItem.saved_recipe?.env_vars || null,
      overrideServices:
        savedServices.length > 0
          ? savedServices
          : [
              {
                id: "backend",
                role: "backend",
                name: repoItem.name,
                framework: repoItem.framework || "python",
                working_dir: ".",
                install_command: repoItem.saved_recipe?.install_command || null,
                run_command: repoItem.saved_recipe?.run_command || null,
                port: savedPort,
                enabled: true
              }
            ]
    });
  };

  // Step 2 -> Step 3: Start Execution Pipeline
  const startExecution = async ({
    targetValue = null,
    targetPort = null,
    overrideServices = null,
    overrideEnvVars = null
  } = {}) => {
    const value = (targetValue || repoInput).trim();
    const activeServiceList = (overrideServices || services).filter((s) => s.enabled);

    if (activeServiceList.length === 0) {
      if (toast) toast.show("Please enable at least one service tier to launch.");
      return;
    }

    const isDesktopMode =
      isDesktopFramework(blueprint?.framework) ||
      activeServiceList.some((s) => isDesktopFramework(s.framework));

    if (!isDesktopMode) {
      // Check for duplicate ports across enabled services
      const seenPorts = new Set();
      for (const s of activeServiceList) {
        const pNum = parseInt(s.port, 10);
        if (seenPorts.has(pNum)) {
          if (toast) {
            toast.show(`Port conflict: Multiple services are assigned to port :${pNum}. Assign unique ports.`);
          }
          return;
        }
        seenPorts.add(pNum);
      }

      // Hard gate: verify every enabled service's target port is free before launching
      for (const s of activeServiceList) {
        const pNum = parseInt(s.port, 10) || 8000;
        try {
          const checkRes = await fetch(`/api/ports/check/${pNum}`);
          if (checkRes.ok) {
            const checkData = await checkRes.json();
            setServicePortStatuses((prev) => ({ ...prev, [pNum]: checkData }));
            if (checkData.in_use) {
              if (toast) {
                toast.show(
                  `Cannot launch: ${s.role.toUpperCase()} port :${pNum} is occupied. Free it or switch ports first.`
                );
              }
              return;
            }
          }
        } catch (_) {}
      }
    }

    const isUrl = value.startsWith("http://") || value.startsWith("https://") || value.endsWith(".git");
    // Prefer frontend port for initial live preview if both frontend & backend are launched
    const primarySvc = activeServiceList[0];
    const previewPort = selectPreviewPort(activeServiceList, {
      targetPort,
      isDesktop: isDesktopMode
    });

    // Collect filled-in environment variables / API keys
    const envVarsPayload = buildEnvVarsPayload(overrideEnvVars, envVars);

    const payload = {
      repo_url: isUrl ? value : null,
      local_path: !isUrl ? value : null,
      port: parseInt(primarySvc.port, 10) || 8000,
      mode: "standard",
      preferred_env: execEnv,
      custom_run_command: primarySvc.run_command || null,
      custom_install_command: primarySvc.install_command !== undefined ? primarySvc.install_command : null,
      services: activeServiceList.map((s) => ({
        ...s,
        port: parseInt(s.port, 10) || 8000
      })),
      env_vars: envVarsPayload,
      approved_recipe: recipeApproved ? blueprint?.community_recipe?.fingerprint || null : null,
      community_recipe_id: recipeApproved ? blueprint?.community_recipe?.id || null : null,
      approved_risky: riskApproved ? riskInfo?.fingerprint || null : null
    };

    setStep("runtime");
    setViewMode("split");
    setStatus("processing");
    setIsHealthy(false);
    setActivePort(isDesktopMode ? null : previewPort);
    setRunMeta(isDesktopMode ? { is_desktop: true, framework: blueprint?.framework || "desktop" } : null);
    setRunningServices(activeServiceList);
    setLogs(
      [
        `[System] Launching Repository: ${value}`,
        ...activeServiceList.map(
          (s) =>
            isDesktopMode
              ? `[System] Tier [${s.role.toUpperCase()}] -> DESKTOP | Dir: ${s.working_dir || "."} | Cmd: ${s.run_command}`
              : `[System] Tier [${s.role.toUpperCase()}] -> Port :${s.port} | Dir: ${s.working_dir || "."} | Cmd: ${s.run_command}`
        )
      ].filter(Boolean)
    );

    try {
      const res = await fetch("/api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(formatRunnerError("run", { status: res.status, statusText: res.statusText, data: errData }));
      }
      const data = await res.json();
      setCurrentRunId(data.run_id);
      connectWs(data.run_id, isDesktopMode ? null : previewPort);
    } catch (err) {
      setLogs((prev) => [...prev, `[ERROR] ${formatRunnerError("run", err)}`]);
      setStatus("error");
    }
  };

  const showRunPort = (pollState) => {
    const adopted = adoptedPortRef.current;
    adoptedPortRef.current = pollState.runMeta.open_port || adopted;
    if (pollState.activePort) setActivePort((prev) => nextActivePort(prev, pollState, adopted));
  };

  const connectWs = (runId, port) => {
    adoptedPortRef.current = null;
    if (activeWsRef.current) {
      try { activeWsRef.current.close(); } catch (_) {}
    }
    if (pollerRef.current) {
      clearInterval(pollerRef.current);
    }

    const wsUrl = buildLogsWsUrl(runId);
    if (!wsUrl) return;
    const ws = new WebSocket(wsUrl);
    activeWsRef.current = ws;

    let seenCount = 0;

    ws.onmessage = (event) => {
      const normalized = normalizeWsLogEvent(event.data);
      seenCount += 1;
      setLogs((prev) => [...prev, normalized.message]);

      if (normalized.nextStatus === "running") {
        setStatus("running");
        setIsHealthy(true);
        if (port) setActivePort((prev) => prev || port);
        if (setIsLive) setIsLive(true);
        if (normalized.shouldRefresh) {
          if (onRefreshStats) onRefreshStats();
          if (onRefreshPorts) onRefreshPorts();
        }
      } else if (normalized.nextStatus === "error") {
        setStatus("error");
        if (setIsLive) setIsLive(false);
      }
    };

    pollerRef.current = setInterval(async () => {
      try {
        const res = await fetch(`/api/status/${runId}`);
        if (res.ok) {
          const data = await res.json();
          const pollState = normalizeRunStatusState(data, port);
          setRunMeta(pollState.runMeta);
          const serverLogs = data.logs || [];
          if (serverLogs.length > seenCount) {
            const newLines = serverLogs.slice(seenCount);
            seenCount = serverLogs.length;
            setLogs((prev) => [...prev, ...newLines]);
          }

          if (pollState.uiStatus === "running") {
            setStatus("running");
            setIsHealthy(true);
            showRunPort(pollState);
            if (setIsLive) setIsLive(true);
          } else if (pollState.uiStatus === "error") {
            setStatus("error");
            if (setIsLive) setIsLive(false);
          } else if (pollState.uiStatus === "stopped") {
            setStatus("stopped");
            setIsHealthy(false);
            if (setIsLive) setIsLive(false);
          }
        }
      } catch (_) {}
    }, 1200);
  };

  const handleStop = async () => {
    if (!currentRunId) return;
    if (activeWsRef.current) {
      try { activeWsRef.current.close(); } catch (_) {}
    }
    if (pollerRef.current) {
      clearInterval(pollerRef.current);
    }
    try {
      const res = await fetch(`/api/stop/${currentRunId}`, { method: "POST" });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(formatRunnerError("stop", { status: res.status, statusText: res.statusText, data: errData }));
      }
      setLogs((prev) => [...prev, "[System] Execution stopped by user."]);
      setStatus("stopped");
      setIsHealthy(false);
      if (setIsLive) setIsLive(false);
      if (onRefreshStats) onRefreshStats();
      if (onRefreshPorts) onRefreshPorts();
    } catch (err) {
      const msg = formatRunnerError("stop", err);
      setLogs((prev) => [...prev, `[ERROR] ${msg}`]);
      if (toast) toast.show(msg);
    }
  };

  const handleManualCheck = async () => {
    if (!currentRunId) return;
    try {
      const res = await fetch(`/api/status/${currentRunId}`);
      if (res.ok) {
        const data = await res.json();
        const pollState = normalizeRunStatusState(data);
        setRunMeta(pollState.runMeta);
        if (pollState.uiStatus === "running") {
          setIsHealthy(true);
          setStatus("running");
          showRunPort(pollState);
          if (setIsLive) setIsLive(true);
        } else if (pollState.uiStatus === "error") {
          setStatus("error");
          setIsHealthy(false);
          if (setIsLive) setIsLive(false);
        } else if (pollState.uiStatus === "stopped") {
          setStatus("stopped");
          setIsHealthy(false);
          if (setIsLive) setIsLive(false);
        }
      }
    } catch (_) {}
  };

  const isDesktop = isDesktopRun(blueprint, runMeta);

  const getStatusBadge = () => {
    const badge = getRunnerStatusBadgeMeta(status, { isDesktop, activePort });
    return <span className={badge.className}>{badge.label}</span>;
  };

  const stepNumber = getRunnerStepNumber(step);

  // Compute port conflict state across all enabled services in Step 2
  const enabledServices = services.filter((s) => s.enabled);
  // Riskli komut kapisi: komutlar degistikce backend'e sorulur; komut kumesi degisirse onay sifirlanir.
  const riskKey = JSON.stringify(commandsOf(services));
  useEffect(() => {
    let alive = true;
    setRiskApproved(false);
    const cmds = JSON.parse(riskKey);
    if (cmds.length === 0) {
      setRiskInfo(null);
      return undefined;
    }
    const timer = setTimeout(() => {
      assessCommands(cmds)
        .then((r) => alive && setRiskInfo(r && r.risks && r.risks.length ? r : null))
        .catch(() => alive && setRiskInfo(null));
    }, 400);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [riskKey]);
  const portCounts = {};
  let hasInvalidPorts = false;
  if (!isDesktop) {
    enabledServices.forEach((s) => {
      const p = parseInt(s.port, 10);
      if (!p || p < 1 || p > 65535) {
        hasInvalidPorts = true;
      } else {
        portCounts[p] = (portCounts[p] || 0) + 1;
      }
    });
  }

  const hasDuplicatePorts = !isDesktop && Object.values(portCounts).some((count) => count > 1);
  const occupiedServicePorts = isDesktop
    ? []
    : enabledServices.filter((s) => {
        const p = parseInt(s.port, 10);
        return p && servicePortStatuses[p]?.in_use;
      });
  const isLaunchBlocked =
    enabledServices.length === 0 || hasInvalidPorts || hasDuplicatePorts || occupiedServicePorts.length > 0;
  const hints = runHints(blueprint, { status, logs });
  const HINT_META = {
    env: { className: "hint-env", color: "var(--color-amber)", label: "Ortam" },
    scope: { className: "hint-scope", color: "var(--color-rose)", label: "Kapsam Dışı" },
    usage: { className: "hint-usage", color: "var(--color-cyan)", label: "Kullanım" },
  };

  return (
    <div className="page-view active">
      {/* Progressive Stepper Bar */}
      <RunnerStepperBar {...{ blueprint, currentRunId, getStatusBadge, setStep, status, stepNumber }} />

      {(step === "blueprint" || step === "runtime") && hints.length > 0 && (
        <div
          className="runner-config-card"
          role="status"
          style={{ maxWidth: "940px", margin: "0 auto 16px", padding: "12px 16px", gap: "8px" }}
        >
          <strong style={{ fontSize: "0.85rem", color: "#fff" }}>Uyarılar</strong>
          <ul style={{ margin: 0, paddingLeft: "18px", display: "grid", gap: "4px", fontSize: "0.82rem", color: "var(--text-muted)" }}>
            {hints.map((h, idx) => {
              const meta = HINT_META[h.kind];
              return meta ? (
                <li key={idx} className={meta.className} style={{ color: meta.color }}>
                  <strong>{meta.label}:</strong> {h.text}
                </li>
              ) : (
                <li key={idx}>{h.text}</li>
              );
            })}
          </ul>
        </div>
      )}

      {/* ===================================================================== */}
      {/* STEP 1: SELECT SOURCE                                                 */}
      {/* ===================================================================== */}
      {step === "source" && (
        <RunnerSourceStep {...{ analyzeError, handleAnalyzeRepo, handleInstantLaunch, recentRepos, repoInput, setRepoInput }} />
      )}

      {/* ===================================================================== */}
      {/* STEP 2A: LIVE STACK DETECTION SCANNER                                 */}
      {/* ===================================================================== */}
      {step === "detecting" && (
        <RunnerDetectingStep {...{ repoInput, scanStep }} />
      )}

      {/* ===================================================================== */}
      {/* STEP 2B: DETECTED STACK BLUEPRINT & MULTI-SERVICE CONFIGURATION       */}
      {/* ===================================================================== */}
      {step === "blueprint" && blueprint && (
        <RunnerBlueprintStep {...{ recipeApproved, setRecipeApproved, riskInfo, riskApproved, setRiskApproved, blueprint,copiedCmdKey, enabledServices, envVars, execEnv, freeingPortNum, handleAddCustomEnvVar, handleAddServiceTier, handleCopyCommand, handleFreePort, handleRemoveCustomEnvVar, handleRemoveServiceTier, hasDuplicatePorts, isLaunchBlocked, occupiedServicePorts, portCounts, portInput, revealedSecrets, servicePortStatuses, services, setExecEnv, setShowDefaultEnvVars, setShowOptionalModels, setStep, showDefaultEnvVars, showOptionalModels, startExecution, toggleSecretVisibility, updateEnvVar, updateService }} />
      )}

      {/* ===================================================================== */}
      {/* STEP 3: LIVE EXECUTION WORKSPACE                                      */}
      {/* ===================================================================== */}
      {step === "runtime" && (
        <RunnerRuntimeStep {...{ activePort, blueprint, handleAnalyzeRepo, handleManualCheck, handleStop, isHealthy, logs, portInput, repoInput, runMeta, runningServices, setActivePort, setLogs, setStep, setViewMode, startExecution, status, toast, viewMode }} />
      )}
    </div>
  );
}
