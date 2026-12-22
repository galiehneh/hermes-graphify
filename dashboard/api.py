"""Graphify Browser plugin API: strictly read-only access to Graphify knowledge graphs.

Security model
- Nothing here writes, renames, deletes or executes anything. Only ``GET`` routes plus the side-effect-free
  ``POST /query`` exist, and the only file operations are reads. Queries run in-process against ``graph.json``;
  no child process is ever started.
- Graphs are only readable inside the configured roots (``GRAPHIFY_ROOT``, an ``os.pathsep``-separated list; default
  the dashboard's working directory). Within a graph directory only the
  fixed names ``graph.json``, ``GRAPH_REPORT.md`` and ``graph.html`` are ever opened.
- Every client-supplied graph path goes through ``_clean_path`` (control characters, backslashes, ``..`` segments,
  repeated percent-decoding) and is then resolved and required to stay inside a root. That also rejects symlinks
  pointing outside it.
- ``graph.html`` is served with a restrictive Content-Security-Policy and is meant to be embedded in a sandboxed
  iframe without ``allow-same-origin``.
- Errors carry a stable ``code`` and a short message; server paths and environment values are never echoed back.
"""

import json
import os
import re
import unicodedata
from collections import OrderedDict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(tags=["graphify-browser"])

GRAPH_DIR_NAME = "graphify-out"
GRAPH_FILE = "graph.json"
REPORT_FILE = "GRAPH_REPORT.md"
HTML_FILE = "graph.html"
TREE_FILE = "GRAPH_TREE.html"

MAX_GRAPH_BYTES = 200_000_000
MAX_REPORT_BYTES = 2_000_000
MAX_HTML_BYTES = 50_000_000
MAX_PATH_LEN = 1024
MAX_QUERY_LEN = 500
MAX_LABEL_LEN = 300
MAX_DECODE_ROUNDS = 3
MAX_DISCOVERY_DEPTH = 5
MAX_DISCOVERY_DIRS = 20_000
MAX_GRAPHS = 100
CACHE_SIZE = 4
DEFAULT_DATA_LIMIT = 2000
MAX_DATA_LIMIT = 20_000
GOD_NODE_COUNT = 10
QUERY_SEEDS = 3
QUERY_MAX_NODES = 60
QUERY_MAX_EDGES = 150
HUB_FLOOR = 50
MAX_NEIGHBORS = 200
MAX_CANDIDATES = 10
CONFIDENCES = ("EXTRACTED", "INFERRED", "AMBIGUOUS")
SKIP_DIRS = frozenset({"node_modules", "__pycache__", "venv", "site-packages", "dist", "build", "target"})
STOPWORDS = frozenset(
    "a an and are as at be by do does for from how i in is it of on or the this that to what when where which who "
    "why with about between into".split()
)
HTML_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
    "font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'"
)

_BAD_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_TOKEN = re.compile(r"\w+", re.UNICODE)
_COUNTS_LINE = re.compile(
    r"(\d[\d,]*)\s+nodes\s*[·•|,-]\s*(\d[\d,]*)\s+edges(?:\s*[·•|,-]\s*(\d[\d,]*)\s+communities)?", re.I
)
_CORPUS_LINE = re.compile(r"(\d[\d,]*)\s+files\s*·\s*~?(\d[\d,]*)\s+words", re.I)
_REPORT_TITLE = re.compile(r"^#\s+(.+?)\s*$", re.M)
_REPORT_SECTION = re.compile(r"^##\s+(.+?)\s*$", re.M)
_REPORT_GOD = re.compile(r"^\s*\d+\.\s+`([^`]+)`\s+-\s+(\d+)\s+edges", re.M)


# ─── errors ─────────────────────────────────────────────────────────
def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


# ─── roots and discovery ────────────────────────────────────────────
def _roots() -> tuple[Path, ...]:
    explicit = os.environ.get("GRAPHIFY_ROOT", "").strip()
    if explicit:
        raw = [part for part in explicit.split(os.pathsep) if part.strip()]
    else:
        raw = [str(Path.cwd())]
    seen: dict[Path, None] = {}
    for part in raw:
        resolved = Path(part.strip()).expanduser().resolve()
        if resolved.is_dir():
            seen[resolved] = None
    return tuple(seen)


def _is_graph_dir(path: Path) -> bool:
    return (path / GRAPH_FILE).is_file()


def _discover_under(root: Path) -> list[Path]:
    if root.name == GRAPH_DIR_NAME and _is_graph_dir(root):
        return [root]
    found: list[Path] = []
    visited = 0
    for current, dirs, _ in os.walk(root, followlinks=False):
        visited += 1
        base = Path(current)
        if base.name == GRAPH_DIR_NAME and _is_graph_dir(base):
            found.append(base)
            dirs[:] = []
            continue
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        if len(base.relative_to(root).parts) >= MAX_DISCOVERY_DEPTH:
            dirs[:] = []
        if visited >= MAX_DISCOVERY_DIRS or len(found) >= MAX_GRAPHS:
            break
    return found


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(timespec="seconds")


def _describe(path: Path, root: Path) -> dict[str, Any]:
    stat = (path / GRAPH_FILE).stat()
    rel = path.relative_to(root).as_posix() if path != root else path.name
    return {
        "id": str(path),
        "name": rel,
        "root": str(root),
        "bytes": stat.st_size,
        "modified": _iso(stat.st_mtime),
        "mtime": stat.st_mtime,
        "has_report": (path / REPORT_FILE).is_file(),
        "has_html": (path / HTML_FILE).is_file(),
        "has_tree": (path / TREE_FILE).is_file(),
    }


def _discover() -> list[dict[str, Any]]:
    graphs: dict[str, dict[str, Any]] = {}
    for root in _roots():
        for path in _discover_under(root):
            info = _describe(path, root)
            graphs.setdefault(info["id"], info)
    return sorted(graphs.values(), key=lambda g: (-g["mtime"], g["id"]))[:MAX_GRAPHS]


def _public(info: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in info.items() if k != "mtime"}


# ─── input safety ───────────────────────────────────────────────────
def _clean_path(value: str) -> str:
    """Validate a client-supplied graph path and return its fully percent-decoded form."""
    if not value or len(value) > MAX_PATH_LEN or _BAD_CHARS.search(value) or "\\" in value:
        raise _fail(400, "bad_path", "Invalid graph path.")
    decoded = value
    for _ in range(MAX_DECODE_ROUNDS):
        step = unquote(decoded)
        if step == decoded:
            break
        decoded = step
    else:
        if unquote(decoded) != decoded:
            raise _fail(400, "bad_path", "Invalid graph path.")
    if _BAD_CHARS.search(decoded) or "\\" in decoded or ".." in decoded.split("/"):
        raise _fail(400, "bad_path", "Invalid graph path.")
    return decoded


def _clean_text(value: Optional[str], name: str, max_len: int = MAX_LABEL_LEN) -> str:
    text = (value or "").strip()
    if not text or len(text) > max_len or _BAD_CHARS.search(text):
        raise _fail(400, "bad_query", f"Invalid {name}.")
    return text


def _graph_dir(graph: Optional[str]) -> Path:
    """Resolve the requested graph (directory or graph.json file) to a directory inside a root."""
    if graph is None or not graph.strip():
        found = _discover()
        if not found:
            raise _fail(404, "no_graph", "No Graphify graph found.")
        return Path(found[0]["id"])
    roots = _roots()
    clean = _clean_path(graph.strip())
    candidates = [Path(clean)] if clean.startswith("/") else [root / clean for root in roots]
    inside = False
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved.name == GRAPH_FILE and resolved.is_file():
            resolved = resolved.parent
        if any(resolved.is_relative_to(root) for root in roots):
            inside = True
            if _is_graph_dir(resolved):
                return resolved
    if not inside:
        raise _fail(400, "bad_path", "Invalid graph path.")
    raise _fail(404, "no_graph", "No such Graphify graph.")


# ─── graph model ────────────────────────────────────────────────────
def _number(value: Any, default: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _community_id(node: dict[str, Any]) -> Optional[int]:
    value = node.get("community")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _is_file_node(node: dict[str, Any]) -> bool:
    source = _text(node.get("source_file")).replace("\\", "/")
    return bool(source) and node["label"] == source.rsplit("/", 1)[-1]


class Graph:
    """Parsed ``graph.json``: nodes by id, edges and an undirected adjacency map."""

    def __init__(self, data: dict[str, Any]) -> None:
        commit = data.get("built_at_commit")
        self.built_at_commit = commit if isinstance(commit, str) else None
        self.nodes: dict[str, dict[str, Any]] = {}
        for raw in data.get("nodes") or []:
            if isinstance(raw, dict) and raw.get("id") is not None:
                node = dict(raw)
                node["id"] = str(raw["id"])
                node["label"] = str(raw.get("label") or raw.get("name") or node["id"])
                self.nodes.setdefault(node["id"], node)
        self.edges: list[dict[str, Any]] = []
        self.adj: dict[str, dict[str, list[dict[str, Any]]]] = {nid: {} for nid in self.nodes}
        for raw in data.get("links") or data.get("edges") or []:
            if isinstance(raw, dict):
                self._add_edge(raw)
        hyper = data.get("hyperedges")
        self.hyperedges = len(hyper) if isinstance(hyper, list) else 0
        self.communities = self._communities()

    def _add_edge(self, raw: dict[str, Any]) -> None:
        src, dst = str(raw.get("source")), str(raw.get("target"))
        if src not in self.nodes or dst not in self.nodes:
            return
        conf = str(raw.get("confidence") or "EXTRACTED").upper()
        edge = {
            "source": src,
            "target": dst,
            "relation": str(raw.get("relation") or raw.get("type") or "related_to"),
            "confidence": conf,
            "confidence_score": _number(raw.get("confidence_score"), 1.0 if conf == "EXTRACTED" else 0.5),
        }
        self.edges.append(edge)
        if src != dst:
            self.adj[src].setdefault(dst, []).append(edge)
            self.adj[dst].setdefault(src, []).append(edge)

    def degree(self, node_id: str) -> int:
        return len(self.adj[node_id])

    def _communities(self) -> dict[int, dict[str, Any]]:
        groups: dict[int, dict[str, Any]] = {}
        for node in self.nodes.values():
            cid = _community_id(node)
            if cid is None:
                continue
            entry = groups.setdefault(cid, {"id": cid, "name": f"Community {cid}", "size": 0})
            entry["size"] += 1
            if node.get("community_name"):
                entry["name"] = str(node["community_name"])
        return dict(sorted(groups.items()))

    def god_nodes(self, count: int = GOD_NODE_COUNT) -> list[dict[str, Any]]:
        ranked = sorted(self.nodes, key=lambda n: (-self.degree(n), n))
        real = [n for n in ranked if not _is_file_node(self.nodes[n])]
        return [{"id": n, "label": self.nodes[n]["label"], "degree": self.degree(n)} for n in real[:count]]

    def confidence_counts(self) -> dict[str, int]:
        counts = {name: 0 for name in CONFIDENCES}
        for edge in self.edges:
            counts[edge["confidence"]] = counts.get(edge["confidence"], 0) + 1
        return counts

    def brief(self, node_id: str) -> dict[str, Any]:
        node = self.nodes[node_id]
        cid = _community_id(node)
        return {
            "id": node_id,
            "label": node["label"],
            "community": cid,
            "community_name": self.communities[cid]["name"] if cid is not None else None,
            "file_type": _text(node.get("file_type")),
            "source_file": _text(node.get("source_file")),
            "source_location": _text(node.get("source_location")),
            "degree": self.degree(node_id),
        }


_CACHE: "OrderedDict[tuple[str, int, int], Graph]" = OrderedDict()


def _load(directory: Path) -> Graph:
    path = directory / GRAPH_FILE
    try:
        stat = path.stat()
    except OSError:
        raise _fail(404, "no_graph", "No such Graphify graph.") from None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _CACHE.get(key)
    if cached is not None:
        _CACHE.move_to_end(key)
        return cached
    if stat.st_size > MAX_GRAPH_BYTES:
        raise _fail(413, "too_large", "Graph file is too large.")
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        raise _fail(422, "invalid_graph", "graph.json is not valid JSON.") from None
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        raise _fail(422, "invalid_graph", "graph.json has no node list.")
    graph = Graph(data)
    _CACHE[key] = graph
    while len(_CACHE) > CACHE_SIZE:
        _CACHE.popitem(last=False)
    return graph


def _active(graph: Optional[str]) -> Graph:
    return _load(_graph_dir(graph))


# ─── text matching and traversal ────────────────────────────────────
def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(_normalize(text))


def _find_nodes(graph: Graph, label: str) -> list[str]:
    """Node ids matching ``label``, best tier first: id, exact label, label prefix, label/file substring."""
    needle = _normalize(label).strip()
    tiers: list[list[str]] = [[], [], [], []]
    for nid, node in graph.nodes.items():
        norm = _normalize(node["label"])
        if nid == label or _normalize(nid) == needle:
            tiers[0].append(nid)
        elif norm == needle:
            tiers[1].append(nid)
        elif norm.startswith(needle):
            tiers[2].append(nid)
        elif needle in norm or needle in _normalize(_text(node.get("source_file"))):
            tiers[3].append(nid)
    ordered: list[str] = []
    for tier in tiers:
        ordered.extend(sorted(tier, key=lambda n: (-graph.degree(n), n)))
    return ordered


def _resolve_node(graph: Graph, label: str, name: str) -> tuple[str, list[str]]:
    matches = _find_nodes(graph, _clean_text(label, name))
    if not matches:
        raise _fail(404, "node_not_found", f"No node matches the {name}.")
    return matches[0], matches[1 : MAX_CANDIDATES + 1]


def _score_nodes(graph: Graph, terms: list[str]) -> list[tuple[float, str]]:
    scored = []
    for nid, node in graph.nodes.items():
        label = _normalize(node["label"])
        label_tokens = set(_tokens(node["label"]))
        source = _normalize(_text(node.get("source_file")))
        score = 0.0
        for term in terms:
            if term in label_tokens:
                score += 2.0
            elif term in label:
                score += 1.0
            if term in source:
                score += 0.5
        if score:
            scored.append((score + min(graph.degree(nid), 100) / 1000, nid))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


def _hub_threshold(graph: Graph) -> int:
    degrees = sorted(len(neigh) for neigh in graph.adj.values())
    return max(HUB_FLOOR, degrees[int(len(degrees) * 0.99)]) if degrees else HUB_FLOOR


def _traverse(graph: Graph, seeds: list[str], depth: int, mode: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Walk outward from ``seeds``; hubs are visited but not expanded, unless they are seeds."""
    threshold = _hub_threshold(graph)
    seed_set = set(seeds)
    visited: dict[str, int] = {}
    walked: list[tuple[str, str]] = []
    if mode == "dfs":
        stack = [(nid, 0) for nid in reversed(seeds)]
        while stack:
            nid, level = stack.pop()
            if nid in visited or level > depth:
                continue
            visited[nid] = level
            if nid not in seed_set and graph.degree(nid) >= threshold:
                continue
            for neigh in sorted(graph.adj[nid], key=lambda n: (graph.degree(n), n)):
                if neigh not in visited:
                    stack.append((neigh, level + 1))
                    walked.append((nid, neigh))
    else:
        visited = {nid: 0 for nid in seeds}
        frontier = list(seeds)
        for level in range(1, depth + 1):
            following: list[str] = []
            for nid in frontier:
                if nid not in seed_set and graph.degree(nid) >= threshold:
                    continue
                for neigh in sorted(graph.adj[nid]):
                    walked.append((nid, neigh))
                    if neigh not in visited:
                        visited[neigh] = level
                        following.append(neigh)
            frontier = following
    ordered = sorted(visited, key=lambda n: (visited[n], -graph.degree(n), n))
    return ordered, walked


def _edge_view(graph: Graph, edge: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": edge["source"],
        "source_label": graph.nodes[edge["source"]]["label"],
        "target": edge["target"],
        "target_label": graph.nodes[edge["target"]]["label"],
        "relation": edge["relation"],
        "confidence": edge["confidence"],
        "confidence_score": edge["confidence_score"],
    }


def _confidence_rank(edge: dict[str, Any]) -> int:
    return CONFIDENCES.index(edge["confidence"]) if edge["confidence"] in CONFIDENCES else len(CONFIDENCES)


def _read_text(path: Path, limit: int) -> str:
    if path.stat().st_size > limit:
        raise _fail(413, "too_large", "File is too large.")
    return path.read_text(encoding="utf-8", errors="replace")


# ─── report parsing ─────────────────────────────────────────────────
def _int(text: str) -> int:
    return int(text.replace(",", ""))


def _report_summary(content: str) -> dict[str, Any]:
    title = _REPORT_TITLE.search(content)
    counts = _COUNTS_LINE.search(content)
    corpus = _CORPUS_LINE.search(content)
    return {
        "title": title.group(1) if title else "",
        "sections": [m.group(1) for m in _REPORT_SECTION.finditer(content)],
        "files": _int(corpus.group(1)) if corpus else None,
        "words": _int(corpus.group(2)) if corpus else None,
        "nodes": _int(counts.group(1)) if counts else None,
        "edges": _int(counts.group(2)) if counts else None,
        "communities": _int(counts.group(3)) if counts and counts.group(3) else None,
        "god_nodes": [{"label": m.group(1), "degree": int(m.group(2))} for m in _REPORT_GOD.finditer(content)],
    }


# ─── routes ─────────────────────────────────────────────────────────
@router.get("/graphs")
def graphs() -> dict[str, Any]:
    found = _discover()
    return {"count": len(found), "graphs": [_public(g) for g in found], "roots": [str(r) for r in _roots()]}


@router.get("/status")
def status(graph: Optional[str] = Query(None, max_length=MAX_PATH_LEN)) -> dict[str, Any]:
    available = _discover()
    if graph is None and not available:
        return {"ok": True, "available": 0, "active": None, "nodes": 0, "edges": 0, "communities": 0, "god_nodes": 0}
    directory = _graph_dir(graph)
    loaded = _load(directory)
    root = next((r for r in _roots() if directory.is_relative_to(r)), directory.parent)
    return {
        "ok": True,
        "available": len(available),
        "active": _public(_describe(directory, root)),
        "nodes": len(loaded.nodes),
        "edges": len(loaded.edges),
        "communities": len(loaded.communities),
        "god_nodes": len(loaded.god_nodes()),
        "hyperedges": loaded.hyperedges,
        "confidence": loaded.confidence_counts(),
        "built_at_commit": loaded.built_at_commit,
    }


@router.get("/data")
def data(
    graph: Optional[str] = Query(None, max_length=MAX_PATH_LEN),
    limit: int = Query(DEFAULT_DATA_LIMIT, ge=1, le=MAX_DATA_LIMIT),
    community: Optional[int] = Query(None, ge=0),
    q: Optional[str] = Query(None, max_length=MAX_LABEL_LEN),
) -> dict[str, Any]:
    loaded = _active(graph)
    pool = list(loaded.nodes)
    if community is not None:
        pool = [n for n in pool if _community_id(loaded.nodes[n]) == community]
    if q is not None and q.strip():
        needle = _normalize(_clean_text(q, "filter"))
        pool = [n for n in pool if needle in _normalize(loaded.nodes[n]["label"])]
    pool.sort(key=lambda n: (-loaded.degree(n), n))
    kept = pool[:limit]
    keep = set(kept)
    links = [
        {k: e[k] for k in ("source", "target", "relation", "confidence", "confidence_score")}
        for e in loaded.edges
        if e["source"] in keep and e["target"] in keep
    ]
    return {
        "nodes": [loaded.brief(n) for n in kept],
        "links": links,
        "communities": list(loaded.communities.values()),
        "god_nodes": loaded.god_nodes(),
        "total_nodes": len(loaded.nodes),
        "total_links": len(loaded.edges),
        "matched_nodes": len(pool),
        "truncated": len(pool) > limit,
    }


@router.get("/report")
def report(graph: Optional[str] = Query(None, max_length=MAX_PATH_LEN)) -> dict[str, Any]:
    path = _graph_dir(graph) / REPORT_FILE
    if not path.is_file():
        raise _fail(404, "no_report", "This graph has no GRAPH_REPORT.md.")
    content = _read_text(path, MAX_REPORT_BYTES)
    return {"content": content, "summary": _report_summary(content), "modified": _iso(path.stat().st_mtime)}


@router.get("/html")
def html(graph: Optional[str] = Query(None, max_length=MAX_PATH_LEN), format: Literal["html", "json"] = "html"):
    path = _graph_dir(graph) / HTML_FILE
    if not path.is_file():
        raise _fail(404, "no_html", "This graph has no graph.html.")
    content = f'<meta http-equiv="Content-Security-Policy" content="{HTML_CSP}">' + _read_text(path, MAX_HTML_BYTES)
    if format == "json":
        return {"content": content, "bytes": len(content.encode("utf-8"))}
    return HTMLResponse(
        content,
        headers={
            "Content-Security-Policy": HTML_CSP + "; sandbox allow-scripts",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        },
    )


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., max_length=MAX_QUERY_LEN)
    graph_path: Optional[str] = Field(None, max_length=MAX_PATH_LEN)
    mode: Literal["bfs", "dfs"] = "bfs"
    depth: int = Field(2, ge=1, le=6)


def _render_answer(graph: Graph, nodes: list[str], edges: list[dict[str, Any]], seeds: list[str]) -> str:
    lines = []
    for nid in nodes:
        info = graph.brief(nid)
        facts = []
        if info["source_file"]:
            facts.append(f"src={info['source_file']}{' ' + info['source_location'] if info['source_location'] else ''}")
        if info["community"] is not None:
            facts.append(f"community={info['community']}")
        lines.append(f"{'SEED' if nid in seeds else 'NODE'} {info['label']}" + (f" [{', '.join(facts)}]" if facts else ""))
    for edge in edges:
        view = _edge_view(graph, edge)
        lines.append(f"EDGE {view['source_label']} --{view['relation']} [{view['confidence']}]--> {view['target_label']}")
    return "\n".join(lines)


@router.post("/query")
def query(body: QueryRequest) -> dict[str, Any]:
    question = _clean_text(body.question, "question", MAX_QUERY_LEN)
    terms = [t for t in dict.fromkeys(_tokens(question)) if t not in STOPWORDS and len(t) > 1]
    if not terms:
        raise _fail(400, "bad_query", "Question has no searchable terms.")
    loaded = _active(body.graph_path)
    seeds = [nid for _, nid in _score_nodes(loaded, terms)[:QUERY_SEEDS]]
    base = {"question": question, "mode": body.mode, "depth": body.depth, "terms": terms}
    if not seeds:
        return {**base, "seeds": [], "nodes": [], "edges": [], "truncated": False, "answer": "No matching nodes found."}
    ordered, walked = _traverse(loaded, seeds, body.depth, body.mode)
    nodes = ordered[:QUERY_MAX_NODES]
    keep = set(nodes)
    picked: list[dict[str, Any]] = []
    seen_pairs: set[frozenset] = set()
    for a, b in walked:
        pair = frozenset((a, b))
        if pair not in seen_pairs and a in keep and b in keep:
            seen_pairs.add(pair)
            picked.append(min(loaded.adj[a][b], key=_confidence_rank))
    truncated = len(ordered) > QUERY_MAX_NODES or len(picked) > QUERY_MAX_EDGES
    picked = picked[:QUERY_MAX_EDGES]
    return {
        **base,
        "seeds": seeds,
        "nodes": [loaded.brief(n) for n in nodes],
        "edges": [_edge_view(loaded, e) for e in picked],
        "truncated": truncated,
        "answer": _render_answer(loaded, nodes, picked, seeds),
    }


@router.get("/explain")
def explain(
    node: str = Query(..., max_length=MAX_LABEL_LEN),
    graph: Optional[str] = Query(None, max_length=MAX_PATH_LEN),
) -> dict[str, Any]:
    loaded = _active(graph)
    nid, others = _resolve_node(loaded, node, "node")
    neighbors = []
    for neigh in sorted(loaded.adj[nid], key=lambda n: (-loaded.degree(n), n))[:MAX_NEIGHBORS]:
        for edge in loaded.adj[nid][neigh]:
            neighbors.append(
                {
                    **loaded.brief(neigh),
                    "relation": edge["relation"],
                    "direction": "out" if edge["source"] == nid else "in",
                    "confidence": edge["confidence"],
                    "confidence_score": edge["confidence_score"],
                }
            )
    grouped = {name.lower(): [n for n in neighbors if n["confidence"] == name] for name in CONFIDENCES}
    attributes = {
        k: v
        for k, v in loaded.nodes[nid].items()
        if isinstance(v, (str, int, float, bool)) and k not in ("norm_label", "id")
    }
    return {
        "node": loaded.brief(nid),
        "attributes": attributes,
        "neighbors": neighbors,
        **grouped,
        "counts": {k: len(v) for k, v in grouped.items()},
        "other_matches": [loaded.brief(n) for n in others],
    }


@router.get("/path")
def path(
    source: str = Query(..., max_length=MAX_LABEL_LEN),
    target: str = Query(..., max_length=MAX_LABEL_LEN),
    graph: Optional[str] = Query(None, max_length=MAX_PATH_LEN),
) -> dict[str, Any]:
    loaded = _active(graph)
    start, _ = _resolve_node(loaded, source, "source")
    goal, _ = _resolve_node(loaded, target, "target")
    parents: dict[str, Optional[str]] = {start: None}
    queue = deque([start])
    while queue and goal not in parents:
        current = queue.popleft()
        for neigh in sorted(loaded.adj[current]):
            if neigh not in parents:
                parents[neigh] = current
                queue.append(neigh)
    if goal not in parents:
        raise _fail(404, "no_path", "No path connects these nodes.")
    chain = [goal]
    while parents[chain[-1]] is not None:
        chain.append(parents[chain[-1]])
    chain.reverse()
    hops = [_edge_view(loaded, min(loaded.adj[a][b], key=_confidence_rank)) for a, b in zip(chain, chain[1:])]
    return {
        "source": loaded.brief(start),
        "target": loaded.brief(goal),
        "length": len(hops),
        "path": [loaded.brief(n) for n in chain],
        "hops": hops,
    }
