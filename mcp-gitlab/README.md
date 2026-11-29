# mcp-gitlab

Korean version: [README.ko.md](README.ko.md)

C# remote MCP server for GitLab REST API operations over Streamable HTTP and legacy SSE.

## Lineage

- Upstream / porting source: none.
- Strategy: direct C# MCP server calling the GitLab REST API.
- Runtime requirement: `GITLAB_BASE_URL` must point to a reachable GitLab instance. `GITLAB_TOKEN` is required for private resources and writes.

## Build

```powershell
docker build -t local/mcp-gitlab .
```

## Air Gap Export

Use [airgap/README.ko.md](airgap/README.ko.md) to export `local/mcp-gitlab:latest` as `airgap/local-mcp-gitlab.tar`, copy it to an air-gapped machine, load it with `docker load`, and run it.

## Run

```powershell
docker run --rm -p 127.0.0.1:8091:8080 `
  -e "GITLAB_BASE_URL=https://gitlab.example.local" `
  -e "GITLAB_TOKEN=<token>" `
  local/mcp-gitlab
```

Connect MCP clients with Streamable HTTP at `http://localhost:8091/mcp` or legacy SSE at `http://localhost:8091/sse` in the default shared-token mode.

For request-scoped personal tokens, set `MCP_GITLAB_STATELESS=true` and send `X-GitLab-Token` on every request to `/mcp`. This mode does not retain user sessions or expose legacy SSE. A configured `GITLAB_TOKEN` remains the shared fallback; leave it empty to require a personal token. Stateless requests without either credential receive HTTP 401. Default shared mode retains anonymous access for public GitLab resources. Shared session mode rejects personal-token overrides to prevent credential reuse across requests.

## Tools

| Tool | What it does |
| --- | --- |
| `config` | Returns GitLab base URL and token presence. |
| `list_projects` | Lists visible projects. |
| `get_project` | Gets one project by id or path. |
| `list_issues` | Lists project issues. |
| `create_issue` | Creates a project issue. |
| `list_merge_requests` | Lists project merge requests. |
| `get_file` | Reads a repository file. |
| `create_or_update_file` | Creates or updates a repository file. |

List tools default to GitLab's maximum page size of 100 and expose `page` for unrestricted pagination.

## Environment

| Variable | Default | Purpose |
| --- | --- | --- |
| `GITLAB_BASE_URL` | `http://gitlab.local` | GitLab base URL. |
| `GITLAB_TOKEN` | empty | Shared personal/project/group access token fallback. |
| `MCP_GITLAB_STATELESS` | `false` | Set `true` for per-request `X-GitLab-Token` credentials; disables legacy SSE sessions. |
| `MCP_ENABLE_GITLAB_WRITES` | `true` in Dockerfile | Set `false` to block issue and file writes. |

## Kubernetes

Kubernetes manifests are available in [k8s/](k8s/README.ko.md). The server is cluster-native when the GitLab endpoint is reachable from the `mcp-servers` namespace and the token is provided as a Secret.



The remote Kubernetes bundle and its authenticated gateway are documented in [remote-mcp-k8s](../remote-mcp-k8s/README.ko.md).
