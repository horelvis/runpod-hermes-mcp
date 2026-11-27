# runpod-hermes-mcp

Zero-dependency MCP (Model Context Protocol) server for **RunPod**, written in
a single Python 3 file with no packages to install. It exposes RunPod's REST v2
control plane as MCP tools over stdio.

Built for [Hermes Agent](https://hermes-agent.nousresearch.com/docs), and works
with any MCP client (Claude Code, opencode, etc.).

## Tools (12)

| Tool | Method | What it does |
|---|---|---|
| `account-balance` | `GET /v2/billing/balance` | Account balance and credits |
| `list-gpus` | `GET /v2/catalog/gpus` | GPU types, prices, live stock |
| `list-pods` | `GET /v2/pods` | All pods in the account |
| `get-pod` | `GET /v2/pods/{id}` | One pod: state, GPUs, cost, mounts |
| `create-pod` | `POST /v2/pods` | Create a GPU pod (pins a CUDA floor) |
| `update-pod` | `PATCH /v2/pods/{id}` | Update name/image/disk/env |
| `pod-action` | `POST /v2/pods/{id}/action` | `start` / `stop` / `restart` |
| `delete-pod` | `DELETE /v2/pods/{id}` | Terminate a pod (destructive) |
| `pod-logs` | `GET /v2/pods/{id}/logs` | Tail runtime logs |
| `list-serverless` | `GET /v2/serverless` | Serverless endpoints |
| `get-serverless` | `GET /v2/serverless/{id}` | One endpoint's config and state |
| `list-network-volumes` | `GET /v2/network-volumes` | Network volumes |

The API contract is RunPod's REST v2 OpenAPI document:
`https://api.runpod.io/v2/openapi.json`

## Authentication

The server looks for a key in this order:

1. `RUNPOD_API_KEY` environment variable.
2. The key saved by `runpodctl` in `~/.runpod/config.toml`
   (`runpodctl doctor` or `runpodctl config --api-key <key>`).

Get a key at <https://www.runpod.io/console/user/settings>.

## Install in Hermes Agent

Add to `mcp_servers` in `~/.hermes/config.yaml` (replace the path with yours):

```yaml
mcp_servers:
  runpod:
    command: python3
    args: [/Users/YOU/runpod-hermes-mcp/runpod_mcp_server.py]
```

Restart Hermes. The tools appear as `mcp__runpod__*` and can be discovered with
`tool_search`.

## Install in Claude Code

```bash
claude mcp add runpod -s user -- python3 /path/to/runpod_mcp_server.py
```

## Install in opencode

Add to `~/.config/opencode/opencode.json`:

```json
{
  "mcp": {
    "runpod": {
      "type": "local",
      "command": ["python3", "/path/to/runpod_mcp_server.py"]
    }
  }
}
```

## Manual smoke test

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"probe","version":"0"}}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
| python3 runpod_mcp_server.py
```

## Notes

- `create-pod` defaults `minCudaVersion` handling to whatever you pass; pass
  `"12.8"` unless the image needs CUDA 13 (`"13.0"`), so modern images never
  land on a too-old host.
- Destructive tools (`delete-pod`) return the API's response; always read a
  pod back after mutations — the client agent is responsible for verify-reads.
- No third-party dependencies; Python 3.9+ standard library only.

## License

MIT
