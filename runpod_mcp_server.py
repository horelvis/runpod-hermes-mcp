#!/usr/bin/env python3
"""RunPod MCP connector — zero-dependency Model Context Protocol server.

Exposes RunPod's REST v2 control plane as MCP tools over stdio:
pods (list/get/create/update/action/delete/logs), serverless endpoints,
GPU catalog, network volumes and account balance.

Authentication: RUNPOD_API_KEY environment variable, falling back to the
key saved by `runpodctl` in ~/.runpod/config.toml.

API contract: https://api.runpod.io/v2/openapi.json
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

BASE_URL = os.environ.get("RUNPOD_API_URL", "https://api.runpod.io").rstrip("/")
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "runpod-hermes-mcp", "version": "1.0.0"}

MAX_LOG_CHARS = 4000


# ---------------------------------------------------------------------------
# Key discovery
# ---------------------------------------------------------------------------

def resolve_api_key():
    key = os.environ.get("RUNPOD_API_KEY", "").strip()
    if key:
        return key
    config_path = os.path.expanduser("~/.runpod/config.toml")
    try:
        with open(config_path) as fh:
            match = re.search(r"apikey\s*=\s*'([^']*)'", fh.read())
        if match and match.group(1).strip():
            return match.group(1).strip()
    except OSError:
        pass
    return None


API_KEY = resolve_api_key()


# ---------------------------------------------------------------------------
# REST helpers
# ---------------------------------------------------------------------------

def current_api_key():
    """Re-resolve on each call so a key saved after server start is picked up."""
    global API_KEY
    if not API_KEY:
        API_KEY = resolve_api_key()
    return API_KEY

def rest_call(method, path, body=None, query=""):
    if not current_api_key():
        return {"error": "no_credentials",
                "message": ("No RunPod API key found. Set RUNPOD_API_KEY in the "
                            "environment or run `runpodctl doctor` / "
                            "`runpodctl config --api-key <key>` to save it.")}
    url = f"{BASE_URL}/v2/{path.lstrip('/')}"
    if query:
        url = f"{url}?{query}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Authorization": f"Bearer {current_api_key()}",
                 "Content-Type": "application/json",
                 "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            text = response.read().decode()
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:2000]
        try:
            detail = json.loads(detail)
        except (json.JSONDecodeError, ValueError):
            pass
        return {"error": f"http_{exc.code}", "message": detail}
    except urllib.error.URLError as exc:
        return {"error": "network", "message": str(exc.reason)}


def clip(value, limit=MAX_LOG_CHARS):
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    if len(text) > limit:
        return text[:limit] + f" … [truncated, {len(text)} chars total]"
    return text


def tool_result(payload):
    return {"content": [{"type": "text", "text": clip(payload)}]}


# ---------------------------------------------------------------------------
# Tool schemas
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "account-balance",
        "description": "Get the RunPod account balance and credit amounts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list-gpus",
        "description": ("List GPU types in the RunPod catalog with their "
                        "identifiers, prices and current stock."),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list-pods",
        "description": "List all GPU/CPU pods in the RunPod account.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get-pod",
        "description": "Get one pod by id: state, GPUs, cost, mounts, runtime.",
        "inputSchema": {"type": "object", "required": ["id"],
                        "properties": {"id": {"type": "string"}}},
    },
    {
        "name": "create-pod",
        "description": ("Create a GPU pod. Requires name and gpuId; picks an "
                        "image (e.g. runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04), "
                        "container disk size, data center, env vars and ports. "
                        "Pin minCudaVersion (default '12.8') so modern images land on a "
                        "compatible host. Lists GPU ids first with list-gpus."),
        "inputSchema": {
            "type": "object",
            "required": ["name", "gpuId", "image"],
            "properties": {
                "name": {"type": "string"},
                "gpuId": {"type": "string",
                          "description": "GPU type id from list-gpus, e.g. 'NVIDIA GeForce RTX 4090'"},
                "gpuCount": {"type": "integer", "description": "Number of GPUs (default 1)"},
                "image": {"type": "string", "description": "Docker image reference"},
                "diskGb": {"type": "integer",
                           "description": "Container disk in GB (default 20)"},
                "dataCenterIds": {"type": "array", "items": {"type": "string"},
                                  "description": "Preferred data centers, e.g. ['EU-RO-1']"},
                "cloud": {"type": "string",
                          "description": "Cloud tier: SECURE or COMMUNITY (default SECURE)"},
                "env": {"type": "object", "description": "Environment variables"},
                "ports": {"type": "array", "items": {"type": "string"},
                          "description": "Exposed ports, e.g. ['8888/http']"},
                "minCudaVersion": {"type": "string",
                                   "description": "CUDA floor, '12.8' by default"},
                "startSsh": {"type": "boolean", "description": "Set up SSH access"},
                "templateId": {"type": "string",
                               "description": "Base the pod on a pod template instead of image"},
            },
        },
    },
    {
        "name": "update-pod",
        "description": ("Update a pod's name, container image/disk/env or mounts. "
                        "Fields you pass replace the pod's values; GPU changes may "
                        "restart the pod."),
        "inputSchema": {
            "type": "object",
            "required": ["id"],
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
                "image": {"type": "string"},
                "diskGb": {"type": "integer"},
                "env": {"type": "object"},
            },
        },
    },
    {
        "name": "pod-action",
        "description": "Trigger a state transition on a pod: start, stop or restart.",
        "inputSchema": {"type": "object", "required": ["id", "action"],
                        "properties": {
                            "id": {"type": "string"},
                            "action": {"type": "string",
                                       "enum": ["start", "stop", "restart"]},
                        }},
    },
    {
        "name": "delete-pod",
        "description": "Terminate a pod permanently (also releases its disks). Destructive.",
        "inputSchema": {"type": "object", "required": ["id"],
                        "properties": {"id": {"type": "string"}}},
    },
    {
        "name": "pod-logs",
        "description": "Stream/tail a pod's runtime logs.",
        "inputSchema": {"type": "object", "required": ["id"],
                        "properties": {
                            "id": {"type": "string"},
                            "tail": {"type": "integer",
                                     "description": "Last N lines (default 100)"},
                        }},
    },
    {
        "name": "list-serverless",
        "description": "List serverless endpoints in the account.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "get-serverless",
        "description": "Get one serverless endpoint by id (config, workers, state).",
        "inputSchema": {"type": "object", "required": ["id"],
                        "properties": {"id": {"type": "string"}}},
    },
    {
        "name": "list-network-volumes",
        "description": "List network volumes (id, name, data center, size).",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

TOOL_HANDLERS = {
    "account-balance": lambda args: rest_call("GET", "billing/balance"),
    "list-gpus": lambda args: rest_call("GET", "catalog/gpus"),
    "list-pods": lambda args: rest_call("GET", "pods"),
    "get-pod": lambda args: rest_call("GET", f"pods/{args['id']}"),
    "create-pod": lambda args: handle_create_pod(args),
    "update-pod": lambda args: handle_update_pod(args),
    "pod-action": lambda args: rest_call(
        "POST", f"pods/{args['id']}/action", body={"action": args["action"]}),
    "delete-pod": lambda args: rest_call("DELETE", f"pods/{args['id']}"),
    "pod-logs": lambda args: rest_call(
        "GET", f"pods/{args['id']}/logs",
        query=f"tail={args.get('tail', 100)}"),
    "list-serverless": lambda args: rest_call("GET", "serverless"),
    "get-serverless": lambda args: rest_call("GET", f"serverless/{args['id']}"),
    "list-network-volumes": lambda args: rest_call("GET", "network-volumes"),
}


def handle_create_pod(args):
    gpu = {"id": args["gpuId"], "count": args.get("gpuCount", 1)}
    if args.get("minCudaVersion"):
        gpu["minCudaVersion"] = args["minCudaVersion"]
    body = {"name": args["name"], "gpu": gpu}
    container = {"image": args["image"]}
    if args.get("diskGb"):
        container["disk"] = args["diskGb"]
    if args.get("env"):
        container["env"] = args["env"]
    if args.get("ports"):
        container["ports"] = args["ports"]
    body["container"] = container
    if args.get("dataCenterIds"):
        body["dataCenterIds"] = args["dataCenterIds"]
    if args.get("cloud"):
        body["cloud"] = args["cloud"]
    if args.get("startSsh"):
        body["startSsh"] = True
    if args.get("templateId"):
        body["templateId"] = args["templateId"]
    return rest_call("POST", "pods", body=body)


def handle_update_pod(args):
    body = {}
    container = {}
    if args.get("name"):
        body["name"] = args["name"]
    if args.get("image"):
        container["image"] = args["image"]
    if args.get("diskGb"):
        container["disk"] = args["diskGb"]
    if args.get("env"):
        container["env"] = args["env"]
    if container:
        body["container"] = container
    return rest_call("PATCH", f"pods/{args['id']}", body=body)


# ---------------------------------------------------------------------------
# MCP protocol over stdio (JSON-RPC, one JSON object per line)
# ---------------------------------------------------------------------------

def dispatch(request):
    method = request.get("method")
    request_id = request.get("id")
    is_notification = request_id is None

    def reply(result=None, error=None):
        if is_notification:
            return None
        message = {"jsonrpc": "2.0", "id": request_id}
        if error is not None:
            message["error"] = error
        else:
            message["result"] = result
        return message

    if method == "initialize":
        return reply({
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return reply({})
    if method == "tools/list":
        return reply({"tools": TOOLS})
    if method == "tools/call":
        params = request.get("params", {})
        name = params.get("name")
        handler = TOOL_HANDLERS.get(name)
        if handler is None:
            return reply(error={"code": -32602,
                                "message": f"Unknown tool: {name}"})
        try:
            payload = handler(params.get("arguments") or {})
        except Exception as exc:  # never crash the server on a tool error
            payload = {"error": "tool_exception", "message": str(exc)}
        return reply({"content": [{"type": "text",
                                   "text": clip(payload)}],
                      "isError": isinstance(payload, dict) and "error" in payload})
    if is_notification:
        return None
    return reply(error={"code": -32601, "message": f"Method not found: {method}"})


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = dispatch(request)
        if response is not None:
            sys.stdout.write(json.dumps(response, default=str) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
