#!/usr/bin/env bash
cd "$(dirname "$0")/.."; mkdir -p .trials
for pid in $(netstat -ano | grep ':7099 .*LISTENING' | awk '{print $5}' | sort -u); do taskkill //F //T //PID $pid >/dev/null 2>&1; done
(uv run python -m uvicorn backend.main:app --port 7099 > .trials/server.log 2>&1 &)
for i in $(seq 40); do curl -s 127.0.0.1:7099/api/health >/dev/null && echo UP && exit 0; sleep 1; done; echo DOWN
