#!/usr/bin/env bash
set -euo pipefail

echo "Trying to apply manifest with kubectl..."
if command -v kubectl >/dev/null 2>&1; then
  if kubectl apply -f crashloop.yaml; then
    echo "Applied crashloop.yaml with kubectl"
    exit 0
  else
    echo "kubectl apply failed; falling back to Docker"
  fi
else
  echo "kubectl not found; falling back to Docker"
fi

if command -v docker >/dev/null 2>&1; then
  docker rm -f crashloop >/dev/null 2>&1 || true
  docker run -d --name crashloop busybox sh -c 'echo hello; sleep 3600'
  echo "Started Docker container 'crashloop'."
  echo "To stop: ./scripts/stop_crashloop.sh"
  exit 0
else
  echo "Neither kubectl nor docker is available. Install one to run the pod."
  exit 1
fi
