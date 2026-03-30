#!/usr/bin/env bash
set -euo pipefail

if command -v kubectl >/dev/null 2>&1; then
  kubectl delete -f crashloop.yaml --ignore-not-found || true
fi

if command -v docker >/dev/null 2>&1; then
  docker rm -f crashloop >/dev/null 2>&1 || true
fi

echo "Stopped/removed crashloop resources (kubectl/docker)."
