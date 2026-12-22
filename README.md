# hermes-graphify

[![CI](https://github.com/galiehneh/hermes-graphify/actions/workflows/ci.yml/badge.svg)](https://github.com/galiehneh/hermes-graphify/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Read-only Hermes dashboard plugin (`graphify-browser`) for visualizing, inspecting and querying knowledge graphs produced by [Graphify](https://pypi.org/project/graphifyy/) (`graphify-out/graph.json`, `GRAPH_REPORT.md`, `graph.html`).

> Not affiliated with Nous Research or the Graphify project.

- Dashboard tab: **Graphify** at `/graphify`, placed after the LLM Wiki tab, icon `Share2`.
- Strictly read-only: it never writes, deletes or executes anything and never starts a process.
- Self-contained: no CDN scripts, no remote assets, no `innerHTML`.

## Features

| Sub-tab | What it does |
|---|---|
| **Overview / Report** | Metric cards (nodes, edges, extracted / inferred / ambiguous split, communities, god nodes, hyperedges, corpus size, commit), the rendered `GRAPH_REPORT.md`, god-node and community lists. |
| **Interactive Graph** | Force-directed SVG graph with community colours, dashed inferred / ambiguous edges, name/file filter, community toggles, zoom and pan, a node-detail panel (extracted vs inferred neighbours), and an optional sandboxed view of Graphify's own `graph.html`. |
| **Query & Traverse** | *Ask* (BFS/DFS traversal for a question), *Explain* (node details and neighbours), *Shortest path* (hop-by-hop with confidence). |

The top bar has a graph selector, status badges (Nodes, Edges, Communities, God nodes) and a Refresh button.

## Install

```bash
git clone https://github.com/galiehneh/hermes-graphify ~/.hermes/plugins/graphify-browser
hermes plugins enable graphify-browser
```

The directory name must equal the plugin name (`graphify-browser`). Set `GRAPHIFY_ROOT` in `~/.hermes/.env` to the folder that holds your projects, then restart the dashboard once (backend routes are mounted at startup). See [after-install.md](after-install.md) for verification and troubleshooting.

## Configuration

| Variable | Effect |
|---|---|
| `GRAPHIFY_ROOT` | Directory (or several, separated by `:`) searched for `graphify-out/` folders, up to 5 levels deep. Defaults to the dashboard's working directory, so setting it is recommended. A root may itself be a `graphify-out/` directory. |

Hidden directories and `node_modules`, `venv`, `site-packages`, `__pycache__`, `dist`, `build`, `target` are skipped; symlinks are never followed during discovery.

## API

Mounted by Hermes at `/api/plugins/graphify-browser`. Every graph endpoint takes an optional `graph` parameter (a directory or `graph.json` path, absolute or relative to a root, inside a configured root). Without it the most recently modified graph is used. `POST /query` takes it as `graph_path`.

| Endpoint | Description |
|---|---|
| `GET /status` | Counts for the active graph (nodes, edges, communities, god nodes, hyperedges, confidence split, commit) and how many graphs exist. Zeroed, not an error, when none exist. |
| `GET /graphs` | Discovered `graphify-out` directories: `id`, `name`, size, modified, and whether a report / `graph.html` / `GRAPH_TREE.html` exists. |
| `GET /data?limit=&community=&q=` | `{nodes, links, communities, god_nodes, total_nodes, total_links, matched_nodes, truncated}`. The `limit` (default 2000, max 20000) keeps the most connected nodes. |
| `GET /report` | `GRAPH_REPORT.md` content plus a parsed summary (title, sections, files, words, counts, god nodes). `404 no_report` when absent. |
| `GET /html?format=html\|json` | `graph.html` with a restrictive CSP (`default-src 'none'`, no network, `sandbox allow-scripts`). The UI embeds the `json` form in an iframe with `sandbox="allow-scripts"` and no `allow-same-origin`. |
| `POST /query` | `{question, graph_path?, mode?: "bfs"\|"dfs", depth?: 1-6}`. Scores nodes against the question, traverses from the best matches (hubs are not expanded) and returns `seeds`, `nodes`, `edges` and a text `answer`. |
| `GET /explain?node=` | Node details and neighbours grouped as `extracted`, `inferred` and `ambiguous`, plus `other_matches`. |
| `GET /path?source=&target=` | Shortest path as `path` nodes and `hops` (relation, direction, confidence). `404 no_path` when disconnected. |

Errors are `{"detail": {"code", "message"}}`: `400` for invalid input (`bad_path`, `bad_query`), `404` for a missing graph, report, node or path, `413` for oversized files, `422` for a corrupt `graph.json`. Server paths are never echoed in errors.

Queries run in-process against `graph.json` using the same ideas as `graphify query` (term scoring, BFS/DFS, hub guard); the Graphify CLI is not required and is never invoked.

## Security

- Path inputs are validated: control characters, backslashes, `..` segments and repeated percent-encoding are rejected, then the resolved path must stay inside a configured root (symlink escapes included).
- Only `graph.json`, `GRAPH_REPORT.md` and `graph.html` are opened inside a graph directory, with size caps.
- Only `GRAPHIFY_ROOT` is read from the environment; no other environment values or tokens are exposed.
- The frontend renders every string as a React text child; markdown is built from elements, and links are limited to `http(s)` and `mailto`.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```

The tests build a fixture `graphify-out/` (`graph.json`, `GRAPH_REPORT.md`, `graph.html`) in a temporary directory and exercise every route, input validation, discovery and packaging.

## License

MIT, see [LICENSE](LICENSE).
