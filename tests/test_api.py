"""Tests for the Graphify Browser dashboard API (dashboard/api.py).

Everything runs against a small fixture ``graphify-out/`` whose counts are known by construction, so assertions are exact.
"""

import importlib.util
import json
import os
import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
BASE = "/api/plugins/graphify-browser"

NODES = [
    {"id": "auth_module", "label": "AuthModule", "file_type": "code", "source_file": "src/auth.py",
     "source_location": "L10", "community": 0, "community_name": "Authentication"},
    {"id": "token_store", "label": "TokenStore", "file_type": "code", "source_file": "src/tokens.py",
     "source_location": "L4", "community": 0, "community_name": "Authentication"},
    {"id": "auth_py", "label": "auth.py", "file_type": "code", "source_file": "src/auth.py",
     "source_location": "L1", "community": 0, "community_name": "Authentication"},
    {"id": "db_client", "label": "DatabaseClient", "file_type": "code", "source_file": "src/db.py",
     "source_location": "L20", "community": 1, "community_name": "Storage"},
    {"id": "db_pool", "label": "ConnectionPool", "file_type": "code", "source_file": "src/pool.py",
     "source_location": "L7", "community": 1, "community_name": "Storage"},
    {"id": "orphan", "label": "Café Orphan", "file_type": "document", "source_file": "docs/notes.md",
     "source_location": "L1", "community": 2},
]
LINKS = [
    {"source": "auth_module", "target": "token_store", "relation": "calls", "confidence": "EXTRACTED", "confidence_score": 1.0},
    {"source": "auth_module", "target": "db_client", "relation": "uses", "confidence": "INFERRED", "confidence_score": 0.7},
    {"source": "db_client", "target": "db_pool", "relation": "contains", "confidence": "EXTRACTED", "confidence_score": 1.0},
    {"source": "auth_py", "target": "auth_module", "relation": "contains", "confidence": "EXTRACTED", "confidence_score": 1.0},
    {"source": "auth_py", "target": "token_store", "relation": "contains", "confidence": "EXTRACTED", "confidence_score": 1.0},
    {"source": "token_store", "target": "db_pool", "relation": "mentions", "confidence": "AMBIGUOUS", "confidence_score": 0.2},
    {"source": "token_store", "target": "ghost", "relation": "dangling", "confidence": "EXTRACTED", "confidence_score": 1.0},
]
REPORT = """# Graph Report - /srv/proj  (2026-10-12)

## Corpus Check
- 12 files · ~3,400 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 6 nodes · 6 edges · 3 communities detected

## God Nodes (most connected - your core abstractions)
1. `AuthModule` - 3 edges
2. `TokenStore` - 3 edges
"""
HTML = "<html><body><script>window.x = 1;</script><h1>graph</h1></body></html>"


def _write_graph(directory: Path, nodes=NODES, links=LINKS, report=True, html=True) -> Path:
    directory.mkdir(parents=True)
    payload = {"directed": False, "multigraph": False, "graph": {}, "nodes": nodes, "links": links,
               "hyperedges": [{"id": "h1"}], "built_at_commit": "abc123"}
    (directory / "graph.json").write_text(json.dumps(payload), encoding="utf-8")
    if report:
        (directory / "GRAPH_REPORT.md").write_text(REPORT, encoding="utf-8")
    if html:
        (directory / "graph.html").write_text(HTML, encoding="utf-8")
    return directory


@pytest.fixture(scope="module")
def api_module():
    spec = importlib.util.spec_from_file_location("graphify_api", REPO / "dashboard" / "api.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _client(api_module) -> TestClient:
    api_module._CACHE.clear()
    app = FastAPI()
    app.include_router(api_module.router, prefix=BASE)
    return TestClient(app)


@pytest.fixture
def root(tmp_path, monkeypatch):
    resolved = tmp_path.resolve()
    monkeypatch.setenv("GRAPHIFY_ROOT", str(resolved))
    return resolved


@pytest.fixture
def graph_dir(root):
    return _write_graph(root / "proj" / "graphify-out")


@pytest.fixture
def client(api_module, graph_dir):
    return _client(api_module)


@pytest.fixture
def empty_client(api_module, root):
    return _client(api_module)


def get(client, endpoint, /, **params):
    return client.get(BASE + endpoint, params=params)


def code(response):
    return response.json()["detail"]["code"]


# ─── discovery and status ───────────────────────────────────────────
def test_graphs_lists_discovered_graph_with_artifacts(client, graph_dir, root):
    body = get(client, "/graphs").json()
    assert body["count"] == 1
    entry = body["graphs"][0]
    assert entry["id"] == str(graph_dir)
    assert entry["name"] == "proj/graphify-out"
    assert (entry["has_report"], entry["has_html"], entry["has_tree"]) == (True, True, False)
    assert "mtime" not in entry
    assert body["roots"] == [str(root)]


def test_discovery_skips_hidden_vendor_and_too_deep_directories(client, root):
    _write_graph(root / ".hidden" / "graphify-out")
    _write_graph(root / "node_modules" / "pkg" / "graphify-out")
    _write_graph(root / "a" / "b" / "c" / "d" / "e" / "f" / "graphify-out")
    _write_graph(root / "other" / "graphify-out", report=False, html=False)
    names = {g["name"] for g in get(client, "/graphs").json()["graphs"]}
    assert names == {"proj/graphify-out", "other/graphify-out"}


def test_discovery_ignores_directories_without_graph_json(client, root):
    (root / "empty" / "graphify-out").mkdir(parents=True)
    assert get(client, "/graphs").json()["count"] == 1


def test_root_may_be_a_graphify_out_directory(api_module, root, monkeypatch):
    direct = _write_graph(root / "graphify-out")
    monkeypatch.setenv("GRAPHIFY_ROOT", str(direct))
    body = get(_client(api_module), "/graphs").json()
    assert [g["id"] for g in body["graphs"]] == [str(direct)]


def test_multiple_roots_are_supported(api_module, root, monkeypatch):
    _write_graph(root / "one" / "p" / "graphify-out")
    _write_graph(root / "two" / "q" / "graphify-out")
    monkeypatch.setenv("GRAPHIFY_ROOT", os.pathsep.join([str(root / "one"), str(root / "two")]))
    body = get(_client(api_module), "/graphs").json()
    assert {g["name"] for g in body["graphs"]} == {"p/graphify-out", "q/graphify-out"}


def test_default_root_is_the_working_directory(api_module, root, monkeypatch):
    monkeypatch.delenv("GRAPHIFY_ROOT", raising=False)
    monkeypatch.chdir(root)
    _write_graph(root / "ws" / "graphify-out")
    assert get(_client(api_module), "/graphs").json()["count"] == 1


def test_status_reports_exact_counts(client, graph_dir):
    body = get(client, "/status").json()
    assert body["ok"] is True
    assert (body["nodes"], body["edges"], body["communities"], body["god_nodes"]) == (6, 6, 3, 5)
    assert body["available"] == 1
    assert body["hyperedges"] == 1
    assert body["built_at_commit"] == "abc123"
    assert body["confidence"] == {"EXTRACTED": 4, "INFERRED": 1, "AMBIGUOUS": 1}
    assert body["active"]["id"] == str(graph_dir)


def test_status_on_empty_root_is_zeroed_not_an_error(empty_client):
    response = get(empty_client, "/status")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "available": 0, "active": None, "nodes": 0, "edges": 0,
                               "communities": 0, "god_nodes": 0}


def test_graphs_on_empty_root_is_empty(empty_client):
    assert get(empty_client, "/graphs").json()["graphs"] == []


@pytest.mark.parametrize("endpoint,params", [
    ("/data", {}), ("/report", {}), ("/html", {}), ("/explain", {"node": "x"}), ("/path", {"source": "a", "target": "b"}),
])
def test_missing_graph_is_404(empty_client, endpoint, params):
    response = get(empty_client, endpoint, **params)
    assert response.status_code == 404
    assert code(response) == "no_graph"


# ─── explicit graph selection ───────────────────────────────────────
def test_graph_param_accepts_directory_relative_path_and_graph_file(client, root, graph_dir):
    second = _write_graph(root / "second" / "graphify-out", nodes=NODES[:2], links=LINKS[:1])
    assert get(client, "/status", graph=str(second)).json()["nodes"] == 2
    assert get(client, "/status", graph="second/graphify-out").json()["nodes"] == 2
    assert get(client, "/status", graph=str(second / "graph.json")).json()["nodes"] == 2
    assert get(client, "/status", graph=str(graph_dir)).json()["nodes"] == 6


def test_default_graph_is_the_most_recently_modified(client, root):
    second = _write_graph(root / "second" / "graphify-out", nodes=NODES[:2], links=LINKS[:1])
    os.utime(second / "graph.json", (4_000_000_000, 4_000_000_000))
    assert get(client, "/status").json()["nodes"] == 2


def test_unknown_graph_inside_root_is_404(client):
    response = get(client, "/status", graph="nope/graphify-out")
    assert response.status_code == 404
    assert code(response) == "no_graph"


# ─── input safety ───────────────────────────────────────────────────
@pytest.mark.parametrize("payload", [
    "../outside", "proj/../../etc", "%2e%2e/etc", "%252e%252e/etc", "..%2f..%2fetc", "proj\\graphify-out",
    "proj/graphify-out\x00", "a\nb", "/etc", "/etc/passwd", "%2fetc%2fpasswd", "x" * 2000,
])
def test_graph_param_traversal_is_rejected_and_leaks_nothing(client, root, payload):
    response = get(client, "/status", graph=payload)
    assert response.status_code in (400, 422)
    assert str(root) not in response.text
    assert "/etc" not in response.text


def test_over_decoded_graph_path_is_rejected(client):
    assert get(client, "/status", graph="%25252525252e%25252525252e/x").status_code == 400


def test_symlink_escaping_the_root_is_neither_discovered_nor_served(client, root, tmp_path_factory):
    outside = _write_graph(tmp_path_factory.mktemp("outside") / "graphify-out", nodes=NODES[:1], links=[])
    (root / "link").symlink_to(outside.parent)
    (root / "proj" / "escape").symlink_to(outside)
    names = {g["name"] for g in get(client, "/graphs").json()["graphs"]}
    assert names == {"proj/graphify-out"}
    for graph in ("link/graphify-out", "proj/escape", str(outside)):
        assert get(client, "/status", graph=graph).status_code in (400, 404)


def test_control_characters_in_labels_are_rejected(client):
    for endpoint, params in (("/explain", {"node": "bad\x07text"}), ("/data", {"q": "bad\x07text"})):
        response = get(client, endpoint, **params)
        assert response.status_code == 400
        assert code(response) == "bad_query"


def test_overlong_label_is_rejected(client):
    assert get(client, "/explain", node="x" * 400).status_code == 422


def test_api_is_read_only(api_module, client):
    for route in api_module.router.routes:
        allowed = route.methods - {"HEAD", "OPTIONS"}
        assert allowed == ({"POST"} if route.path == "/query" else {"GET"}), route.path
    for method in ("put", "patch", "delete"):
        assert getattr(client, method)(BASE + "/status").status_code == 405
    assert client.post(BASE + "/status").status_code == 405


def test_no_environment_values_are_exposed(client, monkeypatch):
    monkeypatch.setenv("HERMES_API_TOKEN", "sk-super-secret-token")
    texts = [
        get(client, "/status").text, get(client, "/graphs").text, get(client, "/data").text, get(client, "/report").text,
        get(client, "/html").text, get(client, "/explain", node="AuthModule").text,
        get(client, "/path", source="AuthModule", target="ConnectionPool").text,
        client.post(BASE + "/query", json={"question": "auth module"}).text,
        get(client, "/status", graph="../x").text,
    ]
    assert not any("sk-super-secret-token" in t for t in texts)


# ─── /data ──────────────────────────────────────────────────────────
def test_data_returns_graph_structure_without_dangling_links(client):
    body = get(client, "/data").json()
    assert set(body) == {"nodes", "links", "communities", "god_nodes", "total_nodes", "total_links", "matched_nodes", "truncated"}
    assert (body["total_nodes"], body["total_links"], body["truncated"]) == (6, 6, False)
    assert len(body["nodes"]) == 6 and len(body["links"]) == 6
    node = next(n for n in body["nodes"] if n["id"] == "auth_module")
    assert node == {"id": "auth_module", "label": "AuthModule", "community": 0, "community_name": "Authentication",
                    "file_type": "code", "source_file": "src/auth.py", "source_location": "L10", "degree": 3}
    assert {c["id"]: (c["name"], c["size"]) for c in body["communities"]} == {
        0: ("Authentication", 3), 1: ("Storage", 2), 2: ("Community 2", 1)}
    assert [g["label"] for g in body["god_nodes"]] == ["AuthModule", "TokenStore", "DatabaseClient", "ConnectionPool", "Café Orphan"]
    assert {"source", "target", "relation", "confidence", "confidence_score"} == set(body["links"][0])


def test_data_nodes_are_ordered_by_degree_and_limit_truncates(client):
    body = get(client, "/data", limit=2).json()
    assert [n["id"] for n in body["nodes"]] == ["auth_module", "token_store"]
    assert body["truncated"] is True and body["matched_nodes"] == 6
    assert [(link["source"], link["target"]) for link in body["links"]] == [("auth_module", "token_store")]


def test_data_filters_by_community_and_label(client):
    storage = get(client, "/data", community=1).json()
    assert {n["id"] for n in storage["nodes"]} == {"db_client", "db_pool"}
    assert [(link["source"], link["target"]) for link in storage["links"]] == [("db_client", "db_pool")]
    assert [n["id"] for n in get(client, "/data", q="cafe").json()["nodes"]] == ["orphan"]
    assert get(client, "/data", q="zzz").json()["nodes"] == []


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 999999}, {"community": -1}])
def test_data_rejects_out_of_range_parameters(client, params):
    assert get(client, "/data", **params).status_code == 422


def test_data_accepts_edges_key_and_tolerates_malformed_entries(api_module, root):
    graph_dir = root / "odd" / "graphify-out"
    graph_dir.mkdir(parents=True)
    payload = {"nodes": [{"id": 1, "name": "One"}, "junk", {"label": "no id"}, {"id": 2, "label": "Two", "community": True}],
               "edges": [{"source": 1, "target": 2, "type": "links"}, "junk", {"source": 1}]}
    (graph_dir / "graph.json").write_text(json.dumps(payload))
    body = get(_client(api_module), "/data").json()
    assert [n["label"] for n in body["nodes"]] == ["One", "Two"]
    assert body["links"][0]["relation"] == "links" and body["links"][0]["confidence"] == "EXTRACTED"
    assert body["communities"] == []


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"nodes": 3}'])
def test_corrupt_graph_is_a_clean_422(api_module, root, content):
    graph_dir = root / "bad" / "graphify-out"
    graph_dir.mkdir(parents=True)
    (graph_dir / "graph.json").write_text(content)
    response = get(_client(api_module), "/data")
    assert response.status_code == 422 and code(response) == "invalid_graph"
    assert str(root) not in response.text


def test_oversized_graph_is_413(api_module, client, monkeypatch):
    monkeypatch.setattr(api_module, "MAX_GRAPH_BYTES", 10)
    response = get(client, "/data")
    assert response.status_code == 413 and code(response) == "too_large"


def test_graph_cache_reloads_when_the_file_changes(client, graph_dir):
    assert get(client, "/status").json()["nodes"] == 6
    assert get(client, "/status").json()["nodes"] == 6
    (graph_dir / "graph.json").write_text(json.dumps({"nodes": NODES[:3], "links": []}))
    assert get(client, "/status").json()["nodes"] == 3


def test_graph_cache_is_bounded(api_module, client, root):
    for i in range(api_module.CACHE_SIZE + 3):
        directory = _write_graph(root / f"g{i}" / "graphify-out", nodes=NODES[:1], links=[])
        assert get(client, "/status", graph=str(directory)).json()["nodes"] == 1
    assert len(api_module._CACHE) == api_module.CACHE_SIZE


# ─── /report and /html ──────────────────────────────────────────────
def test_report_returns_content_and_structured_summary(client):
    body = get(client, "/report").json()
    assert body["content"] == REPORT
    summary = body["summary"]
    assert summary["title"] == "Graph Report - /srv/proj  (2026-10-12)"
    assert (summary["files"], summary["words"]) == (12, 3400)
    assert (summary["nodes"], summary["edges"], summary["communities"]) == (6, 6, 3)
    assert summary["sections"] == ["Corpus Check", "Summary", "God Nodes (most connected - your core abstractions)"]
    assert summary["god_nodes"] == [{"label": "AuthModule", "degree": 3}, {"label": "TokenStore", "degree": 3}]


def test_report_missing_is_404(api_module, root):
    _write_graph(root / "bare" / "graphify-out", report=False)
    response = get(_client(api_module), "/report")
    assert response.status_code == 404 and code(response) == "no_report"


def test_report_over_size_cap_is_413(api_module, client, monkeypatch):
    monkeypatch.setattr(api_module, "MAX_REPORT_BYTES", 5)
    assert get(client, "/report").status_code == 413


def test_html_is_served_with_restrictive_headers_and_csp_meta(client):
    response = get(client, "/html")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    policy = response.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "connect-src 'none'" in policy and "sandbox allow-scripts" in policy
    assert "allow-same-origin" not in policy
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.text.startswith('<meta http-equiv="Content-Security-Policy"')
    assert HTML in response.text


def test_html_json_format_returns_the_same_document(client):
    body = get(client, "/html", format="json").json()
    assert body["content"] == get(client, "/html").text
    assert body["bytes"] == len(body["content"].encode("utf-8"))


def test_html_missing_is_404_and_bad_format_is_422(api_module, root):
    _write_graph(root / "bare" / "graphify-out", html=False)
    client = _client(api_module)
    response = get(client, "/html")
    assert response.status_code == 404 and code(response) == "no_html"
    assert get(client, "/html", format="xml").status_code == 422


# ─── /query ─────────────────────────────────────────────────────────
def ask(client, question, **extra):
    return client.post(BASE + "/query", json={"question": question, **extra})


def test_query_finds_seeds_and_traverses_neighbours(client):
    body = ask(client, "How does the auth module work?").json()
    assert body["seeds"][0] == "auth_module"
    assert body["terms"] == ["auth", "module", "work"]
    assert {"auth_module", "token_store", "db_client", "auth_py"} <= {n["id"] for n in body["nodes"]}
    assert body["answer"].splitlines()[0].startswith("SEED AuthModule [src=src/auth.py L10, community=0]")
    assert "EDGE AuthModule --calls [EXTRACTED]--> TokenStore" in body["answer"]
    assert "EDGE AuthModule --uses [INFERRED]--> DatabaseClient" in body["answer"]
    assert {"source", "source_label", "target", "target_label", "relation", "confidence"} <= set(body["edges"][0])
    assert body["truncated"] is False and body["mode"] == "bfs"


def test_query_depth_controls_reach(client):
    shallow = ask(client, "token store", depth=1).json()
    deep = ask(client, "token store", depth=3).json()
    assert "db_client" not in {n["id"] for n in shallow["nodes"]}
    assert "db_client" in {n["id"] for n in deep["nodes"]}


def test_query_dfs_mode(client):
    body = ask(client, "ConnectionPool", mode="dfs", depth=2).json()
    assert body["mode"] == "dfs" and body["seeds"] == ["db_pool"]
    assert {"db_pool", "db_client", "token_store"} <= {n["id"] for n in body["nodes"]}


def test_query_matches_diacritics_and_source_files(client):
    assert ask(client, "cafe").json()["seeds"] == ["orphan"]
    assert ask(client, "tokens").json()["seeds"][0] == "token_store"
    assert ask(client, "docs notes").json()["seeds"] == ["orphan"]


def test_query_without_match_is_an_empty_200(client):
    response = ask(client, "quantum entanglement")
    assert response.status_code == 200
    assert response.json()["seeds"] == [] and response.json()["answer"] == "No matching nodes found."


@pytest.mark.parametrize("question", ["", "   ", "the of and", "bad\x00text", "a"])
def test_query_rejects_unsearchable_questions(client, question):
    response = ask(client, question)
    assert response.status_code == 400 and code(response) == "bad_query"


@pytest.mark.parametrize("payload", [
    {"question": "x" * 501}, {"question": "auth", "depth": 0}, {"question": "auth", "depth": 9},
    {"question": "auth", "mode": "sideways"}, {"question": "auth", "shell": "rm -rf /"}, {}, {"question": 5},
])
def test_query_rejects_invalid_bodies(client, payload):
    assert client.post(BASE + "/query", json=payload).status_code == 422


def test_query_graph_path_selects_graph_and_rejects_traversal(client, root):
    other = _write_graph(root / "second" / "graphify-out", nodes=[NODES[3]], links=[])
    body = ask(client, "database", graph_path=str(other)).json()
    assert body["seeds"] == ["db_client"] and len(body["nodes"]) == 1
    response = ask(client, "database", graph_path="../../etc")
    assert response.status_code == 400 and code(response) == "bad_path"
    assert ask(client, "database", graph_path="nope/graphify-out").status_code == 404


def test_query_caps_result_size(api_module, root, monkeypatch):
    nodes = [{"id": f"n{i}", "label": f"Hub{i}"} for i in range(30)]
    links = [{"source": "n0", "target": f"n{i}", "relation": "r"} for i in range(1, 30)]
    _write_graph(root / "wide" / "graphify-out", nodes=nodes, links=links)
    monkeypatch.setattr(api_module, "QUERY_MAX_NODES", 5)
    monkeypatch.setattr(api_module, "QUERY_MAX_EDGES", 3)
    body = ask(_client(api_module), "Hub0").json()
    assert len(body["nodes"]) == 5 and len(body["edges"]) == 3 and body["truncated"] is True


def test_query_does_not_expand_through_hubs(api_module, root, monkeypatch):
    nodes = [{"id": "seed", "label": "Seed"}, {"id": "hub", "label": "Hub"}, {"id": "far", "label": "Far"}]
    nodes += [{"id": f"leaf{i}", "label": f"Leaf{i}"} for i in range(4)]
    links = [{"source": "seed", "target": "hub", "relation": "r"}, {"source": "hub", "target": "far", "relation": "r"}]
    links += [{"source": "hub", "target": f"leaf{i}", "relation": "r"} for i in range(4)]
    _write_graph(root / "hubby" / "graphify-out", nodes=nodes, links=links)
    monkeypatch.setattr(api_module, "HUB_FLOOR", 3)
    body = ask(_client(api_module), "seed", depth=3).json()
    assert {n["id"] for n in body["nodes"]} == {"seed", "hub"}


# ─── /explain ───────────────────────────────────────────────────────
def test_explain_groups_neighbours_by_confidence(client):
    body = get(client, "/explain", node="AuthModule").json()
    assert body["node"]["id"] == "auth_module" and body["node"]["degree"] == 3
    assert body["counts"] == {"extracted": 2, "inferred": 1, "ambiguous": 0}
    assert {n["id"] for n in body["extracted"]} == {"token_store", "auth_py"}
    inferred = body["inferred"][0]
    assert (inferred["id"], inferred["relation"], inferred["direction"], inferred["confidence_score"]) == ("db_client", "uses", "out", 0.7)
    incoming = next(n for n in body["extracted"] if n["id"] == "auth_py")
    assert incoming["direction"] == "in" and incoming["relation"] == "contains"
    assert len(body["neighbors"]) == 3
    assert body["attributes"]["source_location"] == "L10" and "norm_label" not in body["attributes"]


def test_explain_resolves_ids_prefixes_and_diacritics(client):
    assert get(client, "/explain", node="token_store").json()["node"]["id"] == "token_store"
    assert get(client, "/explain", node="tokens").json()["node"]["id"] == "token_store"
    assert get(client, "/explain", node="CAFE orphan").json()["node"]["id"] == "orphan"
    assert get(client, "/explain", node="connection").json()["node"]["id"] == "db_pool"


def test_explain_reports_other_matches_and_ambiguous_edges(client):
    body = get(client, "/explain", node="auth").json()
    assert body["node"]["id"] == "auth_module"
    assert [m["id"] for m in body["other_matches"]] == ["auth_py"]
    pool = get(client, "/explain", node="ConnectionPool").json()
    assert pool["counts"]["ambiguous"] == 1 and pool["ambiguous"][0]["id"] == "token_store"


def test_explain_unknown_node_is_404_and_isolated_node_has_no_neighbours(client):
    response = get(client, "/explain", node="DoesNotExist")
    assert response.status_code == 404 and code(response) == "node_not_found"
    assert get(client, "/explain", node="orphan").json()["neighbors"] == []
    assert get(client, "/explain").status_code == 422
    assert get(client, "/explain", node="   ").status_code == 400


# ─── /path ──────────────────────────────────────────────────────────
def test_path_returns_shortest_hops(client):
    body = get(client, "/path", source="AuthModule", target="ConnectionPool").json()
    assert body["length"] == 2
    assert [n["id"] for n in body["path"]][0::2] == ["auth_module", "db_pool"]
    assert body["source"]["id"] == "auth_module" and body["target"]["id"] == "db_pool"
    assert len(body["hops"]) == 2
    assert "auth_module" in {body["hops"][0]["source"], body["hops"][0]["target"]}


def test_path_prefers_the_most_trustworthy_parallel_edge(api_module, root):
    links = [{"source": "auth_module", "target": "token_store", "relation": "maybe", "confidence": "AMBIGUOUS"},
             {"source": "auth_module", "target": "token_store", "relation": "calls", "confidence": "EXTRACTED"}]
    _write_graph(root / "multi" / "graphify-out", nodes=NODES[:2], links=links)
    body = get(_client(api_module), "/path", source="AuthModule", target="TokenStore").json()
    assert body["hops"][0]["relation"] == "calls" and body["length"] == 1


def test_path_same_node_has_zero_hops(client):
    body = get(client, "/path", source="AuthModule", target="auth_module").json()
    assert body["length"] == 0 and body["hops"] == [] and len(body["path"]) == 1


def test_path_edges_are_traversed_in_both_directions(client):
    body = get(client, "/path", source="ConnectionPool", target="auth.py").json()
    assert body["length"] == 2
    assert body["path"][0]["id"] == "db_pool" and body["path"][-1]["id"] == "auth_py"


def test_path_between_disconnected_nodes_is_404(client):
    response = get(client, "/path", source="AuthModule", target="orphan")
    assert response.status_code == 404 and code(response) == "no_path"


def test_path_unknown_or_invalid_nodes(client):
    assert code(get(client, "/path", source="Nope", target="AuthModule")) == "node_not_found"
    assert code(get(client, "/path", source="AuthModule", target="Nope")) == "node_not_found"
    assert get(client, "/path", source="a\x00b", target="AuthModule").status_code == 400
    assert get(client, "/path", source="AuthModule").status_code == 422


# ─── packaging ──────────────────────────────────────────────────────
def _simple_yaml(text):
    """Top-level scalars and the ``dashboard`` mapping of plugin.yaml, without a YAML dependency."""
    flat, section = {}, None
    for line in text.splitlines():
        match = re.match(r"^(\s*)([\w-]+):\s*(.*)$", line)
        if not match:
            continue
        indent, key, value = match.groups()
        if not indent and not value:
            section = key
        elif indent and section == "dashboard":
            flat["dashboard." + key] = value.strip().strip('"')
        elif not indent:
            flat[key] = value.strip().strip('"')
    return flat


def test_manifest_and_plugin_yaml_agree():
    meta = _simple_yaml((REPO / "plugin.yaml").read_text())
    manifest = json.loads((REPO / "dashboard" / "manifest.json").read_text())
    assert meta["name"] == manifest["name"] == "graphify-browser"
    assert meta["version"] == manifest["version"]
    assert manifest["entry"] == f"plugin.js?v={manifest['version']}"
    assert meta["dashboard.path"] == manifest["tab"]["path"] == "/graphify"
    assert meta["dashboard.position"] == manifest["tab"]["position"] == "after:llm-wiki"
    assert meta["dashboard.icon"] == manifest["icon"] == "Share2"
    assert meta["author"] == manifest["author"] == "galiehneh"
    assert meta["repository"] == manifest["repository"] == "https://github.com/galiehneh/hermes-graphify"
    assert manifest["has_api"] is True and (REPO / "dashboard" / manifest["api"]).is_file()
    assert (REPO / "dashboard" / "plugin.js").is_file()


def test_repository_ships_required_files():
    for name in ("LICENSE", "README.md", "after-install.md", "pytest.ini", "requirements-dev.txt"):
        assert (REPO / name).is_file(), name
    assert "MIT License" in (REPO / "LICENSE").read_text()


def test_frontend_is_self_contained_and_registers_the_plugin():
    js = (REPO / "dashboard" / "plugin.js").read_text()
    assert 'registry.register("graphify-browser"' in js
    assert "/api/plugins/graphify-browser" in js
    assert not re.search(r"https?://", js)
    assert not re.search(r"\.innerHTML|dangerouslySetInnerHTML|\beval\(|new Function\(", js)
    assert not re.search(r"<script|@import|\bimport\s*\(", js)


def test_backend_never_spawns_processes_or_writes_files():
    source = (REPO / "dashboard" / "api.py").read_text()
    assert not re.search(r"\bsubprocess\b|os\.system|os\.popen|\bexec\(|\beval\(", source)
    assert not re.search(r"write_text|write_bytes|open\([^)]*['\"][wax]|\.unlink|\.rmdir|shutil|os\.remove|os\.rename", source)
