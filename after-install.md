## Graphify Browser installed

The **GRAPHIFY** tab (`/graphify`, after the LLM Wiki tab) is read-only. It discovers `graphify-out/` folders under `GRAPHIFY_ROOT` and lets you read the report, explore the graph and query it.

1. Make sure the plugin lives at `~/.hermes/plugins/graphify-browser/` (the directory name must match the plugin name). To install it manually:

   ```bash
   git clone https://github.com/galiehneh/hermes-graphify ~/.hermes/plugins/graphify-browser
   ```

2. Enable it with `hermes plugins enable graphify-browser`.
3. Restart the dashboard once. The backend router is mounted at startup; a plugin rescan only refreshes the tab list. Restarting a service is likewise left to you.
4. Open the dashboard and click **GRAPHIFY**.

### Verify

With the dashboard running (adjust host and port to your setup, and add authentication if the dashboard requires it):

```bash
curl -s http://127.0.0.1:<dashboard-port>/api/plugins/graphify-browser/status
```

You should see JSON with `nodes`, `edges`, `communities` and `god_nodes`. `curl .../graphs` lists every graph that was found.

### Optional configuration

| Variable | Effect |
|---|---|
| `GRAPHIFY_ROOT` | Directory (or several, separated by `:`) searched for `graphify-out/` folders. Defaults to the dashboard's working directory. Set it in `~/.hermes/.env`, then restart the dashboard. |

### Creating a graph

The plugin only reads graphs; Graphify builds them. In a project directory under `GRAPHIFY_ROOT`, run `/graphify .` from your agent. After the first build, `graphify update .` refreshes a code-only graph without an LLM.

This creates `graphify-out/graph.json`, `GRAPH_REPORT.md` and `graph.html`. Use **Refresh** in the dashboard to pick up new or rebuilt graphs.

### Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Tab missing | `graphify-browser` is not in `plugins.enabled`, or the directory name differs from `graphify-browser`. Fix, then rescan. |
| Tab opens but shows an error or "Loading…" forever | The backend router was not mounted. Restart the dashboard once. |
| `404` on `/api/plugins/graphify-browser/*` | Same as above, or the plugin directory is not `~/.hermes/plugins/graphify-browser`. |
| "No Graphify graph found" | `GRAPHIFY_ROOT` does not contain a `graphify-out/graph.json` within 5 directory levels (hidden folders, `node_modules` and symlinks are skipped). |
| `422 invalid_graph` | `graph.json` is truncated or not a Graphify export. Rebuild it with Graphify. |
| `413 too_large` | `graph.json` exceeds 200 MB. Split the corpus into smaller graphs. |
| Overview says there is no `GRAPH_REPORT.md` | The graph was built without a report; run a full Graphify build or `graphify cluster-only`. |
| The **Graphify graph.html** view is blank | Its sandbox blocks external scripts and network access on purpose. Use the native graph view. |

### Safe to remove

Uninstalling is deleting `~/.hermes/plugins/graphify-browser/`, removing `graphify-browser` from `plugins.enabled` and restarting the dashboard. The plugin writes nothing, anywhere.
