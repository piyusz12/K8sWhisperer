# K8sWhisperer — Autonomous Kubernetes Incident Response Agent

> "When production breaks at 3am, engineers spend 40 minutes grepping logs. K8sWhisperer does it in 90 seconds — autonomously."

K8sWhisperer is a fully autonomous Kubernetes incident response agent. It continuously monitors your cluster, detects anomalies, diagnoses root causes, plans remediation actions, and executes fixes — routing risky operations through a human-in-the-loop Slack approval flow. Every decision is logged in plain English.

---

## Table of Contents

1. [Architecture](#architecture)
2. [Tech Stack](#tech-stack)
3. [Prerequisites](#prerequisites)
4. [Installation](#installation)
5. [Configuration](#configuration)
6. [Slack Bot Setup](#slack-bot-setup)
7. [Kubernetes RBAC Setup](#kubernetes-rbac-setup)
8. [Running the Agent](#running-the-agent)
9. [Testing the Three Demo Scenarios](#testing-the-three-demo-scenarios)
10. [LLM Providers](#llm-providers)
11. [API Reference](#api-reference)
12. [Audit Log](#audit-log)
13. [Project Structure](#project-structure)
14. [Scoring Rubric Mapping](#scoring-rubric-mapping)
15. [Troubleshooting](#troubleshooting)

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                     K8sWhisperer Pipeline                       │
│                                                                 │
│  ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌───────────┐   │
│  │ OBSERVE  │──▶│  DETECT  │──▶│ DIAGNOSE │──▶│   PLAN    │   │
│  │ (30s poll│   │ (anomaly │   │ (logs +  │   │(remediat- │   │
│  │  all ns) │   │  class.) │   │ describe)│   │ ion plan) │   │
│  └──────────┘   └──────────┘   └──────────┘   └─────┬─────┘   │
│                                                      │         │
│                                              ┌───────▼───────┐ │
│                                              │ SAFETY GATE   │ │
│                                              │confidence>0.8 │ │
│                                              │blast_radius=lo│ │
│                                              └──┬────────┬───┘ │
│                                          auto   │        │HITL │
│                                           ┌─────▼┐    ┌──▼───┐│
│                                           │EXECUT│    │SLACK ││
│                                           │  E   │    │APPROV││
│                                           └──┬───┘    └──┬───┘│
│                                              │           │    │
│                                           ┌──▼───────────▼──┐ │
│                                           │    VERIFY       │ │
│                                           │  (backoff poll) │ │
│                                           └────────┬────────┘ │
│                                                    │          │
│                                           ┌────────▼────────┐ │
│                                           │    EXPLAIN      │ │
│                                           │ Slack + audit   │ │
│                                           │    log JSON     │ │
│                                           └─────────────────┘ │
└─────────────────────────────────────────────────────────────────┘
         │                                           │
    Alertmanager                                   Slack
    (webhook)                                  (HITL + report)
```

### LangGraph Node Flow

```
START
  │
  ▼
classifier ──(error)──────────────────────────────────────▶ explainer
  │
  ▼
diagnose
  │
  ▼
planner ──(error)─────────────────────────────────────────▶ explainer
  │
  ├──(auto: confidence>0.8 & blast_radius=low)──▶ executor ──┐
  │                                                           │
  └──(HITL needed)──▶ await_approval ──(approved)──▶ executor│
                              │                               │
                              └──(rejected)──▶ explainer      │
                                                              │
                                               ┌─────◀────────┘
                                               ▼  (loop per step)
                                            verifier
                                               │
                                    ┌──(resolved)──▶ explainer ──▶ END
                                    │
                                    └──(not resolved, iter < 3)──▶ planner
                                    │
                                    └──(max iterations)──▶ explainer ──▶ END
```

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Orchestration | LangGraph `StateGraph` with `MemorySaver` checkpointer |
| LLM (primary) | Google Gemini 2.0 Flash |
| Kubernetes tools | MCP (Model Context Protocol) stdio server wrapping `kubectl` |
| Notifications | Slack SDK — Block Kit messages with interactive buttons |
| Webhook server | FastAPI + uvicorn |
| Alerting input | Prometheus Alertmanager webhooks |
| Config | Pydantic Settings (`.env` file) |
| Logging | `structlog` (structured JSON/console) |
| Audit trail | Persistent `audit_log.json` (one entry per incident) |

---

## Prerequisites

Install the following tools before starting:

### 1. Python 3.11+
Download from [python.org](https://www.python.org/downloads/).

Verify:
```bash
python --version   # should print 3.11.x or higher
```

### 2. Docker Desktop
Download from [docker.com](https://www.docker.com/products/docker-desktop/).
Required by minikube. Must be running before `minikube start`.

### 3. minikube
```bash
# Windows (winget)
winget install minikube

# macOS
brew install minikube

# Linux
curl -LO https://storage.googleapis.com/minikube/releases/latest/minikube-linux-amd64
sudo install minikube-linux-amd64 /usr/local/bin/minikube
```

### 4. kubectl
```bash
# Windows
winget install Kubernetes.kubectl

# macOS
brew install kubectl

# Linux
sudo apt-get install -y kubectl
```

Verify:
```bash
kubectl version --client
```

### 5. ngrok (for Slack interactive buttons)
Download from [ngrok.com](https://ngrok.com/download) and authenticate:
```bash
ngrok config add-authtoken <your-token>
```

---

## Installation

```bash
# 1. Clone / navigate to the project
cd D:\code\K8sWhisperer-main

# 2. (Recommended) Create a virtual environment
python -m venv venv

# Windows
venv\Scripts\activate

# macOS / Linux
source venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt
```

---

## Configuration

Create a `.env` file in the project root:

```bash
# Windows
copy .env.example .env

# macOS / Linux
cp .env.example .env
```

Then fill in the values:

```env
# ── LLM Provider ──────────────────────────────────────────────────────────
GOOGLE_API_KEY=AIzaSy...
GEMINI_MODEL=gemini-2.0-flash

# ── Slack ─────────────────────────────────────────────────────────────
SLACK_BOT_TOKEN=xoxb-...
SLACK_CHANNEL_ID=C0XXXXXXXXX   # right-click channel → View details → bottom

# ── Kubernetes ────────────────────────────────────────────────────────
KUBECONFIG_PATH=~/.kube/config
KUBECTL_TIMEOUT=30

# ── Agent Behaviour ───────────────────────────────────────────────────
DRY_RUN=false                          # true = plan only, never execute kubectl
AUTO_APPROVE_SEVERITY=["low","medium"] # these bypass Slack approval
REQUIRE_HUMAN_APPROVAL_FOR=["high","critical"]

# ── Server ────────────────────────────────────────────────────────────
HOST=0.0.0.0
PORT=8080
WEBHOOK_SECRET=changeme

# ── Audit Log ─────────────────────────────────────────────────────────
AUDIT_LOG_PATH=audit_log.json
```

### Getting a Free Gemini API Key
1. Go to [aistudio.google.com/apikey](https://aistudio.google.com/apikey)
2. Click **Create API key**
3. Copy it into `GOOGLE_API_KEY` in `.env`

**Getting a free Gemini API key:**
1. Go to [aistudio.google.com/apikey](https://aistudio.google.com/apikey)
2. Click **Create API key**
3. Copy it into `GOOGLE_API_KEY` in `.env`

---

## Slack Bot Setup

### Step 1 — Create the app

1. Go to [api.slack.com/apps](https://api.slack.com/apps)
2. Click **Create New App** → **From scratch**
3. Name it `K8sWhisperer`, select your workspace

### Step 2 — Add permissions

Navigate to **OAuth & Permissions** → **Bot Token Scopes** → Add:

| Scope | Purpose |
|-------|---------|
| `chat:write` | Post messages |
| `chat:write.public` | Post to public channels |
| `channels:read` | Read channel info |
| `incoming-webhook` | Webhook support |

### Step 3 — Install the app

Click **Install to Workspace** → Authorize.

Copy the **Bot User OAuth Token** (starts with `xoxb-`) → paste into `SLACK_BOT_TOKEN` in `.env`.

### Step 4 — Enable Interactive Components

Navigate to **Interactivity & Shortcuts**:
1. Toggle **Interactivity** to ON
2. Set **Request URL** to: `https://<your-ngrok-url>/webhook/slack/actions`

> You will fill in the ngrok URL after starting the server (Step 2 of Running).

### Step 5 — Invite bot to channel

In Slack, open your target channel and run:
```
/invite @K8sWhisperer
```

Get the channel ID: right-click the channel → **View channel details** → copy the ID at the bottom (format: `C0XXXXXXXXX`) → paste into `SLACK_CHANNEL_ID` in `.env`.

---

## Kubernetes RBAC Setup

K8sWhisperer uses a least-privilege `ServiceAccount` scoped to pod-level operations only. **No `cluster-admin`.**

```bash
# Start minikube first
minikube start --driver=docker --memory=4096 --cpus=2

# Apply RBAC
kubectl apply -f rbac.yaml

# Verify
kubectl get serviceaccount k8swhisperer -n default
kubectl get clusterrolebinding k8swhisperer-binding
```

What the `rbac.yaml` grants:

| Resource | Verbs | Purpose |
|----------|-------|---------|
| pods, pods/log, events, nodes, namespaces, pvcs | get, list, watch | Read-only diagnostics |
| deployments, replicasets, statefulsets | get, list, watch | Read rollout state |
| pods | delete | Reschedule crashing/evicted pods |
| deployments | patch, update | Patch resource limits, rolling restart |
| horizontalpodautoscalers | get, list, watch | Read HPA state |
| metrics.k8s.io/pods, /nodes | get, list | `kubectl top` |
| nodes | patch | `kubectl cordon` |
| pods/eviction | create | `kubectl drain` |

---

## Running the Agent

### Step 1 — Start minikube

```bash
minikube start --driver=docker --memory=4096 --cpus=2
kubectl get nodes   # minikube   Ready
```

### Step 2 — Start the agent

```bash
cd D:\code\K8sWhisperer-main
python main.py
```

Expected output:
```
observe_loop_launched   interval_seconds=30
INFO:     Uvicorn running on http://0.0.0.0:8080
```

### Step 3 — Expose to Slack via ngrok

In a **new terminal**:
```bash
ngrok http 8080
```

Copy the `https://xxxx.ngrok-free.app` URL.

Go to your Slack app → **Interactivity & Shortcuts** → update Request URL → **Save Changes**.

### Step 4 — Verify health

```bash
curl http://localhost:8080/health
# {"status":"ok","agent":"K8sWhisperer"}
```

---

## Testing the Three Demo Scenarios

### Scenario 1 — CrashLoopBackOff (auto-fix, no approval)

**What it tests:** Autonomous remediation without human approval.

**Create the crashing pod:**
```bash
kubectl apply -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: crashloop-demo
  namespace: default
spec:
  containers:
  - name: crasher
    image: busybox
    command: ["sh", "-c", "exit 1"]
EOF
```

Wait ~2 minutes for the pod to reach `CrashLoopBackOff` (the observe loop detects it automatically), **or** fire it instantly:

```bash
curl -X POST http://localhost:8080/dev/test-alert
```

**Expected flow:**
1. Observe loop detects `restartCount > 3`
2. Classifier → `crash_loop` / `high` / `confidence: 0.95`
3. Diagnose → fetches logs + describe, synthesises root cause
4. Planner → creates plan: `delete_pod` (blast_radius: medium) → approval required
5. Slack: approval message sent
6. After approval → executor deletes pod → pod rescheduled
7. Verifier polls with backoff (up to 60s)
8. Explainer → Slack resolution report + `audit_log.json` updated

**Cleanup:**
```bash
kubectl delete pod crashloop-demo --ignore-not-found
```

---

### Scenario 2 — OOMKilled (HITL approval — judge clicks Approve)

**What it tests:** Human-in-the-loop approval flow end-to-end.

**Create the OOM pod:**
```bash
kubectl apply -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: oom-demo
  namespace: default
spec:
  containers:
  - name: memory-hog
    image: python:3.11-slim
    command: ["python", "-c", "x = bytearray(500 * 1024 * 1024)"]
    resources:
      limits:
        memory: "50Mi"
EOF
```

Or fire via webhook:
```bash
curl -X POST http://localhost:8080/webhook/alertmanager \
  -H "Content-Type: application/json" \
  -d '{
    "version": "4",
    "status": "firing",
    "alerts": [{
      "status": "firing",
      "labels": {
        "alertname": "KubePodOOMKilled",
        "namespace": "default",
        "pod": "oom-demo",
        "severity": "high"
      },
      "annotations": {
        "summary": "Pod oom-demo was OOMKilled",
        "description": "Container exceeded memory limit and was killed"
      }
    }]
  }'
```

**Expected flow:**
1. Classifier → `oom_killed` / `high`
2. Diagnose → fetches previous container logs (shows OOM evidence)
3. Planner → `patch_resource_limits` (+50% memory) + `delete_pod` → HITL required
4. **Slack: Approve / Reject buttons appear**
5. Judge clicks **✅ Approve**
6. Executor patches limits, deletes pod
7. Verifier confirms pod Running
8. Explainer posts resolution

**Cleanup:**
```bash
kubectl delete pod oom-demo --ignore-not-found
```

---

### Scenario 3 — Pending Pod (explain only)

**What it tests:** Diagnosis quality — explain root cause without destructive action.

**Create the unschedulable pod:**
```bash
kubectl apply -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: pending-demo
  namespace: default
spec:
  containers:
  - name: app
    image: nginx
    resources:
      requests:
        memory: "100Gi"
EOF
```

Or fire via webhook:
```bash
curl -X POST http://localhost:8080/webhook/alertmanager \
  -H "Content-Type: application/json" \
  -d '{
    "version": "4",
    "status": "firing",
    "alerts": [{
      "status": "firing",
      "labels": {
        "alertname": "KubePodPending",
        "namespace": "default",
        "pod": "pending-demo",
        "severity": "medium"
      },
      "annotations": {
        "summary": "Pod pending-demo stuck in Pending",
        "description": "Pod has been Pending for more than 5 minutes"
      }
    }]
  }'
```

**Expected flow:**
1. Classifier → `pod_pending` / `medium`
2. Diagnose → describes pod, finds `Insufficient memory` event
3. Planner → diagnostic-only plan (no destructive action available)
4. Executor runs `describe_pod` + `get_events`
5. Verifier → still Pending → escalate after max iterations
6. Explainer → posts root cause explanation to Slack

**Cleanup:**
```bash
kubectl delete pod pending-demo --ignore-not-found
```

---

## API Reference

### `GET /health`
Liveness probe.
```json
{"status": "ok", "agent": "K8sWhisperer"}
```

---

### `POST /webhook/alertmanager`
Receives Prometheus Alertmanager webhook payloads. Launches agent for each firing alert.

**Request body** (Alertmanager v2 format):
```json
{
  "version": "4",
  "status": "firing",
  "alerts": [
    {
      "status": "firing",
      "labels": {
        "alertname": "KubePodCrashLooping",
        "namespace": "default",
        "pod": "my-pod-abc123",
        "severity": "high"
      },
      "annotations": {
        "summary": "Pod is crash looping",
        "description": "Pod has restarted 10 times"
      }
    }
  ]
}
```

**Response:**
```json
{
  "status": "accepted",
  "processed": 1,
  "thread_ids": ["incident-KubePodCrashLooping-a1b2c3d4"]
}
```

---

### `POST /webhook/slack/actions`
Receives Slack button click callbacks (Approve / Reject).
Automatically called by Slack when a user clicks a button — no manual use needed.

---

### `GET /incidents/{thread_id}`
Query the persisted state of any incident.

```bash
curl http://localhost:8080/incidents/incident-KubePodCrashLooping-a1b2c3d4
```

**Response:**
```json
{
  "thread_id": "incident-KubePodCrashLooping-a1b2c3d4",
  "values": {
    "incident_kind": "crash_loop",
    "severity": "high",
    "affected_resource": "my-pod-abc123",
    "diagnosis": "Pod is crashing due to...",
    "incident_resolved": true,
    "final_report": "..."
  },
  "next": []
}
```

---

### `POST /dev/test-alert`
Fires a synthetic `KubePodCrashLooping` alert for local testing. Does not require a real pod.

```bash
curl -X POST http://localhost:8080/dev/test-alert
```

---

## Audit Log

Every incident that completes through the agent pipeline appends one entry to `audit_log.json`.

**Location:** configured via `AUDIT_LOG_PATH` env var (default: `audit_log.json` in project root).

**Example entry:**
```json
{
  "timestamp": "2026-03-30T10:42:01.123456+00:00",
  "incident_kind": "crash_loop",
  "severity": "high",
  "affected_resource": "nginx-deployment-abc123",
  "affected_namespace": "default",
  "confidence": 0.95,
  "diagnosis": "Pod is crash looping due to a misconfigured entrypoint command 'exit 1'. Evidence: Events show BackOff restart, previous container logs show exit code 1 immediately on start.",
  "plan_summary": "Delete the crashing pod to trigger rescheduling by the ReplicaSet",
  "actions_taken": [
    {
      "tool": "describe_pod",
      "success": true,
      "output": "Name: nginx-deployment-abc123..."
    },
    {
      "tool": "delete_pod",
      "success": true,
      "output": "pod 'nginx-deployment-abc123' deleted"
    }
  ],
  "resolved": true,
  "verification_notes": "Pod rescheduled and now Running with 0 restarts",
  "final_report": "🚨 What happened: Pod nginx-deployment-abc123 entered CrashLoopBackOff..."
}
```

**View the log:**
```bash
# Pretty print
python -c "import json; print(json.dumps(json.load(open('audit_log.json')), indent=2))"

# Count entries
python -c "import json; print(len(json.load(open('audit_log.json'))), 'incidents')"
```

---

## Project Structure

```
K8sWhisperer-main/
│
├── main.py                  # FastAPI entry point + observe loop startup
├── config.py                # All settings (reads from .env)
├── state.py                 # LangGraph TypedDict state schema
├── graph.py                 # LangGraph StateGraph — node topology
├── edges.py                 # Conditional routing / safety gate logic
│
├── observe.py               # Stage 01 — 30s cluster polling loop
├── classifier.py            # Stage 02 — LLM anomaly classifier
├── diagnose.py              # Stage 03 — Root cause analysis (logs+describe+events)
├── planner.py               # Stage 04 — Remediation plan generator
├── executor.py              # Stage 06 — kubectl action executor (via MCP)
├── verifier.py              # Stage 06 — Post-action verification (backoff polling)
├── explainer.py             # Stage 07 — Slack narrative + audit log writer
├── await_approval.py        # Stage 05 — HITL Slack approval gate
│
├── mcp_client.py            # Async MCP client wrapper
├── kubectl_mcp_server.py    # MCP stdio server — 17 kubectl tools
│
├── slack.py                 # Slack Block Kit notifier (3 message templates)
├── alertmanager.py          # Alertmanager webhook payload parser
├── llm_factory.py           # LLM provider selector
│
├── rbac.yaml                # Kubernetes RBAC — ServiceAccount + Role + Binding
├── requirements.txt         # Python dependencies
├── .env                     # Your local config (not committed)
└── audit_log.json           # Persistent incident audit trail (auto-created)
```

---

## Scoring Rubric Mapping

| Criterion | Marks | Implemented By |
|-----------|-------|---------------|
| **Autonomous Remediation** — auto-fixes CrashLoop, OOM, Evicted | 30 | `observe.py` + `executor.py` + `verifier.py` (backoff polling) |
| **Safety Gate & HITL** — blast_radius routing, Slack approval, RBAC | 25 | `edges.py` (confidence+blast_radius gate) + `await_approval.py` + `rbac.yaml` |
| **Diagnosis Quality** — root cause with kubectl evidence | 20 | `diagnose.py` (dedicated node: logs + describe + events → LLM synthesis) |
| **LangGraph Architecture** — clean nodes, edges, checkpointer, TypedDict | 15 | `graph.py` + `state.py` + `edges.py` |
| **MCP Integration** — typed tools, RBAC scoped ServiceAccount | 10 | `kubectl_mcp_server.py` (17 tools) + `rbac.yaml` |
| **Total** | **100** | |

**Bonus opportunities (5 marks each):**
- Prometheus MCP for CPU throttling detection
- Multi-namespace support ✅ (observe loop scans all namespaces)
- Auto-generated GitHub PR for permanent config fixes

---

## Troubleshooting

| Problem | Cause | Fix |
|---------|-------|-----|
| `RuntimeError: No LLM provider configured` | API key is not set | Add `GOOGLE_API_KEY` to `.env` |
| `kubectl: command not found` | kubectl not in PATH | Install kubectl and run `minikube start` first |
| `MCP session failed to start` | Wrong working directory | Always run `python main.py` from `D:\code\K8sWhisperer-main` |
| Slack buttons not responding | ngrok URL not set in Slack app | Update Interactivity Request URL with current ngrok URL |
| Observe loop fires no incidents | Cluster is healthy | Use `POST /dev/test-alert` or deploy a crashing pod manually |
| `audit_log.json` not created | No incident has completed yet | Fire a test alert and wait for the full pipeline to finish |
| `HITL approval timed out` | 5 minutes passed without clicking | Re-trigger the alert and click Approve within 5 minutes |
| Verifier always returns `not resolved` | Pod takes >60s to restart | Normal — verifier polls 3× with 20s backoff (up to 60s wait) |
| `pydantic_settings` validation error | `.env` value has quotes | Remove quotes: `SLACK_BOT_TOKEN=xoxb-...` not `"xoxb-..."` |

---

## Environment Variables Reference

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GOOGLE_API_KEY` | Yes | — | Google Gemini API key |
| `GEMINI_MODEL` | No | `gemini-2.0-flash` | Gemini model ID |
| `SLACK_BOT_TOKEN` | Yes | — | `xoxb-...` bot token |
| `SLACK_CHANNEL_ID` | Yes | — | Target channel ID |
| `KUBECONFIG_PATH` | No | `~/.kube/config` | Path to kubeconfig |
| `KUBECTL_TIMEOUT` | No | `30` | kubectl command timeout (seconds) |
| `DRY_RUN` | No | `false` | Plan only, never execute kubectl |
| `AUTO_APPROVE_SEVERITY` | No | `["low","medium"]` | Skip HITL for these severities |
| `REQUIRE_HUMAN_APPROVAL_FOR` | No | `["high","critical"]` | Always HITL for these |
| `HOST` | No | `0.0.0.0` | FastAPI bind host |
| `PORT` | No | `8080` | FastAPI bind port |
| `WEBHOOK_SECRET` | No | `changeme` | HMAC secret for webhook auth |
| `AUDIT_LOG_PATH` | No | `audit_log.json` | Path to audit log file |
