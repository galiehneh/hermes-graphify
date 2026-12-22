/**
 * Graphify Browser — Hermes dashboard plugin (read-only).
 * Overview and report, interactive community-coloured graph, query / explain / shortest path.
 * All data comes from /api/plugins/graphify-browser/*; no external assets, no innerHTML: every string reaches the
 * DOM as a React text child and the markdown renderer builds elements instead of HTML.
 */
(function () {
  "use strict";

  const registry = window.__HERMES_PLUGINS__;
  const sdk = window.__HERMES_PLUGIN_SDK__;
  if (!registry || !registry.register || !sdk) return;

  const { React, fetchJSON } = sdk;
  const { useState, useEffect, useRef, useMemo, useCallback } = React;
  const h = React.createElement;

  const BASE = "/api/plugins/graphify-browser";
  const GRAPH_W = 1000;
  const GRAPH_H = 640;
  const LAYOUT_BUDGET = 3e7;
  const LABELLED_NODES = 25;
  const SAFE_URL = /^(https?:|mailto:)/i;
  const LIMITS = [200, 400, 800, 2000];
  const DEFAULT_LIMIT = 400;
  const TABS = [["overview", "Overview / Report"], ["graph", "Interactive Graph"], ["query", "Query & Traverse"]];
  const CONFIDENCE_DASH = { EXTRACTED: "", INFERRED: "6 4", AMBIGUOUS: "2 4" };
  // Margin around the layout so labels of edge nodes are not clipped.
  const HOME_VIEW = { x: -GRAPH_W * 0.09, y: -GRAPH_H * 0.09, w: GRAPH_W * 1.18, h: GRAPH_H * 1.18 };

  // ─── API helpers ──────────────────────────────────────────────────
  function get(path, params) {
    const clean = {};
    Object.keys(params || {}).forEach((k) => { if (params[k] !== undefined && params[k] !== "") clean[k] = params[k]; });
    const q = Object.keys(clean).length ? "?" + new URLSearchParams(clean).toString() : "";
    return fetchJSON(BASE + path + q);
  }
  function post(path, body) {
    return fetchJSON(BASE + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }
  function errMsg(e) {
    const m = String((e && e.message) || e);
    const i = m.indexOf("{");
    if (i >= 0) {
      try {
        const d = JSON.parse(m.slice(i)).detail;
        if (d && d.message) return d.message;
        if (Array.isArray(d)) return d.map((x) => x.msg).join("; ");
        if (typeof d === "string") return d;
      } catch (_) { /* fall through to the raw message */ }
    }
    return m;
  }
  function useLoad(fn, deps) {
    const [state, setState] = useState({ data: null, error: null, loading: !!fn });
    useEffect(() => {
      if (!fn) { setState({ data: null, error: null, loading: false }); return undefined; }
      let live = true;
      setState({ data: null, error: null, loading: true });
      fn().then(
        (data) => { if (live) setState({ data, error: null, loading: false }); },
        (e) => { if (live) setState({ data: null, error: errMsg(e), loading: false }); },
      );
      return () => { live = false; };
    }, deps); // eslint-disable-line react-hooks/exhaustive-deps
    return state;
  }

  // ─── pure helpers ─────────────────────────────────────────────────
  const fmt = (n) => (typeof n === "number" ? n.toLocaleString() : "—");
  function communityColor(cid) {
    return cid === null || cid === undefined ? "hsl(215 12% 55%)" : "hsl(" + ((cid * 47) % 360) + " 65% 60%)";
  }
  const communityKey = (n) => (n.community === null ? "none" : n.community);
  function nodeRadius(degree) { return Math.min(4 + Math.sqrt(degree || 0) * 1.6, 16); }

  function rng(seed) {
    let a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  /** Fruchterman–Reingold layout seeded around one anchor per community. Returns {id: {x, y}}. */
  function layout(nodes, links, width, height) {
    const n = nodes.length;
    const rand = rng(7);
    const index = new Map(nodes.map((nd, i) => [nd.id, i]));
    const groups = Array.from(new Set(nodes.map((nd) => nd.community)));
    const ring = groups.length > 1 ? Math.min(width, height) * 0.28 : 0;
    const anchor = new Map(groups.map((g, i) => {
      const a = (2 * Math.PI * i) / groups.length;
      return [g, { x: width / 2 + Math.cos(a) * ring, y: height / 2 + Math.sin(a) * ring }];
    }));
    const pts = nodes.map((nd) => {
      const c = anchor.get(nd.community);
      return { x: c.x + (rand() - 0.5) * 80, y: c.y + (rand() - 0.5) * 80, dx: 0, dy: 0, c };
    });
    const edges = links.map((l) => [index.get(l.source), index.get(l.target)])
      .filter((e) => e[0] !== undefined && e[1] !== undefined && e[0] !== e[1]);
    const iterations = Math.max(60, Math.min(300, Math.floor(LAYOUT_BUDGET / (n * n + 1))));
    const k = Math.sqrt((width * height) / Math.max(n, 1)) * 0.6;
    let temp = width / 8;
    for (let it = 0; it < iterations; it++) {
      for (let i = 0; i < n; i++) { pts[i].dx = 0; pts[i].dy = 0; }
      for (let i = 0; i < n; i++) {
        for (let j = i + 1; j < n; j++) {
          const dx = pts[i].x - pts[j].x;
          const dy = pts[i].y - pts[j].y;
          const f = (k * k) / (dx * dx + dy * dy + 0.01);
          pts[i].dx += dx * f; pts[i].dy += dy * f;
          pts[j].dx -= dx * f; pts[j].dy -= dy * f;
        }
      }
      edges.forEach(([a, b]) => {
        const dx = pts[a].x - pts[b].x;
        const dy = pts[a].y - pts[b].y;
        const f = Math.sqrt(dx * dx + dy * dy) / k;
        pts[a].dx -= dx * f; pts[a].dy -= dy * f;
        pts[b].dx += dx * f; pts[b].dy += dy * f;
      });
      pts.forEach((p) => {
        p.dx += (p.c.x - p.x) * 0.15;
        p.dy += (p.c.y - p.y) * 0.15;
        const d = Math.sqrt(p.dx * p.dx + p.dy * p.dy) || 1;
        const step = Math.min(d, temp);
        p.x = Math.min(Math.max(p.x + (p.dx / d) * step, 20), width - 20);
        p.y = Math.min(Math.max(p.y + (p.dy / d) * step, 20), height - 20);
      });
      temp *= 0.98;
    }
    const out = {};
    nodes.forEach((nd, i) => { out[nd.id] = { x: pts[i].x, y: pts[i].y }; });
    return out;
  }

  // ─── markdown (elements only, never HTML) ─────────────────────────
  const INLINE = /(`+)([^`]+?)\1|\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*|\[([^\]]+)\]\(([^)\s]+)\)/g;
  const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
  const BLOCK_START = /^(#{1,6}\s|\s*```|\s*>|\s*([-*+]|\d+[.)])\s)/;

  function inline(text, keyBase) {
    const out = [];
    let last = 0;
    let m;
    let i = 0;
    INLINE.lastIndex = 0;
    while ((m = INLINE.exec(text))) {
      if (m.index > last) out.push(text.slice(last, m.index));
      const key = keyBase + "-" + i++;
      if (m[2] !== undefined) out.push(h("code", { key }, m[2]));
      else if (m[3] !== undefined) out.push(h("strong", { key }, m[3]));
      else if (m[4] !== undefined) out.push(h("em", { key }, m[4]));
      else if (SAFE_URL.test(m[6])) out.push(h("a", { key, href: m[6], target: "_blank", rel: "noopener noreferrer" }, m[5]));
      else out.push(m[5]);
      last = INLINE.lastIndex;
    }
    if (last < text.length) out.push(text.slice(last));
    return out;
  }

  function Markdown({ text }) {
    const lines = String(text || "").split("\n");
    const blocks = [];
    let i = 0;
    let k = 0;
    while (i < lines.length) {
      const line = lines[i];
      const key = "b" + k++;
      if (!line.trim()) { i++; continue; }
      if (/^\s*```/.test(line)) {
        const body = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) body.push(lines[i++]);
        i++;
        blocks.push(h("pre", { key, className: "gfy-pre" }, body.join("\n")));
        continue;
      }
      const heading = /^(#{1,6})\s+(.*)$/.exec(line);
      if (heading) {
        blocks.push(h("h" + Math.min(heading[1].length + 1, 6), { key, className: "gfy-md-h" }, inline(heading[2], key)));
        i++;
        continue;
      }
      if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) { blocks.push(h("hr", { key })); i++; continue; }
      if (/^\s*>/.test(line)) {
        const body = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ""));
        blocks.push(h("blockquote", { key }, inline(body.join(" "), key)));
        continue;
      }
      const first = LIST_ITEM.exec(line);
      if (first) {
        const ordered = /\d/.test(first[2]);
        const items = [];
        while (i < lines.length) {
          const cur = LIST_ITEM.exec(lines[i]);
          if (cur && /\d/.test(cur[2]) === ordered) { items.push(cur[3]); i++; }
          else if (items.length && /^\s{2,}\S/.test(lines[i])) { items[items.length - 1] += " " + lines[i].trim(); i++; }
          else break;
        }
        blocks.push(h(ordered ? "ol" : "ul", { key }, items.map((t, n) => h("li", { key: key + "-" + n }, inline(t, key + "-" + n)))));
        continue;
      }
      const para = [];
      while (i < lines.length && lines[i].trim() && !BLOCK_START.test(lines[i])) para.push(lines[i++].trim());
      if (!para.length) para.push(lines[i++].trim());
      blocks.push(h("p", { key }, inline(para.join(" "), key)));
    }
    return h("div", { className: "gfy-md" }, blocks);
  }

  // ─── styles (scoped by .gfy) ──────────────────────────────────────
  const CSS = `
.gfy{--s:rgba(255,255,255,.04);--b:rgba(255,255,255,.1);--t:#e5e5e5;--d:rgba(255,255,255,.5);--a:#60a5fa;--ok:#a8e619;--bad:#ff4d6d;--warn:#f59e0b;
  color:var(--t);font-size:13px;display:flex;flex-direction:column;gap:12px;min-width:0}
.gfy *{box-sizing:border-box}
.gfy-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.gfy-head h2{margin:0;font-size:18px;font-weight:700}
.gfy button,.gfy select,.gfy input{font:inherit;color:var(--t);background:var(--s);border:1px solid var(--b);border-radius:6px;padding:6px 10px;min-height:34px}
.gfy select{max-width:340px;min-width:0}
.gfy input{min-width:0;flex:1}
.gfy button{cursor:pointer}
.gfy button:disabled{opacity:.5;cursor:default}
.gfy button.on{background:rgba(96,165,250,.18);border-color:var(--a);color:var(--a)}
.gfy :focus-visible{outline:2px solid var(--a);outline-offset:1px}
.gfy-badges{display:flex;gap:6px;flex-wrap:wrap}
.gfy-badge{border:1px solid var(--b);border-radius:999px;padding:2px 10px;font-size:12px;background:var(--s)}
.gfy-badge b{color:var(--a);margin-left:4px}
.gfy-tabs{display:flex;gap:6px;flex-wrap:wrap;border-bottom:1px solid var(--b);padding-bottom:8px}
.gfy-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:8px}
.gfy-card{background:var(--s);border:1px solid var(--b);border-radius:8px;padding:10px 12px;min-width:0}
.gfy-card .k{font-size:10px;text-transform:uppercase;letter-spacing:.06em;color:var(--d)}
.gfy-card .v{font-size:20px;font-weight:700;margin-top:2px;overflow-wrap:anywhere}
.gfy-card .sub{font-size:11px;color:var(--d);margin-top:2px;overflow-wrap:anywhere}
.gfy-pane{background:var(--s);border:1px solid var(--b);border-radius:8px;padding:12px;min-width:0}
.gfy-pane h3{margin:0 0 8px;font-size:14px}
.gfy-col{display:flex;flex-direction:column;gap:12px;min-width:0}
.gfy-split{display:grid;grid-template-columns:minmax(0,1fr) 320px;gap:12px}
@media(max-width:900px){.gfy-split{grid-template-columns:minmax(0,1fr)}}
.gfy-row{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.gfy-muted{color:var(--d)}.gfy-err{color:var(--bad);padding:6px 0;overflow-wrap:anywhere}
.gfy-list{display:flex;flex-direction:column;gap:2px;max-height:360px;overflow:auto}
.gfy-item{display:flex;gap:8px;align-items:center;text-align:left;border:0;border-radius:4px;background:none;padding:4px 6px;min-height:0;width:100%}
.gfy-item:hover{background:rgba(255,255,255,.07)}
.gfy-item .n{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.gfy-item .m{color:var(--d);font-size:11px;white-space:nowrap}
.gfy-dot{width:10px;height:10px;border-radius:50%;flex:none;display:inline-block}
.gfy-tag{font-size:10px;border:1px solid var(--b);border-radius:4px;padding:0 5px;color:var(--d)}
.gfy-tag.EXTRACTED{color:var(--ok)}.gfy-tag.INFERRED{color:var(--warn)}.gfy-tag.AMBIGUOUS{color:var(--bad)}
.gfy-graphbox{background:#0b0f14;border:1px solid var(--b);border-radius:8px;overflow:hidden;position:relative}
.gfy-graphbox svg{display:block;width:100%;height:auto;max-height:70vh;touch-action:none;cursor:grab}
.gfy-graphbox iframe{display:block;width:100%;height:70vh;border:0;background:#fff}
.gfy-zoom{position:absolute;right:8px;top:8px;display:flex;flex-direction:column;gap:4px}
.gfy-zoom button{min-height:28px;min-width:28px;padding:0}
.gfy-node{cursor:pointer}
.gfy-pre{background:rgba(0,0,0,.35);border:1px solid var(--b);border-radius:6px;padding:10px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0;max-height:420px;font-size:12px}
.gfy-md{line-height:1.55;overflow-wrap:anywhere}
.gfy-md-h{margin:14px 0 6px}
.gfy-md code{background:rgba(255,255,255,.08);border-radius:3px;padding:0 4px}
.gfy-md a{color:var(--a)}
.gfy-md blockquote{margin:6px 0;padding-left:10px;border-left:3px solid var(--b);color:var(--d)}
.gfy-md ul,.gfy-md ol{padding-left:22px}
.gfy-kv{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;margin:0 0 8px;font-size:12px}
.gfy-kv dt{color:var(--d)}.gfy-kv dd{margin:0;overflow-wrap:anywhere}
.gfy-hop{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:3px 0}
`;

  // ─── small views ──────────────────────────────────────────────────
  function Status({ state }) {
    if (state.error) return h("div", { className: "gfy-err", role: "alert" }, state.error);
    if (state.loading) return h("div", { className: "gfy-muted" }, "Loading…");
    return null;
  }

  function Dot({ cid }) { return h("span", { className: "gfy-dot", style: { background: communityColor(cid) }, "aria-hidden": "true" }); }
  function Conf({ value }) { return h("span", { className: "gfy-tag " + value }, value); }

  function Card({ k, v, sub }) {
    return h("div", { className: "gfy-card" }, h("div", { className: "k" }, k), h("div", { className: "v" }, v),
      sub ? h("div", { className: "sub" }, sub) : null);
  }

  function NeighborList({ title, items, onPick }) {
    return h("div", { style: { marginTop: 8 } },
      h("div", { className: "gfy-muted" }, title + " (" + items.length + ")"),
      items.length ? h("div", { className: "gfy-list" }, items.map((it, i) =>
        h("button", { key: it.id + i, className: "gfy-item", onClick: () => onPick(it.id), title: it.source_file || it.id },
          h(Dot, { cid: it.community }), h("span", { className: "n" }, it.label),
          h("span", { className: "m" }, (it.direction === "out" ? "→ " : "← ") + it.relation)))) : null);
  }

  // ─── overview ─────────────────────────────────────────────────────
  function Overview({ status, graph, onExplain }) {
    const report = useLoad(() => get("/report", { graph }), [graph, status.nodes]);
    const data = useLoad(() => get("/data", { graph, limit: 1 }), [graph, status.nodes]);
    const conf = status.confidence || {};
    const summary = report.data ? report.data.summary : null;
    return h("div", { className: "gfy-col" },
      h("div", { className: "gfy-cards" },
        h(Card, { k: "Nodes", v: fmt(status.nodes) }),
        h(Card, { k: "Edges", v: fmt(status.edges),
          sub: fmt(conf.EXTRACTED) + " extracted · " + fmt(conf.INFERRED) + " inferred · " + fmt(conf.AMBIGUOUS) + " ambiguous" }),
        h(Card, { k: "Communities", v: fmt(status.communities) }),
        h(Card, { k: "God nodes", v: fmt(status.god_nodes) }),
        h(Card, { k: "Hyperedges", v: fmt(status.hyperedges) }),
        summary && summary.files !== null ? h(Card, { k: "Corpus", v: fmt(summary.files) + " files", sub: "~" + fmt(summary.words) + " words" }) : null,
        status.built_at_commit ? h(Card, { k: "Built at commit", v: status.built_at_commit.slice(0, 8) }) : null,
        status.active ? h(Card, { k: "Updated", v: status.active.modified.slice(0, 10), sub: status.active.name }) : null),
      h("div", { className: "gfy-split" },
        h("div", { className: "gfy-pane" }, h("h3", null, "Report"),
          report.error ? h("div", { className: "gfy-muted" }, "No GRAPH_REPORT.md for this graph.") : h(Status, { state: report }),
          report.data ? h(Markdown, { text: report.data.content }) : null),
        h("div", { className: "gfy-col" },
          h("div", { className: "gfy-pane" }, h("h3", null, "God nodes"),
            h(Status, { state: data }),
            data.data ? h("div", { className: "gfy-list" }, data.data.god_nodes.map((g) =>
              h("button", { key: g.id, className: "gfy-item", onClick: () => onExplain(g.id) },
                h("span", { className: "n" }, g.label), h("span", { className: "m" }, g.degree + " links")))) : null),
          h("div", { className: "gfy-pane" }, h("h3", null, "Communities"),
            data.data ? h("div", { className: "gfy-list" }, data.data.communities.map((c) =>
              h("div", { key: c.id, className: "gfy-item" }, h(Dot, { cid: c.id }), h("span", { className: "n" }, c.name),
                h("span", { className: "m" }, c.size + " nodes")))) : null))));
  }

  // ─── interactive graph ────────────────────────────────────────────
  function GraphCanvas({ nodes, links, selected, match, onSelect }) {
    const svgRef = useRef(null);
    const dragRef = useRef(null);
    const [view, setView] = useState(HOME_VIEW);
    const [hover, setHover] = useState(null);
    const pos = useMemo(() => layout(nodes, links, GRAPH_W, GRAPH_H), [nodes, links]);

    const zoom = useCallback((factor, fx, fy) => {
      setView((v) => {
        const w = Math.min(Math.max(v.w * factor, GRAPH_W / 12), GRAPH_W * 2);
        const hh = (w * GRAPH_H) / GRAPH_W;
        return { x: v.x + (v.w - w) * fx, y: v.y + (v.h - hh) * fy, w, h: hh };
      });
    }, []);

    useEffect(() => {
      const el = svgRef.current;
      if (!el) return undefined;
      const onWheel = (e) => {
        e.preventDefault();
        const r = el.getBoundingClientRect();
        zoom(e.deltaY > 0 ? 1.15 : 1 / 1.15, (e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height);
      };
      el.addEventListener("wheel", onWheel, { passive: false });
      return () => el.removeEventListener("wheel", onWheel);
    }, [zoom]);

    const onDown = (e) => {
      if (e.target.getAttribute("data-bg") !== "1") return;
      e.currentTarget.setPointerCapture(e.pointerId);
      dragRef.current = { px: e.clientX, py: e.clientY, view };
    };
    const onMove = (e) => {
      const d = dragRef.current;
      if (!d) return;
      const r = svgRef.current.getBoundingClientRect();
      setView({ ...d.view, x: d.view.x - ((e.clientX - d.px) / r.width) * d.view.w, y: d.view.y - ((e.clientY - d.py) / r.height) * d.view.h });
    };
    const onUp = () => { dragRef.current = null; };

    const focus = hover || selected;
    const near = useMemo(() => {
      const set = new Set();
      if (focus) {
        set.add(focus);
        links.forEach((l) => { if (l.source === focus) set.add(l.target); if (l.target === focus) set.add(l.source); });
      }
      return set;
    }, [focus, links]);
    const top = useMemo(() => new Set(nodes.slice().sort((a, b) => b.degree - a.degree).slice(0, LABELLED_NODES).map((n) => n.id)), [nodes]);
    const dim = (n) => (focus && !near.has(n.id)) || (match && !match.has(n.id));

    return h("div", { className: "gfy-graphbox" },
      h("svg", {
        ref: svgRef, viewBox: view.x + " " + view.y + " " + view.w + " " + view.h, role: "group",
        "aria-label": "Knowledge graph, " + nodes.length + " nodes", onPointerDown: onDown, onPointerMove: onMove, onPointerUp: onUp, onPointerCancel: onUp,
      },
      h("rect", { "data-bg": "1", x: -GRAPH_W, y: -GRAPH_H, width: GRAPH_W * 3, height: GRAPH_H * 3, fill: "transparent" }),
      links.map((l, i) => {
        const a = pos[l.source];
        const b = pos[l.target];
        if (!a || !b) return null;
        const on = focus && (l.source === focus || l.target === focus);
        return h("line", {
          key: i, x1: a.x, y1: a.y, x2: b.x, y2: b.y, stroke: on ? "#fff" : "#94a3b8", strokeWidth: on ? 1.6 : 1,
          strokeDasharray: CONFIDENCE_DASH[l.confidence] || "", strokeOpacity: on ? 0.9 : focus || match ? 0.07 : 0.3,
        });
      }),
      nodes.map((n) => {
        const p = pos[n.id];
        const active = n.id === selected;
        const labelled = active || n.id === hover || top.has(n.id) || (match && match.has(n.id) && match.size <= 12);
        return h("g", {
          key: n.id, className: "gfy-node", transform: "translate(" + p.x + "," + p.y + ")", tabIndex: 0, role: "button",
          "aria-label": n.label + ", " + (n.community_name || "no community") + ", " + n.degree + " links", opacity: dim(n) ? 0.18 : 1,
          onClick: () => onSelect(n.id), onPointerEnter: () => setHover(n.id), onPointerLeave: () => setHover(null),
          onFocus: () => setHover(n.id), onBlur: () => setHover(null),
          onKeyDown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(n.id); } },
        },
        h("title", null, n.label + " — " + (n.community_name || "no community") + ", " + n.degree + " links"),
        h("circle", { r: nodeRadius(n.degree), fill: communityColor(n.community), stroke: active ? "#fff" : "#0b0f14", strokeWidth: active ? 3 : 1.5 }),
        labelled ? h("text", { y: nodeRadius(n.degree) + 12, textAnchor: "middle", fontSize: 11, fill: "#e5e5e5", style: { pointerEvents: "none" } },
          n.label.length > 26 ? n.label.slice(0, 25) + "…" : n.label) : null);
      })),
      h("div", { className: "gfy-zoom" },
        h("button", { onClick: () => zoom(1 / 1.3, 0.5, 0.5), "aria-label": "Zoom in" }, "+"),
        h("button", { onClick: () => zoom(1.3, 0.5, 0.5), "aria-label": "Zoom out" }, "−"),
        h("button", { onClick: () => setView(HOME_VIEW), "aria-label": "Reset view" }, "⟲")));
  }

  function NodeDetail({ graph, nodeId, onSelect, onExplain }) {
    const detail = useLoad(nodeId ? () => get("/explain", { node: nodeId, graph }) : null, [nodeId, graph]);
    if (!nodeId) return h("div", { className: "gfy-muted" }, "Click a node to inspect it.");
    if (!detail.data) return h(Status, { state: detail });
    const d = detail.data;
    return h("div", null,
      h("h3", null, h(Dot, { cid: d.node.community }), " ", d.node.label),
      h("dl", { className: "gfy-kv" },
        h("dt", null, "community"), h("dd", null, d.node.community_name || "none"),
        h("dt", null, "source"), h("dd", null, d.node.source_file ? d.node.source_file + (d.node.source_location ? " " + d.node.source_location : "") : "—"),
        h("dt", null, "type"), h("dd", null, d.node.file_type || "—"),
        h("dt", null, "links"), h("dd", null, String(d.node.degree))),
      h("button", { onClick: () => onExplain(d.node.id) }, "Open in Query tab"),
      h(NeighborList, { title: "Extracted", items: d.extracted, onPick: onSelect }),
      h(NeighborList, { title: "Inferred", items: d.inferred, onPick: onSelect }),
      h(NeighborList, { title: "Ambiguous", items: d.ambiguous, onPick: onSelect }));
  }

  function GraphView({ graph, hasHtml, selected, setSelected, onExplain }) {
    const [limit, setLimit] = useState(DEFAULT_LIMIT);
    const [search, setSearch] = useState("");
    const [hidden, setHidden] = useState(() => new Set());
    const [embed, setEmbed] = useState(false);
    const data = useLoad(() => get("/data", { graph, limit }), [graph, limit]);
    const html = useLoad(embed ? () => get("/html", { graph, format: "json" }) : null, [embed, graph]);
    useEffect(() => { setHidden(new Set()); }, [graph]);
    const nodes = data.data ? data.data.nodes : null;
    const match = useMemo(() => {
      const q = search.trim().toLowerCase();
      if (!q || !nodes) return null;
      return new Set(nodes.filter((n) => n.label.toLowerCase().includes(q) || n.source_file.toLowerCase().includes(q)).map((n) => n.id));
    }, [search, nodes]);
    const toggle = (cid) => setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(cid)) next.delete(cid); else next.add(cid);
      return next;
    });
    const visibleNodes = useMemo(() => (nodes ? nodes.filter((n) => !hidden.has(communityKey(n))) : []), [nodes, hidden]);
    const visibleLinks = useMemo(() => {
      if (!data.data) return [];
      const ids = new Set(visibleNodes.map((n) => n.id));
      return data.data.links.filter((l) => ids.has(l.source) && ids.has(l.target));
    }, [data.data, visibleNodes]);

    return h("div", { className: "gfy-col" },
      h("div", { className: "gfy-row" },
        h("input", { type: "search", value: search, placeholder: "Filter nodes by name or file…", "aria-label": "Filter nodes", onChange: (e) => setSearch(e.target.value) }),
        h("select", { value: limit, "aria-label": "Maximum nodes", onChange: (e) => setLimit(Number(e.target.value)) },
          LIMITS.map((n) => h("option", { key: n, value: n }, "top " + n + " nodes"))),
        hasHtml ? h("button", { className: embed ? "on" : "", onClick: () => setEmbed(!embed) }, embed ? "Native graph" : "Graphify graph.html") : null),
      data.data ? h("div", { className: "gfy-muted" },
        "Showing " + fmt(data.data.nodes.length) + " of " + fmt(data.data.total_nodes) + " nodes" + (data.data.truncated ? " (most connected first)" : "") +
        (match ? " · " + match.size + " match" + (match.size === 1 ? "" : "es") : "") + (embed ? "." : ". Click a node to inspect it, wheel to zoom, drag the background to pan.")) : null,
      data.data ? h("div", { className: "gfy-row" }, data.data.communities.map((c) => h("button", {
        key: c.id, className: hidden.has(c.id) ? "" : "on", onClick: () => toggle(c.id), title: c.size + " nodes",
      }, h(Dot, { cid: c.id }), " ", c.name))) : null,
      h(Status, { state: data }),
      embed
        ? h("div", { className: "gfy-graphbox" },
          h(Status, { state: html }),
          html.data ? h("div", { className: "gfy-muted", style: { padding: 8 } },
            "Empty canvas? Graphify's graph.html loads its graph library from a CDN, which this sandbox blocks on purpose. Use the native graph instead.") : null,
          html.data ? h("iframe", { title: "Graphify graph.html", sandbox: "allow-scripts", srcDoc: html.data.content, referrerPolicy: "no-referrer" }) : null)
        : data.data ? h("div", { className: "gfy-split" },
          visibleNodes.length
            ? h(GraphCanvas, { nodes: visibleNodes, links: visibleLinks, selected, match, onSelect: setSelected })
            : h("div", { className: "gfy-pane gfy-muted" }, "No nodes to show."),
          h("div", { className: "gfy-pane", role: "region", "aria-label": "Node details" },
            h(NodeDetail, { graph, nodeId: selected, onSelect: setSelected, onExplain }))) : null);
  }

  // ─── query & traverse ─────────────────────────────────────────────
  function NodeList({ nodes, onPick }) {
    return h("div", { className: "gfy-list" }, nodes.map((n) =>
      h("button", { key: n.id, className: "gfy-item", onClick: () => onPick(n.id), title: n.source_file || n.id },
        h(Dot, { cid: n.community }), h("span", { className: "n" }, n.label), h("span", { className: "m" }, n.degree + " links"))));
  }

  function ExplainResult({ result, onPick }) {
    return h("div", null,
      h("h3", null, h(Dot, { cid: result.node.community }), " ", result.node.label),
      h("dl", { className: "gfy-kv" }, Object.keys(result.attributes).map((k) =>
        [h("dt", { key: k + "k" }, k), h("dd", { key: k + "v" }, String(result.attributes[k]))])),
      h(NeighborList, { title: "Extracted", items: result.extracted, onPick }),
      h(NeighborList, { title: "Inferred", items: result.inferred, onPick }),
      h(NeighborList, { title: "Ambiguous", items: result.ambiguous, onPick }),
      result.other_matches.length ? h("div", { style: { marginTop: 8 } }, h("div", { className: "gfy-muted" }, "Other matches"),
        h(NodeList, { nodes: result.other_matches, onPick })) : null);
  }

  function PathResult({ result, onPick }) {
    return h("div", null,
      h("h3", null, result.length + (result.length === 1 ? " hop" : " hops")),
      result.length === 0 ? h("div", { className: "gfy-muted" }, "Source and target are the same node.") : null,
      result.hops.map((hop, i) => h("div", { key: i, className: "gfy-hop" },
        h("button", { onClick: () => onPick(hop.source) }, hop.source_label),
        h("span", { className: "gfy-muted" }, "—" + hop.relation + "→"), h(Conf, { value: hop.confidence }),
        h("button", { onClick: () => onPick(hop.target) }, hop.target_label))));
  }

  function AskResult({ result, onPick }) {
    return h("div", null,
      h("div", { className: "gfy-muted" }, result.nodes.length + " nodes, " + result.edges.length + " edges · terms: " + result.terms.join(", ") +
        (result.truncated ? " · truncated" : "")),
      result.nodes.length ? h(NodeList, { nodes: result.nodes, onPick }) : null,
      h("pre", { className: "gfy-pre" }, result.answer));
  }

  function QueryView({ graph, focus }) {
    const [mode, setMode] = useState("ask");
    const [question, setQuestion] = useState("");
    const [traversal, setTraversal] = useState("bfs");
    const [depth, setDepth] = useState(2);
    const [node, setNode] = useState("");
    const [source, setSource] = useState("");
    const [target, setTarget] = useState("");
    const [out, setOut] = useState({ kind: null, data: null, error: null, loading: false });

    const run = useCallback((kind, call) => {
      setOut({ kind, data: null, error: null, loading: true });
      call().then((data) => setOut({ kind, data, error: null, loading: false }),
        (e) => setOut({ kind, data: null, error: errMsg(e), loading: false }));
    }, []);
    const explain = useCallback((id) => {
      setMode("explain");
      setNode(id);
      run("explain", () => get("/explain", { node: id, graph }));
    }, [graph, run]);
    useEffect(() => { if (focus) explain(focus.node); }, [focus]); // eslint-disable-line react-hooks/exhaustive-deps

    const submit = (e) => {
      e.preventDefault();
      if (mode === "ask") run("ask", () => post("/query", { question, graph_path: graph || null, mode: traversal, depth }));
      else if (mode === "explain") run("explain", () => get("/explain", { node, graph }));
      else run("path", () => get("/path", { source, target, graph }));
    };
    const ready = mode === "ask" ? question.trim() : mode === "explain" ? node.trim() : source.trim() && target.trim();
    const field = (value, set, placeholder, label) => h("input", {
      key: label, value, placeholder, "aria-label": label, maxLength: 300, onChange: (e) => set(e.target.value),
    });

    return h("div", { className: "gfy-pane gfy-col" },
      h("div", { className: "gfy-row", role: "tablist" }, [["ask", "Ask"], ["explain", "Explain"], ["path", "Shortest path"]].map(([id, label]) =>
        h("button", { key: id, role: "tab", "aria-selected": mode === id, className: mode === id ? "on" : "", onClick: () => setMode(id) }, label))),
      h("form", { className: "gfy-row", onSubmit: submit },
        mode === "ask" ? [field(question, setQuestion, "Ask the graph, e.g. how does authentication work?", "Question"),
          h("select", { key: "m", value: traversal, "aria-label": "Traversal", onChange: (e) => setTraversal(e.target.value) },
            h("option", { value: "bfs" }, "BFS (broad)"), h("option", { value: "dfs" }, "DFS (deep)")),
          h("select", { key: "d", value: depth, "aria-label": "Depth", onChange: (e) => setDepth(Number(e.target.value)) },
            [1, 2, 3, 4, 5, 6].map((n) => h("option", { key: n, value: n }, "depth " + n)))] : null,
        mode === "explain" ? field(node, setNode, "Node name or id", "Node") : null,
        mode === "path" ? [field(source, setSource, "From node", "Source node"), field(target, setTarget, "To node", "Target node")] : null,
        h("button", { type: "submit", disabled: !ready || out.loading }, mode === "ask" ? "Query" : mode === "explain" ? "Explain" : "Trace")),
      out.loading ? h("div", { className: "gfy-muted" }, "Working…") : null,
      out.error ? h("div", { className: "gfy-err", role: "alert" }, out.error) : null,
      out.data && out.kind === "ask" ? h(AskResult, { result: out.data, onPick: explain }) : null,
      out.data && out.kind === "explain" ? h(ExplainResult, { result: out.data, onPick: explain }) : null,
      out.data && out.kind === "path" ? h(PathResult, { result: out.data, onPick: explain }) : null);
  }

  // ─── root ─────────────────────────────────────────────────────────
  function EmptyState() {
    return h("div", { className: "gfy-pane" },
      h("h3", null, "No Graphify graph found"),
      h("p", { className: "gfy-muted" }, "Run /graphify <path> in a project to create a graphify-out/ directory, then point the GRAPHIFY_ROOT environment variable at a folder that contains it and restart the dashboard."));
  }

  function GraphifyPlugin() {
    const [tick, setTick] = useState(0);
    const [graph, setGraph] = useState("");
    const [tab, setTab] = useState("overview");
    const [selected, setSelected] = useState(null);
    const [focus, setFocus] = useState(null);
    const graphs = useLoad(() => get("/graphs"), [tick]);
    const status = useLoad(() => get("/status", { graph }), [tick, graph]);
    const s = status.data;
    const active = s && s.active ? s.active.id : graph;
    const list = graphs.data ? graphs.data.graphs : [];

    const choose = (id) => { setGraph(id); setSelected(null); setFocus(null); };
    const explain = useCallback((id) => { setFocus({ node: id, n: Date.now() }); setTab("query"); }, []);
    const badge = (k, v) => h("span", { className: "gfy-badge", key: k }, k, h("b", null, fmt(v)));

    let body = null;
    if (s && !s.active) body = h(EmptyState);
    else if (s && tab === "overview") body = h(Overview, { status: s, graph: active, onExplain: explain });
    else if (s && tab === "graph") body = h(GraphView, { graph: active, hasHtml: s.active.has_html, selected, setSelected, onExplain: explain });
    else if (s && tab === "query") body = h(QueryView, { graph: active, focus });

    return h("div", { className: "gfy" },
      h("style", null, CSS),
      h("div", { className: "gfy-head" },
        h("h2", null, "Graphify"), h("span", { className: "gfy-muted" }, "read-only"),
        h("select", { value: active || "", "aria-label": "Graph", disabled: !list.length, onChange: (e) => choose(e.target.value) },
          list.length ? list.map((g) => h("option", { key: g.id, value: g.id }, g.name)) : [h("option", { key: "none", value: "" }, "no graphs")]),
        s ? h("div", { className: "gfy-badges" }, badge("Nodes", s.nodes), badge("Edges", s.edges), badge("Communities", s.communities), badge("God nodes", s.god_nodes)) : null,
        h("button", { onClick: () => setTick((t) => t + 1) }, "↻ Refresh")),
      h(Status, { state: status }),
      s && s.active ? h("div", { className: "gfy-tabs", role: "tablist" }, TABS.map(([id, label]) =>
        h("button", { key: id, role: "tab", "aria-selected": tab === id, className: tab === id ? "on" : "", onClick: () => setTab(id) }, label))) : null,
      body);
  }

  registry.register("graphify-browser", GraphifyPlugin);
})();
