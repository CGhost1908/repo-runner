"""Headless trial harness: detect + run a repo through the Repo Runner API, print verdict and log tail.

Usage: python tools/repo_trial.py <repo_url> [--port 8123] [--api http://127.0.0.1:7099] [--keep]
"""
import argparse
import json
import sys
import time

import httpx

DONE_MARKERS = ("[SUCCESS] Application is live", "[SUCCESS] All ", "[ERROR]", "Awaiting port response")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--port", type=int, default=8123)
    ap.add_argument("--api", default="http://127.0.0.1:7099/api")
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--tail", type=int, default=40)
    ap.add_argument("--keep", action="store_true", help="leave app running")
    a = ap.parse_args()
    c = httpx.Client(base_url=a.api, timeout=600)

    det = c.post("/detect", json={"repo_url": a.repo, "port": a.port})
    if det.status_code != 200:
        print("DETECT_FAIL", det.text[:500])
        return 2
    d = det.json()
    svcs = d.get("services") or []
    print("DETECT", json.dumps({k: d.get(k) for k in ("framework", "is_standard", "install_command", "run_command", "cached")}))
    for s in svcs:
        print("  SVC", s["role"], s["working_dir"], "|", s.get("install_command"), "|", s.get("run_command"), "|", s["port"])

    rid = c.post("/run", json={"repo_url": a.repo, "port": a.port, "services": svcs or None}).json()["run_id"]
    t0 = time.time()
    st = {}
    while time.time() - t0 < a.timeout:
        time.sleep(3)
        try:
            st = c.get(f"/status/{rid}").json()
        except httpx.HTTPError:  # transient socket reset under heavy load: keep polling
            continue
        logs = st.get("logs", [])
        if st.get("is_healthy") or st.get("status") in ("FAILED", "failed") or any(
            m in line for line in logs[-60:] for m in DONE_MARKERS
        ):
            time.sleep(2)
            st = c.get(f"/status/{rid}").json()
            break
    logs = st.get("logs", [])
    print("\n".join(l[:300] for l in logs[-a.tail:]))
    # generic_http = fallback directory listing, not the real app
    ok = bool(st.get("is_healthy")) and st.get("framework") != "generic_http"
    print(f"VERDICT {'SUCCESS' if ok else 'FAIL'} fw={st.get('framework')} status={st.get('status')} secs={int(time.time()-t0)}")
    if not a.keep:
        c.post(f"/stop/{rid}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
