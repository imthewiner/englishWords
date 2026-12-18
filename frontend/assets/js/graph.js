/* ============================================================
   词源图谱 · 关系图谱
   Canvas 力导向布局 + 悬浮字源卡 + 节点检视器 + 关系增删改。
   只依赖 /api/graph/* 与 /api/admin/*，无构建步骤。
   ============================================================ */

(() => {
  "use strict";

  const API_BASE = (() => {
    const isFile = location.protocol === "file:";
    const samePort = location.port === "8000";
    return isFile || !samePort ? "http://127.0.0.1:8000" : "";
  })();

  const TYPE_ZH = { letter: "字母", root: "词根", prefix: "前缀", suffix: "后缀", word: "单词" };
  const TYPE_EN = { letter: "LETTER", root: "ROOT", prefix: "PREFIX", suffix: "SUFFIX", word: "WORD" };
  const REL_OPTIONS = [
    ["cognate", "同源词"],
    ["derived", "派生"],
    ["variant", "变体"],
    ["contrast", "对照"],
    ["related", "相关"],
    ["custom", "自定义"],
  ];
  const REL_ZH = Object.fromEntries(REL_OPTIONS);

  /* ---------------- 全屏 ---------------- */
  const FS_CLASS = "is-fullscreen";
  const ICON_FS_EXPAND = `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 9V4h5"/><path d="M20 15v5h-5"/><path d="M20 9V4h-5"/><path d="M4 15v5h5"/></svg>`;
  const ICON_FS_EXIT = `<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M9 4v5H4"/><path d="M15 20v-5h5"/><path d="M15 4v5h5"/><path d="M9 20v-5H4"/></svg>`;

  const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  const num = (n) => Number(n || 0).toLocaleString("zh-CN");

  /* ---------------- 颜色 ---------------- */
  let C = {};
  function readColors() {
    const cs = getComputedStyle(document.documentElement);
    const v = (name, fb) => (cs.getPropertyValue(name) || "").trim() || fb;
    C = {
      root: v("--root", "#d9b45a"),
      prefix: v("--prefix", "#c08b86"),
      suffix: v("--suffix", "#7fae9f"),
      letter: v("--faint", "#5f5b52"),
      word: v("--text", "#e9e3d5"),
      text: v("--text", "#e9e3d5"),
      muted: v("--muted", "#918c80"),
      gold: v("--gold", "#c8a75c"),
      gold2: v("--gold-2", "#e8cf93"),
      line: v("--line-strong", "rgba(200,167,92,.42)"),
      faint: v("--faint", "#5f5b52"),
      danger: v("--danger", "#c47a6a"),
    };
  }

  /* ---------------- 状态 ---------------- */
  const S = {
    mounted: false,
    rootEl: null,
    stage: null,
    canvas: null,
    ctx: null,
    dpr: 1,
    W: 0,
    H: 0,
    nodes: new Map(),
    edges: new Map(),
    nodeList: [],
    edgeList: [],
    centerKey: "",
    centerLabel: "",
    info: null,
    selected: null,
    selectedEdge: null,
    hood: null,
    hovered: null,
    view: { x: 0, y: 0, k: 1 },
    alpha: 0,
    raf: 0,
    pointers: new Map(),
    dragNode: null,
    pan: null,
    pinch: null,
    moved: false,
    detailCache: new Map(),
    detailSeq: 0,
    modalEl: null,
    ac: null,
    token: "",
    opts: { kind: "entry", id: "fer" },
    wordLimit: 26,
    themeObserver: null,
    lastTipKey: "",
  };

  try { S.token = localStorage.getItem("etym_admin_token") || ""; } catch {}

  /* ---------------- 小工具 ---------------- */
  function splitKey(key) {
    const i = String(key).indexOf(":");
    return i < 0 ? ["", key] : [key.slice(0, i), key.slice(i + 1)];
  }
  function nodeByKey(key) { return S.nodes.get(key); }
  function realPageHash(node) {
    if (node.kind === "word") return `#/word/${encodeURIComponent(node.form || node.label)}`;
    if (node.type === "letter") return `#/letter/${encodeURIComponent(node.id)}`;
    if (node.type === "root") return `#/root/${encodeURIComponent(node.id)}`;
    return `#/affix/${encodeURIComponent(node.id)}`;
  }
  function toast(msg) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("show"), 2800);
  }

  /* ---------------- 接口 ---------------- */
  async function apiGet(path) {
    const res = await fetch(API_BASE + path, { headers: { Accept: "application/json" } });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        if (j && j.detail) detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
      } catch {}
      throw new Error(detail);
    }
    return res.json();
  }

  async function adminSend(path, method, body, retried) {
    const headers = { Accept: "application/json" };
    if (body) headers["Content-Type"] = "application/json";
    if (S.token) headers["X-Admin-Token"] = S.token;
    const res = await fetch(API_BASE + path, {
      method,
      headers,
      body: body ? JSON.stringify(body) : undefined,
    });
    if (res.status === 401) {
      if (retried) throw new Error("访问令牌无效");
      const token = await askToken();
      if (!token) throw new Error("需要后台访问令牌");
      return adminSend(path, method, body, true);
    }
    let data = {};
    try { data = await res.json(); } catch {}
    if (!res.ok) {
      const detail = data && data.detail ? data.detail : `HTTP ${res.status}`;
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
  }

  function askToken() {
    return new Promise((resolve) => {
      const wrap = document.createElement("div");
      wrap.className = "graph-modal";
      wrap.style.zIndex = "120";
      wrap.innerHTML = `<div class="gm-card" role="dialog" aria-modal="true" style="width:min(460px,100%)">
        <div class="gm-head"><h3>后台访问令牌</h3><button type="button" data-close>×</button></div>
        <p class="gm-note">服务端设置了 ADMIN_TOKEN，写入操作需要带上访问令牌。令牌只保存在本机浏览器。</p>
        <div class="gm-field"><label>ADMIN_TOKEN</label><input id="gmToken" type="password" placeholder="粘贴令牌" autocomplete="off" /></div>
        <div class="gm-foot">
          <button type="button" class="btn ghost" data-close>取消</button>
          <button type="button" class="btn" id="gmTokenOk">保存并继续</button>
        </div></div>`;
      modalHost().appendChild(wrap);
      const done = (val) => {
        wrap.remove();
        resolve(val);
      };
      wrap.addEventListener("click", (ev) => { if (ev.target === wrap) done(""); });
      wrap.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => done("")));
      wrap.querySelector("#gmTokenOk").addEventListener("click", () => {
        const val = wrap.querySelector("#gmToken").value.trim();
        try { localStorage.setItem("etym_admin_token", val); } catch {}
        S.token = val;
        done(val);
      });
      wrap.querySelector("#gmToken").focus();
    });
  }

  /* ---------------- 挂载 / 卸载 ---------------- */

  function mount(container, opts) {
    unmount();
    readColors();
    S.mounted = true;
    S.opts = { kind: (opts && opts.kind) || "entry", id: (opts && opts.id) || "fer" };
    S.wordLimit = 26;
    S.nodes.clear();
    S.edges.clear();
    S.nodeList = [];
    S.edgeList = [];
    S.selected = null;
    S.selectedEdge = null;
    S.hovered = null;
    S.hood = null;
    S.detailCache.clear();
    S.alpha = 0;
    S.view = { x: 0, y: 0, k: 1 };
    S.rootEl = container;
    S.ac = new AbortController();

    container.innerHTML = `
      <div class="graph-shell">
        <div class="graph-head">
          <div>
            <div class="graph-kicker">Relation Graph · 关系图谱</div>
            <h1 class="graph-title" id="graphTitle">关系图谱</h1>
            <div class="graph-sub" id="graphSub"></div>
          </div>
          <div class="graph-head-actions">
            <a class="btn ghost" id="graphPageLink" href="#/" hidden>条目档案</a>
            <button class="btn ghost" id="graphNewEntry" type="button">＋ 词素</button>
            <button class="btn ghost" id="graphNewWord" type="button">＋ 单词</button>
          </div>
        </div>

        <div class="graph-tools">
          <div class="graph-search">
            <input id="graphSearch" type="search" placeholder="搜索单词 / 词根 / 词缀，回车设为焦点" autocomplete="off" />
            <div class="graph-suggest" id="graphSuggest" hidden></div>
          </div>
          <div class="graph-toolrow">
            <button class="tool-btn" id="graphFit" type="button">适配视图</button>
            <button class="tool-btn" id="graphRelayout" type="button">重新布局</button>
            <button class="tool-btn on" id="graphWordLabels" type="button">词标签</button>
            <label class="tool-btn" style="display:inline-flex;align-items:center;gap:6px;cursor:default">
              词数
              <select id="graphWordLimit" style="border:0;background:transparent;color:inherit;font:inherit;outline:0;letter-spacing:.04em">
                <option value="18">18</option>
                <option value="26" selected>26</option>
                <option value="48">48</option>
                <option value="80">80</option>
              </select>
            </label>
            <button class="tool-btn" id="graphHelp" type="button">操作说明</button>
          </div>
        </div>

        <div class="graph-stage">
          <div class="graph-canvas-wrap" id="graphWrap">
            <canvas id="graphCanvas"></canvas>
            <div class="graph-zoom">
              <button type="button" id="graphZoomIn" title="放大">＋</button>
              <button type="button" id="graphZoomOut" title="缩小">－</button>
              <button type="button" id="graphFull" title="全屏查看图谱与属性面板（Esc 退出）" aria-pressed="false" aria-label="全屏查看">${ICON_FS_EXPAND}</button>
            </div>
            <div class="graph-hint">拖动空白处平移 · 滚轮缩放 · 单击节点看详情 · 双击展开 · 右上角可全屏</div>
            <div class="graph-legend">
              <span><i style="background:var(--root)"></i>词根</span>
              <span><i style="background:var(--prefix)"></i>前缀</span>
              <span><i style="background:var(--suffix)"></i>后缀</span>
              <span><i class="sq" style="background:var(--muted)"></i>单词</span>
              <span><i class="ln" style="background:var(--gold)"></i>构词</span>
              <span><i class="ln" style="background:var(--suffix)"></i>同族/变体</span>
            </div>
            <div class="graph-tip" id="graphTip"></div>
          </div>
          <aside class="graph-panel" id="graphPanel"></aside>
        </div>
      </div>`;

    S.canvas = container.querySelector("#graphCanvas");
    S.ctx = S.canvas.getContext("2d");
    S.tipEl = container.querySelector("#graphTip");
    S.stage = container.querySelector(".graph-stage");
    sizeCanvas();
    bindToolbar(container);
    bindPointer();
    bindPanel(container);
    initSearch(container);

    const ro = new ResizeObserver(() => { sizeCanvas(); redraw(); });
    ro.observe(container.querySelector("#graphWrap"));
    S.rootEl._ro = ro;

    if (document.documentElement.dataset.theme) {
      S.themeObserver = new MutationObserver(() => { readColors(); redraw(); });
      S.themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    }

    loadCenter(S.opts.kind, S.opts.id, { reset: true });
  }

  function unmount() {
    S.mounted = false;
    if (document.fullscreenElement) { try { document.exitFullscreen(); } catch {} }
    document.documentElement.classList.remove("graph-fs-lock");
    if (document.body) document.body.classList.remove("graph-fs-lock");
    if (S.stage) {
      try { if (S.stage.matches(":popover-open")) S.stage.hidePopover(); } catch {}
      S.stage.removeAttribute("popover");
      S.stage.classList.remove(FS_CLASS);
    }
    if (S.rootEl) S.rootEl.querySelectorAll(`.${FS_CLASS}`).forEach((el) => el.classList.remove(FS_CLASS));
    if (S.raf) cancelAnimationFrame(S.raf);
    S.raf = 0;
    if (S.ac) { try { S.ac.abort(); } catch {} S.ac = null; }
    if (S.themeObserver) { S.themeObserver.disconnect(); S.themeObserver = null; }
    if (S.rootEl && S.rootEl._ro) { S.rootEl._ro.disconnect(); S.rootEl._ro = null; }
    document.querySelectorAll(".graph-modal").forEach((el) => el.remove());
    S.modalEl = null;
    S.nodes.clear();
    S.edges.clear();
    S.nodeList = [];
    S.edgeList = [];
    S.canvas = null;
    S.ctx = null;
    S.tipEl = null;
    S.stage = null;
    S.rootEl = null;
  }

  function sizeCanvas() {
    if (!S.canvas) return;
    const rect = S.canvas.parentElement.getBoundingClientRect();
    S.dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(120, rect.width);
    const h = Math.max(120, rect.height);
    // 画布尺寸变化（窗宽变化、进出全屏）时，让画面中心的那个世界坐标保持不动
    if (S.W && S.H) {
      S.view.x += (w - S.W) / 2;
      S.view.y += (h - S.H) / 2;
    }
    S.W = w;
    S.H = h;
    S.canvas.width = Math.round(S.W * S.dpr);
    S.canvas.height = Math.round(S.H * S.dpr);
  }

  /* ---------------- 数据 ---------------- */

  function radiusFor(n) {
    if (n.kind === "word") return 5.4 + Math.min(n.degree || 0, 8) * 0.55;
    if (n.type === "root") return 8 + Math.min(n.family || 0, 160) / 160 * 9;
    if (n.type === "prefix" || n.type === "suffix") return 7 + Math.min(n.family || 0, 200) / 200 * 5;
    return 7;
  }

  function makeNode(raw, pos) {
    return Object.assign({}, raw, {
      x: pos.x, y: pos.y, vx: 0, vy: 0, pinned: false, degree: 0, r: radiusFor(raw),
    });
  }

  function mergeData(data, options) {
    const opts = options || {};
    const reset = !!opts.reset;
    if (reset) {
      S.nodes.clear();
      S.edges.clear();
    }
    const anchorKey = opts.anchor || data.center;
    const anchor = nodeByKey(anchorKey) || { x: 0, y: 0 };
    const incoming = data.nodes || [];
    const total = incoming.length;
    let idx = 0;
    incoming.forEach((raw) => {
      const cur = S.nodes.get(raw.key);
      if (cur) {
        const x = cur.x, y = cur.y, pinned = cur.pinned, r = cur.r, degree = cur.degree;
        Object.assign(cur, raw, { x, y, pinned, r, degree });
        return;
      }
      let pos;
      if (reset && idx === 0) pos = { x: 0, y: 0 };
      else {
        const angle = (idx / Math.max(1, total)) * Math.PI * 2 + Math.random() * 0.6;
        const ring = raw.kind === "word" ? 150 + Math.random() * 110 : 82 + Math.random() * 60;
        pos = { x: anchor.x + Math.cos(angle) * ring, y: anchor.y + Math.sin(angle) * ring };
      }
      const node = makeNode(raw, pos);
      S.nodes.set(node.key, node);
      idx += 1;
    });

    (data.edges || []).forEach((e) => S.edges.set(e.key, e));
    S.centerKey = data.center || anchorKey;
    S.info = data.info || null;
    const center = nodeByKey(S.centerKey);
    if (center) {
      center.pinned = true;
      if (reset) { center.x = 0; center.y = 0; }
      S.centerLabel = center.label;
    }
    recomputeDerived();

    if (reset) {
      S.view = { x: S.W / 2, y: S.H / 2, k: 1 };
    }
    S.alpha = 1;
    if (reset) {
      for (let i = 0; i < 50; i += 1) tickSim();
      fitView(true);
    }
    updateHead();
    renderPanel();
    wake();
  }

  function recomputeDerived() {
    S.nodeList = Array.from(S.nodes.values());
    S.edgeList = Array.from(S.edges.values());
    S.nodeList.forEach((n) => { n.degree = 0; });
    S.edgeList.forEach((e) => {
      const a = S.nodes.get(e.source), b = S.nodes.get(e.target);
      if (a) a.degree += 1;
      if (b) b.degree += 1;
    });
    S.nodeList.forEach((n) => { n.r = radiusFor(n); });
    if (S.selected && S.nodes.has(S.selected)) {
      S.hood = new Set([S.selected]);
      S.edgeList.forEach((e) => {
        if (e.source === S.selected) S.hood.add(e.target);
        else if (e.target === S.selected) S.hood.add(e.source);
      });
    } else {
      S.hood = null;
    }
  }

  async function loadCenter(kind, id, options) {
    const opts = options || {};
    const seq = ++S.detailSeq;
    try {
      const data = await apiGet(
        `/api/graph/subgraph?kind=${encodeURIComponent(kind)}&id=${encodeURIComponent(id)}`
        + `&word_limit=${S.wordLimit}`
      );
      if (!S.mounted || seq !== S.detailSeq) return;
      S.opts = { kind, id };
      mergeData(data, { reset: opts.reset !== false });
      const [ck, cid] = splitKey(data.center || `${kind}:${id}`);
      try {
        history.replaceState(null, "", `#/graph/${ck}/${encodeURIComponent(cid)}`);
      } catch {}
      if (opts.select) selectNode(data.center);
    } catch (err) {
      if (!S.mounted) return;
      toast(`图谱加载失败：${err.message}`);
      if (!S.nodeList.length) {
        S.rootEl.querySelector("#graphPanel").innerHTML =
          `<div class="gp-empty">无法展开这张关系图谱。<br>${esc(err.message)}<br><br>请确认后端已启动，或换个节点再试。</div>`;
      }
    }
  }

  async function expandNode(key) {
    const n = nodeByKey(key);
    if (!n) return;
    const seq = ++S.detailSeq;
    try {
      const data = await apiGet(
        `/api/graph/subgraph?kind=${n.kind}&id=${encodeURIComponent(n.id)}&word_limit=${S.wordLimit}`
      );
      if (!S.mounted || seq !== S.detailSeq) return;
      mergeData(data, { reset: false, anchor: key });
      toast(`已展开「${n.label}」，新增 ${Math.max(0, S.nodeList.length)} 个节点`);
    } catch (err) {
      toast(`展开失败：${err.message}`);
    }
  }

  /* ---------------- 力导向 ---------------- */

  function tickSim() {
    const nodes = S.nodeList;
    const n = nodes.length;
    if (!n) return;
    const REP = 1500;
    for (let i = 0; i < n; i += 1) {
      const a = nodes[i];
      for (let j = i + 1; j < n; j += 1) {
        const b = nodes[j];
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let d2 = dx * dx + dy * dy;
        if (d2 < 1) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 1; }
        if (d2 > 250000) continue;
        const d = Math.sqrt(d2);
        let f = REP / d2;
        if (f > 26) f = 26;
        const minD = a.r + b.r + 6;
        if (d < minD) f += (minD - d) * 0.9;
        const fx = (dx / d) * f;
        const fy = (dy / d) * f;
        a.vx -= fx; a.vy -= fy;
        b.vx += fx; b.vy += fy;
      }
    }
    const parts = S.edgeList;
    for (let i = 0; i < parts.length; i += 1) {
      const e = parts[i];
      const a = S.nodes.get(e.source);
      const b = S.nodes.get(e.target);
      if (!a || !b) continue;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const d = Math.hypot(dx, dy) || 1;
      let rest = 96;
      let strength = 0.05;
      if (e.rel === "sibling") { rest = 126; strength = 0.028; }
      else if (e.rel === "partner") { rest = 88; strength = 0.03; }
      else if (e.manual) { rest = 140; strength = 0.05; }
      const f = (d - rest) * strength;
      const fx = (dx / d) * f;
      const fy = (dy / d) * f;
      a.vx += fx; a.vy += fy;
      b.vx -= fx; b.vy -= fy;
    }
    for (let i = 0; i < n; i += 1) {
      const nd = nodes[i];
      if (nd.pinned) { nd.vx = 0; nd.vy = 0; continue; }
      nd.vx += (0 - nd.x) * 0.002;
      nd.vy += (0 - nd.y) * 0.002;
      nd.vx *= 0.86;
      nd.vy *= 0.86;
      const sp = Math.hypot(nd.vx, nd.vy);
      if (sp > 42) { nd.vx = (nd.vx / sp) * 42; nd.vy = (nd.vy / sp) * 42; }
      nd.x += nd.vx;
      nd.y += nd.vy;
    }
  }

  function wake() {
    if (!S.mounted) return;
    S.alpha = Math.max(S.alpha, 0.7);
    if (!S.raf) S.raf = requestAnimationFrame(loop);
  }

  function loop() {
    S.raf = 0;
    if (!S.mounted) return;
    if (S.alpha > 0.012) {
      tickSim();
      S.alpha *= 0.982;
      draw();
      S.raf = requestAnimationFrame(loop);
    } else {
      S.alpha = 0;
      draw();
    }
  }

  function redraw() {
    if (!S.mounted) return;
    if (!S.raf) draw();
  }

  function worldToScreen(x, y) {
    return { x: x * S.view.k + S.view.x, y: y * S.view.k + S.view.y };
  }
  function screenToWorld(x, y) {
    return { x: (x - S.view.x) / S.view.k, y: (y - S.view.y) / S.view.k };
  }

  function fitView(silent) {
    if (!S.nodeList.length) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    S.nodeList.forEach((n) => {
      minX = Math.min(minX, n.x - n.r);
      minY = Math.min(minY, n.y - n.r);
      maxX = Math.max(maxX, n.x + n.r);
      maxY = Math.max(maxY, n.y + n.r);
    });
    const pad = Math.min(64, Math.max(18, Math.min(S.W, S.H) * 0.09));
    const w = Math.max(80, maxX - minX);
    const h = Math.max(80, maxY - minY);
    const k = Math.min((S.W - pad * 2) / w, (S.H - pad * 2) / h, 2.2);
    S.view.k = Math.max(0.24, Math.min(2.2, k));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    S.view.x = S.W / 2 - cx * S.view.k;
    S.view.y = S.H / 2 - cy * S.view.k;
    if (!silent) redraw();
  }

  /* ---------------- 绘制 ---------------- */

  function draw() {
    const ctx = S.ctx;
    if (!ctx) return;
    ctx.setTransform(S.dpr, 0, 0, S.dpr, 0, 0);
    ctx.clearRect(0, 0, S.W, S.H);
    const k = S.view.k;

    ctx.save();
    ctx.translate(S.view.x, S.view.y);
    ctx.scale(k, k);

    const sel = S.selected;
    const hov = S.hovered;
    const focus = sel || hov;
    S.edgeList.forEach((e) => drawEdge(ctx, e, focus, k));

    const hood = sel ? S.hood : null;
    S.nodeList.forEach((n) => drawNode(ctx, n, n.key === sel, n.key === hov, k, hood && !hood.has(n.key)));

    ctx.restore();

    drawLabels();
    updateTooltip();
  }

  function edgeColor(e) {
    if (e.manual) return C.gold;
    if (e.rel === "partner") return C.prefix;
    if (e.rel === "variant") return C.suffix;
    if (e.rel === "sibling") return C.suffix;
    return C.gold;
  }

  function drawEdge(ctx, e, focus, k) {
    const a = S.nodes.get(e.source);
    const b = S.nodes.get(e.target);
    if (!a || !b) return;
    const active = focus && (e.source === focus || e.target === focus);
    ctx.globalAlpha = e.manual ? (active ? 0.95 : 0.5) : active ? 0.65 : 0.22;
    ctx.strokeStyle = edgeColor(e);
    ctx.lineWidth = (e.manual ? 1.5 : active ? 1.3 : 0.9) / k;
    if (e.rel === "sibling") ctx.setLineDash([3 / k, 4 / k]);
    else if (e.rel === "variant") ctx.setLineDash([7 / k, 4 / k]);
    else if (e.rel === "partner") ctx.setLineDash([1.2 / k, 3 / k]);
    else ctx.setLineDash([]);
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.stroke();
    ctx.setLineDash([]);

    if (e.manual && (active || k > 0.9)) {
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      ctx.globalAlpha = 0.92;
      ctx.fillStyle = C.gold2;
      ctx.font = `${9 / k}px "PingFang SC", "Microsoft YaHei", sans-serif`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(e.label || REL_ZH[e.rel] || e.rel, mx, my - 5 / k);
    }
    ctx.globalAlpha = 1;
  }

  function drawNode(ctx, n, isSel, isHov, k, dim) {
    const color = n.kind === "word" ? C.word : C[n.type] || C.gold;
    const r = Math.max(n.r, (n.kind === "word" ? 3.6 : 5) / k);
    ctx.globalAlpha = dim ? 0.18 : n.kind === "word" ? 0.66 : 0.92;
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.1 / k;
    ctx.beginPath();
    if (n.kind === "word") {
      const rad = Math.min(2.5, r * 0.35);
      roundRect(ctx, n.x - r, n.y - r, r * 2, r * 2, rad);
    } else {
      ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
    }
    ctx.fill();
    ctx.globalAlpha = 0.55;
    ctx.stroke();

    if (n.key === S.centerKey) {
      ctx.globalAlpha = 0.9;
      ctx.strokeStyle = C.gold;
      ctx.lineWidth = 1.6 / k;
      ctx.beginPath();
      ctx.arc(n.x, n.y, r + 4.5 / k, 0, Math.PI * 2);
      ctx.stroke();
    }
    if (isHov && !isSel) {
      ctx.globalAlpha = 0.9;
      ctx.strokeStyle = C.gold2;
      ctx.lineWidth = 1.4 / k;
      ctx.beginPath();
      ctx.arc(n.x, n.y, r + 3 / k, 0, Math.PI * 2);
      ctx.stroke();
    }
    if (isSel) {
      ctx.globalAlpha = 1;
      ctx.strokeStyle = C.gold2;
      ctx.lineWidth = 2 / k;
      ctx.beginPath();
      ctx.arc(n.x, n.y, r + 5 / k, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }

  function roundRect(ctx, x, y, w, h, r) {
    const rr = Math.max(0, Math.min(r, w / 2, h / 2));
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.lineTo(x + w - rr, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
    ctx.lineTo(x + w, y + h - rr);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    ctx.lineTo(x + rr, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
    ctx.lineTo(x, y + rr);
    ctx.quadraticCurveTo(x, y, x + rr, y);
    ctx.closePath();
  }

  function drawLabels() {
    const ctx = S.ctx;
    if (!ctx) return;
    const k = S.view.k;
    ctx.setTransform(S.dpr, 0, 0, S.dpr, 0, 0);
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    const boxes = [];
    const labelWords = S.labelWords !== false;

    const centerNode = nodeByKey(S.centerKey);
    const centerIsWord = !!(centerNode && centerNode.kind === "word");
    const ordered = S.nodeList.slice().sort((a, b) => {
      const rank = (n) => {
        if (n.key === S.selected) return 0;
        if (n.key === S.hovered) return 1;
        if (n.key === S.centerKey) return 2;
        // 以词素为中心时，单词标签更重要；以单词为中心时反之
        if (centerIsWord) return n.kind === "entry" ? 3 : 4;
        return n.kind === "word" ? 3 : 4;
      };
      return rank(a) - rank(b);
    });

    ordered.forEach((n) => {
      const isWord = n.kind === "word";
      const must = n.key === S.selected || n.key === S.hovered || n.key === S.centerKey;
      if (isWord && !must && (!labelWords || k < 0.45 || (S.nodeList.length > 120 && k < 0.9))) return;
      if (!isWord && !must && k < 0.45) return;
      const dimmed = S.selected && S.hood && !S.hood.has(n.key);
      if (dimmed && !must) return;
      const p = worldToScreen(n.x, n.y);
      if (p.x < -80 || p.x > S.W + 80 || p.y < -40 || p.y > S.H + 40) return;
      const fs = isWord ? 10.5 : Math.max(10, Math.min(15, 12 * Math.sqrt(k)));
      ctx.font = isWord
        ? `400 ${fs}px "PingFang SC", "Microsoft YaHei", sans-serif`
        : `500 ${fs}px "Cormorant Garamond", "Noto Serif SC", serif`;
      const text = isWord ? n.label : n.label;
      const w = ctx.measureText(text).width;
      const h = fs + 2;
      let x = p.x - w / 2;
      let y = p.y + Math.max(n.r * k, isWord ? 3.6 : 5) + 5;
      if (y + h > S.H - 3) y = p.y - Math.max(n.r * k, isWord ? 3.6 : 5) - h - 4;
      x = Math.max(3, Math.min(S.W - w - 3, x));
      y = Math.max(2, Math.min(S.H - h - 2, y));
      const box = { x: x - 2, y: y - 1, w: w + 4, h: h + 2 };
      if (!must && boxes.some((b) => !(box.x + box.w < b.x || box.x > b.x + b.w || box.y + box.h < b.y || box.y > b.y + b.h))) return;
      boxes.push(box);
      ctx.globalAlpha = must ? 1 : dimmed ? 0.25 : isWord ? 0.62 : 0.86;
      ctx.fillStyle = isWord ? C.muted : C.gold2;
      ctx.fillText(text, p.x, y);
    });
    ctx.globalAlpha = 1;
  }

  /* ---------------- 悬浮提示 ---------------- */

  function hitTest(clientX, clientY) {
    const rect = S.canvas.getBoundingClientRect();
    const p = screenToWorld(clientX - rect.left, clientY - rect.top);
    for (let i = S.nodeList.length - 1; i >= 0; i -= 1) {
      const n = S.nodeList[i];
      const r = Math.max(n.r, (n.kind === "word" ? 3.6 : 5) / S.view.k);
      const pad = 7 / S.view.k;
      if (Math.abs(n.x - p.x) <= r + pad && Math.abs(n.y - p.y) <= r + pad) {
        if (n.kind === "word" || Math.hypot(n.x - p.x, n.y - p.y) <= r + pad) return n;
      }
    }
    return null;
  }

  function tooltipHTML(n) {
    if (n.kind === "word") {
      const parts = (n.parts || []).map((p) => `<span class="${esc(p.t || "")}">${esc(p.s)}</span>`).join("");
      const meanings = (n.parts || []).map((p) => p.m).filter(Boolean).slice(0, 3).join(" · ");
      return `
        <div class="tip-top"><div class="tip-label">${esc(n.label)}</div><span class="tip-type">单词${n.pos ? " · " + esc(n.pos) : ""}</span></div>
        <div class="tip-meaning">${esc(n.meaning) || "暂无释义"}</div>
        ${parts ? `<div class="tip-parts">${parts}</div>` : ""}
        ${meanings ? `<div class="tip-meta">${esc(meanings)}</div>` : ""}
        <div class="tip-chain">单击查看构词与同族 · 双击展开关系</div>`;
    }
    const meta = [n.language, n.etymon ? `词源 ${n.etymon}` : "", n.family ? `${num(n.family)} 词` : ""]
      .filter(Boolean).join(" · ");
    const chain = (n.chain || []).slice(0, 3).join(" → ");
    return `
      <div class="tip-top"><div class="tip-label">${esc(n.label)}</div><span class="tip-type">${esc(TYPE_EN[n.type] || "")}</span></div>
      <div class="tip-meaning">${esc(n.meaning) || "暂未收录释义"}${n.meaning_en ? `<em style="display:block;font-style:normal;font-size:11px;color:var(--muted);margin-top:2px">${esc(n.meaning_en)}</em>` : ""}</div>
      ${meta ? `<div class="tip-meta">${esc(meta)}</div>` : ""}
      ${chain ? `<div class="tip-chain">${esc(chain)}</div>` : ""}
      ${n.origin ? `<div class="tip-origin">${esc(n.origin)}</div>` : `<div class="tip-origin" style="color:var(--faint)">该词素只收录了构词信息，暂未附词源正文。</div>`}
      ${n.uncertain ? `<div class="tip-meta" style="color:var(--danger)">词源存疑，仅列主流假说</div>` : ""}`;
  }

  function updateTooltip() {
    const tip = S.tipEl;
    if (!tip) return;
    let n = S.hovered ? nodeByKey(S.hovered) : null;
    if (n && S.selected && n.key === S.selected) n = null;
    if (!n) {
      if (S.lastTipKey) {
        tip.classList.remove("on");
        S.lastTipKey = "";
      }
      return;
    }
    if (S.lastTipKey !== n.key) {
      tip.innerHTML = tooltipHTML(n);
      S.lastTipKey = n.key;
      S.tipW = 0;
    }
    if (!S.tipW) {
      S.tipW = tip.offsetWidth || 300;
      S.tipH = tip.offsetHeight || 160;
    }
    const p = worldToScreen(n.x, n.y);
    let x = p.x + 18;
    let y = p.y - 14;
    if (x + S.tipW > S.W - 8) x = p.x - S.tipW - 18;
    if (x < 8) x = 8;
    if (y + S.tipH > S.H - 8) y = S.H - S.tipH - 8;
    if (y < 8) y = 8;
    tip.style.left = `${Math.round(x)}px`;
    tip.style.top = `${Math.round(y)}px`;
    tip.classList.add("on");
  }

  /* ---------------- 交互 ---------------- */

  function bindPointer() {
    const canvas = S.canvas;
    const signal = S.ac.signal;

    canvas.addEventListener("pointerdown", (ev) => {
      canvas.setPointerCapture(ev.pointerId);
      S.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      S.moved = false;
      if (S.pointers.size === 2) {
        const pts = Array.from(S.pointers.values());
        S.pinch = {
          d: Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y),
          k: S.view.k,
        };
        S.dragNode = null;
        S.pan = null;
        return;
      }
      const hit = hitTest(ev.clientX, ev.clientY);
      if (hit) {
        S.dragNode = hit;
        hit.pinned = true;
        S.selectedEdge = null;
        selectNode(hit.key);
      } else {
        S.pan = { x: ev.clientX, y: ev.clientY, vx: S.view.x, vy: S.view.y };
        canvas.classList.add("dragging");
      }
    }, { signal });

    canvas.addEventListener("pointermove", (ev) => {
      if (S.pointers.has(ev.pointerId)) S.pointers.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
      if (S.pinch && S.pointers.size === 2) {
        const pts = Array.from(S.pointers.values());
        const d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        if (d > 10) {
          const rect = canvas.getBoundingClientRect();
          const cx = (pts[0].x + pts[1].x) / 2 - rect.left;
          const cy = (pts[0].y + pts[1].y) / 2 - rect.top;
          const before = screenToWorld(cx, cy);
          S.view.k = Math.max(0.22, Math.min(3, S.pinch.k * (d / S.pinch.d)));
          const after = screenToWorld(cx, cy);
          S.view.x += (after.x - before.x) * -S.view.k;
          S.view.y += (after.y - before.y) * -S.view.k;
          S.moved = true;
          redraw();
        }
        return;
      }
      if (S.dragNode) {
        const rect = canvas.getBoundingClientRect();
        const p = screenToWorld(ev.clientX - rect.left, ev.clientY - rect.top);
        S.dragNode.x = p.x;
        S.dragNode.y = p.y;
        S.moved = true;
        wake();
        return;
      }
      if (S.pan) {
        const dx = ev.clientX - S.pan.x;
        const dy = ev.clientY - S.pan.y;
        if (Math.abs(dx) + Math.abs(dy) > 3) S.moved = true;
        S.view.x = S.pan.vx + dx;
        S.view.y = S.pan.vy + dy;
        redraw();
        return;
      }
      const hit = hitTest(ev.clientX, ev.clientY);
      const key = hit ? hit.key : null;
      if (key !== S.hovered) {
        S.hovered = key;
        canvas.classList.toggle("pointing", !!hit);
        if (hit) { S.lastTipKey = ""; updateTooltip(); }
        redraw();
      }
    }, { signal });

    const endPointer = (ev) => {
      S.pointers.delete(ev.pointerId);
      if (S.pointers.size < 2) S.pinch = null;
      if (S.dragNode) { S.dragNode = null; }
      if (S.pan) {
        if (!S.moved) { S.selected = null; S.selectedEdge = null; S.hood = null; renderPanel(); }
        S.pan = null;
        canvas.classList.remove("dragging");
        redraw();
      }
    };
    canvas.addEventListener("pointerup", endPointer, { signal });
    canvas.addEventListener("pointercancel", endPointer, { signal });

    canvas.addEventListener("pointerleave", () => {
      if (S.hovered) { S.hovered = null; redraw(); }
    }, { signal });

    canvas.addEventListener("dblclick", (ev) => {
      const hit = hitTest(ev.clientX, ev.clientY);
      if (hit) expandNode(hit.key);
    }, { signal });

    canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const p = screenToWorld(ev.clientX - rect.left, ev.clientY - rect.top);
      const factor = Math.exp(-ev.deltaY * 0.0014);
      const k = Math.max(0.22, Math.min(3, S.view.k * factor));
      S.view.x = ev.clientX - rect.left - p.x * k;
      S.view.y = ev.clientY - rect.top - p.y * k;
      S.view.k = k;
      redraw();
    }, { passive: false, signal });

    window.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && S.modalEl) { closeModal(); return; }
      if (ev.key === "Escape" && fullscreenOn()) {
        // 原生全屏由浏览器自己退出；CSS 兜底全屏需要手动退出
        if (!document.fullscreenElement) leaveFullscreen();
        return;
      }
      const tag = (ev.target && ev.target.tagName) || "";
      if (/INPUT|TEXTAREA|SELECT|BUTTON|A/.test(tag)) return;
      if (ev.key === "Escape") { S.selected = null; S.selectedEdge = null; S.hood = null; renderPanel(); redraw(); }
      if (ev.key === "Enter" && S.selected) {
        const n = nodeByKey(S.selected);
        if (n) location.hash = realPageHash(n);
      }
    }, { signal });
  }

  function bindToolbar(container) {
    const signal = S.ac.signal;
    const click = (id, fn) => {
      const el = container.querySelector(id);
      if (el) el.addEventListener("click", fn, { signal });
    };
    click("#graphFit", () => fitView(false));
    click("#graphRelayout", () => {
      S.nodeList.forEach((n) => {
        const c = nodeByKey(S.centerKey);
        const cx = c ? c.x : 0;
        const cy = c ? c.y : 0;
        if (n.key === S.centerKey) { n.x = cx; n.y = cy; return; }
        const a = Math.random() * Math.PI * 2;
        const r = n.kind === "word" ? 140 + Math.random() * 90 : 80 + Math.random() * 50;
        n.x = cx + Math.cos(a) * r;
        n.y = cy + Math.sin(a) * r;
        n.vx = 0;
        n.vy = 0;
      });
      S.alpha = 1;
      wake();
    });
    click("#graphWordLabels", (ev) => {
      ev.currentTarget.classList.toggle("on");
      S.labelWords = ev.currentTarget.classList.contains("on");
      redraw();
    });
    click("#graphZoomIn", () => zoomBy(1.28));
    click("#graphZoomOut", () => zoomBy(1 / 1.28));
    click("#graphFull", () => toggleFullscreen());
    document.addEventListener("fullscreenchange", () => {
      if (!S.mounted) return;
      syncFullscreenUI();
      settleFullscreenLayout(fullscreenOn());
    }, { signal });
    document.addEventListener("webkitfullscreenchange", () => {
      if (!S.mounted) return;
      syncFullscreenUI();
      settleFullscreenLayout(fullscreenOn());
    }, { signal });
    click("#graphHelp", () => openHelpModal());
    click("#graphNewEntry", () => openEntryForm(null));
    click("#graphNewWord", () => openWordForm(null));

    const limit = container.querySelector("#graphWordLimit");
    if (limit) {
      limit.value = String(S.wordLimit);
      limit.addEventListener("change", () => {
        S.wordLimit = Number(limit.value) || 26;
        loadCenter(S.opts.kind, S.opts.id, { reset: true });
      }, { signal });
    }
  }

  function zoomBy(f) {
    const cx = S.W / 2;
    const cy = S.H / 2;
    const p = screenToWorld(cx, cy);
    S.view.k = Math.max(0.22, Math.min(3, S.view.k * f));
    S.view.x = cx - p.x * S.view.k;
    S.view.y = cy - p.y * S.view.k;
    redraw();
  }

  /* ---------------- 全屏（画布 + 属性面板） ---------------- */

  function stageEl() {
    if (S.stage && S.stage.isConnected) return S.stage;
    return S.rootEl ? S.rootEl.querySelector(".graph-stage") : null;
  }

  // 全屏时（顶部图层）弹窗要挂在舞台内部，否则会被全屏元素盖住
  function modalHost() {
    return fullscreenOn() && S.stage ? S.stage : document.body;
  }

  function fullscreenOn() {
    const el = stageEl();
    if (!el) return false;
    return document.fullscreenElement === el || el.classList.contains(FS_CLASS);
  }

  function syncFullscreenUI() {
    const el = stageEl();
    if (!el) return;
    const on = fullscreenOn();
    const btn = el.querySelector("#graphFull");
    if (btn) {
      btn.classList.toggle("on", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      btn.title = on ? "退出全屏（Esc）" : "全屏查看图谱与属性面板（Esc 退出）";
      btn.innerHTML = on ? ICON_FS_EXIT : ICON_FS_EXPAND;
    }
    // 兜底全屏（无 Fullscreen API）时锁滚动、隐藏页头页脚，避免被盖住
    const fallback = el.classList.contains(FS_CLASS);
    document.documentElement.classList.toggle("graph-fs-lock", fallback);
    if (document.body) document.body.classList.toggle("graph-fs-lock", fallback);
    sizeCanvas();
    redraw();
  }

  function settleFullscreenLayout(refit) {
    requestAnimationFrame(() => {
      if (!S.mounted) return;
      sizeCanvas();
      if (refit) fitView(false);
      else redraw();
    });
  }

  function toggleFullscreen() {
    const el = stageEl();
    if (!el) return;
    if (fullscreenOn()) { leaveFullscreen(); return; }
    enterFullscreen(el);
  }

  function enterFullscreen(el) {
    const req = el.requestFullscreen || el.webkitRequestFullscreen || el.msRequestFullscreen;
    if (!req) { cssFullscreen(el); return; }
    let ret;
    try {
      ret = el.requestFullscreen ? el.requestFullscreen({ navigationUI: "hide" }) : req.call(el);
    } catch (err) {
      ret = null;
    }
    if (ret && typeof ret.then === "function") {
      ret.then(() => {
        if (!S.mounted) return;
        syncFullscreenUI();
        settleFullscreenLayout(true);
      }).catch(() => cssFullscreen(el));
      return;
    }
    syncFullscreenUI();
    settleFullscreenLayout(true);
  }

  function cssFullscreen(el) {
    el.classList.add(FS_CLASS);
    // 没有 Fullscreen API 时用顶层的 manual popover 垫底：祖先若带 transform
    // 会把 position:fixed 的包含块锁在自己身上，顶部图层才能铺满视口。
    if (typeof el.showPopover === "function") {
      try {
        if (!el.hasAttribute("popover")) el.setAttribute("popover", "manual");
        el.showPopover();
      } catch (err) {}
    }
    syncFullscreenUI();
    settleFullscreenLayout(true);
  }

  function cssExitFullscreen(el) {
    el.classList.remove(FS_CLASS);
    try {
      if (el.matches(":popover-open")) el.hidePopover();
    } catch (err) {}
    el.removeAttribute("popover");
  }

  function leaveFullscreen() {
    const el = stageEl();
    if (document.fullscreenElement) {
      try {
        const ret = document.exitFullscreen();
        if (ret && typeof ret.then === "function") ret.catch(() => {});
      } catch (err) {}
      settleFullscreenLayout(false);
      return;
    }
    if (el) cssExitFullscreen(el);
    syncFullscreenUI();
    settleFullscreenLayout(false);
  }

  function bindPanel(container) {
    const panel = container.querySelector("#graphPanel");
    panel.addEventListener("click", (ev) => {
      const el = ev.target.closest("[data-act]");
      if (!el) return;
      const act = el.dataset.act;
      const key = el.dataset.key;
      if (act === "select") { selectNode(key); return; }
      if (act === "focus") { const n = nodeByKey(key); if (n) loadCenter(n.kind, n.id, { reset: true, select: key }); return; }
      if (act === "expand") { expandNode(key); return; }
      if (act === "edit-entry") { const n = nodeByKey(key); if (n) openEntryForm(n); return; }
      if (act === "edit-word") { const n = nodeByKey(key); if (n) openWordForm(n); return; }
      if (act === "add-rel") { const n = nodeByKey(key); if (n) openEdgeForm(n); return; }
      if (act === "del-node") { const n = nodeByKey(key); if (n) deleteNode(n); return; }
      if (act === "edit-edge") { const id = Number(el.dataset.id); editEdge(id); return; }
      if (act === "del-edge") { const id = Number(el.dataset.id); deleteEdge(id); return; }
      if (act === "zoom-fit") { fitView(false); return; }
      if (act === "search-focus") {
        const input = S.rootEl.querySelector("#graphSearch");
        if (input) { input.focus(); input.select(); }
        return;
      }
    });
  }

  /* ---------------- 头部 ---------------- */

  function updateHead() {
    if (!S.rootEl) return;
    const center = nodeByKey(S.centerKey);
    const title = S.rootEl.querySelector("#graphTitle");
    const sub = S.rootEl.querySelector("#graphSub");
    const link = S.rootEl.querySelector("#graphPageLink");
    if (title && center) {
      title.innerHTML = `${esc(center.label)}<span class="gt-type">${esc(TYPE_ZH[center.type] || "")}</span>`;
    }
    if (sub) {
      const bits = [];
      if (center && center.meaning) bits.push(esc(center.meaning));
      if (center && center.kind === "word" && center.parts && center.parts.length) {
        bits.push(center.parts.map((p) => esc(p.s)).join(" + "));
      }
      if (center && center.kind === "entry" && S.info && S.info.words_total) {
        const shown = S.info.words_shown || 0;
        bits.push(`关联单词 <b>${num(S.info.words_total)}</b>${shown && shown < S.info.words_total ? `（画布 ${shown}）` : ""}`);
      }
      bits.push(`节点 <b>${S.nodeList.length}</b> · 连线 <b>${S.edgeList.length}</b>`);
      sub.innerHTML = bits.join(" · ");
    }
    if (link && center) {
      link.hidden = false;
      link.setAttribute("href", realPageHash(center));
      link.textContent = center.kind === "word" ? "单词档案" : "条目档案";
    }
  }

  /* ---------------- 检视器 ---------------- */

  function renderPanel() {
    if (!S.rootEl) return;
    const panel = S.rootEl.querySelector("#graphPanel");
    if (!panel) return;
    if (S.selectedEdge) {
      panel.innerHTML = renderEdgePanel(S.selectedEdge);
      return;
    }
    if (!S.selected) {
      panel.innerHTML = renderOverview();
      return;
    }
    const n = nodeByKey(S.selected);
    if (!n) { panel.innerHTML = renderOverview(); return; }
    const cached = S.detailCache.get(n.key);
    panel.innerHTML = renderNodePanel(n, cached);
    if (!cached) {
      const seq = S.detailSeq;
      apiGet(`/api/graph/node/${n.kind}/${encodeURIComponent(n.id)}`)
        .then((d) => {
          if (!S.mounted || seq !== S.detailSeq || S.selected !== n.key) return;
          S.detailCache.set(n.key, d);
          renderPanel();
        })
        .catch((err) => {
          if (!S.mounted || S.selected !== n.key) return;
          const box = S.rootEl.querySelector("#graphPanel .gp-loading");
          if (box) box.textContent = `详情加载失败：${err.message}`;
        });
    }
  }

  function renderOverview() {
    const center = nodeByKey(S.centerKey);
    const manualCount = S.edgeList.filter((e) => e.manual).length;
    return `
      <p class="gp-kicker">Inspector · 检视器</p>
      <div class="gp-empty">
        ${center ? `当前以 <b style="color:var(--gold-2);font-family:var(--serif);font-size:16px">${esc(center.label)}</b> 为中心。<br>` : ""}
        单击画布上的任一节点，这里会显示它的字源、释义、相关单词与可编辑关系；双击节点可把它的关系并进画布。
      </div>
      <div class="gp-section">
        <h4>图例</h4>
        <div class="gp-rel">
          <span class="gpr-main"><b style="color:var(--gold)">●</b><span>构词：单词由该词素构成</span></span>
        </div>
        <div class="gp-rel">
          <span class="gpr-main"><b style="color:var(--suffix)">┄</b><span>同族 / 变体 / 共现</span></span>
        </div>
        <div class="gp-rel">
          <span class="gpr-main"><b style="color:var(--gold2)">—</b><span>人工关系（可编辑）</span></span>
        </div>
      </div>
      <div class="gp-section">
        <h4>当前画布</h4>
        <div class="gp-stats">
          <div><b>${num(S.nodeList.length)}</b><span>节点</span></div>
          <div><b>${num(S.edgeList.length)}</b><span>连线</span></div>
          <div><b>${num(manualCount)}</b><span>人工关系</span></div>
        </div>
      </div>
      <div class="gp-section">
        <h4>操作</h4>
        <div class="gp-actions">
          <button type="button" data-act="zoom-fit">适配视图</button>
          <button type="button" data-act="search-focus">搜索并设为焦点</button>
        </div>
        <p class="gp-note" style="margin-top:12px">
          增删改都写入本机 SQLite：词素与单词可直接编辑，构词关系通过「编辑切分」调整，其余关系走人工关系表，全部记入后台日志。
        </p>
      </div>`;
  }

  function relLabel(e) {
    return e.label || REL_ZH[e.rel] || e.rel;
  }

  function relationsOf(key) {
    const part = [];
    const other = [];
    const manual = [];
    S.edgeList.forEach((e) => {
      if (e.source !== key && e.target !== key) return;
      const otherKey = e.source === key ? e.target : e.source;
      const otherNode = nodeByKey(otherKey);
      if (!otherNode) return;
      const item = { e, n: otherNode };
      if (e.manual) manual.push(item);
      else if (e.rel === "part") part.push(item);
      else other.push(item);
    });
    return { part, other, manual };
  }

  function renderNodePanel(n, detail) {
    const isWord = n.kind === "word";
    const rel = relationsOf(n.key);
    const badges = [];
    badges.push(`<span class="gp-badge gold">${esc(TYPE_ZH[n.type] || "")}</span>`);
    if (isWord && n.pos) badges.push(`<span class="gp-badge">${esc(n.pos)}</span>`);
    if (!isWord && n.language) badges.push(`<span class="gp-badge">${esc(n.language)}</span>`);
    if (!isWord && n.etymon) badges.push(`<span class="gp-badge">词源 ${esc(n.etymon)}</span>`);
    if (n.uncertain) badges.push(`<span class="gp-badge warn">词源存疑</span>`);
    if (n.status && n.status !== "published") badges.push(`<span class="gp-badge warn">${esc(n.status)}</span>`);

    const actions = `
      <div class="gp-actions">
        <button type="button" class="primary" data-act="focus" data-key="${esc(n.key)}">设为焦点</button>
        <button type="button" data-act="expand" data-key="${esc(n.key)}">展开关系</button>
        ${isWord
          ? `<button type="button" data-act="edit-word" data-key="${esc(n.key)}">编辑释义 / 切分</button>`
          : `<button type="button" data-act="edit-entry" data-key="${esc(n.key)}">编辑节点</button>`}
        <button type="button" data-act="add-rel" data-key="${esc(n.key)}">＋ 关系</button>
        <button type="button" class="danger" data-act="del-node" data-key="${esc(n.key)}">删除</button>
        <a href="#/graph/${n.kind}/${encodeURIComponent(n.id)}" title="这个节点的独立图谱网址，可收藏或分享">图谱页 ↗</a>
        <a href="${realPageHash(n)}">打开原页 ↗</a>
      </div>`;

    /* 词源正文 */
    let originBlock = "";
    if (!isWord) {
      const origin = (detail && detail.origin) || n.origin || "";
      originBlock = `
        <div class="gp-section">
          <h4>字源 · 词源</h4>
          ${origin ? `<div class="gp-origin">${origin.split(/\n+/).filter(Boolean).map((p) => `<p>${esc(p)}</p>`).join("")}</div>`
            : `<p class="gp-note">该词素目前只收录了构词信息，暂无词源正文。可在「编辑节点」里补写，或到条目页补充原文依据。</p>`}
        </div>`;
    } else {
      originBlock = `
        <div class="gp-section">
          <h4>构词切分</h4>
          <div class="gp-chips">
            ${(n.parts || []).map((p) => p.id
              ? `<button type="button" class="gp-chip" data-act="select" data-key="entry:${esc(p.id)}"><b>${esc(p.s)}</b><span>${esc(p.m || TYPE_ZH[p.t] || "")}</span></button>`
              : `<span class="gp-chip"><b>${esc(p.s)}</b><span>连接成分</span></span>`).join("") || `<span class="gp-note">无切分记录</span>`}
          </div>
          <p class="gp-note" style="margin-top:10px">切分片段拼接必须与单词完全一致，这是全库的硬约束。增删构词关系请用「编辑释义 / 切分」。</p>
        </div>`;
    }

    const chain = !isWord && (detail ? detail.chain : n.chain) || [];
    const chainBlock = chain.length
      ? `<div class="gp-section"><h4>形与义的演变</h4><div class="gp-chain">${chain.map((c) => `<div>${esc(typeof c === "string" ? c : c.form || "")}</div>`).join("")}</div></div>`
      : "";

    const evidence = (detail && detail.evidence) || [];
    const evidenceBlock = evidence.length
      ? `<div class="gp-section"><h4>原文依据</h4>${evidence.slice(0, 3).map((ev) => `
          <blockquote class="gp-quote">${esc(ev.quote || "")}</blockquote>
          <div class="gp-quote-foot">
            <span>${esc(ev.tier_label || ev.tier || "")} · ${esc(ev.site || "")} · ${esc((ev.retrieved_at || "").slice(0, 10))}</span>
            ${ev.link ? `<a href="${esc(ev.link)}" target="_blank" rel="noopener noreferrer">核对原文 ↗</a>` : ""}
          </div>`).join("")}</div>`
      : "";

    const wordChips = (detail && detail.word_samples) || [];
    const wordsBlock = !isWord
      ? `<div class="gp-section">
           <h4>相关单词 ${detail ? `· ${num(detail.words_total || 0)}` : ""}</h4>
           <div class="gp-chips">
             ${wordChips.map((w) => {
               const key = `word:${w.id}`;
               const inGraph = S.nodes.has(key);
               return `<button type="button" class="gp-chip" data-act="${inGraph ? "select" : "focus"}" data-key="${esc(inGraph ? key : key)}"><b>${esc(w.word)}</b><span>${esc(w.gloss || w.pos || "")}</span></button>`;
             }).join("") || `<span class="gp-note">该词素暂未关联单词。${detail && detail.words_total ? "更多单词可调大「词数」或展开查看。" : ""}</span>`}
           </div>
         </div>`
      : "";

    const partners = (detail && detail.partners) || [];
    const partnerBlock = partners.length
      ? `<div class="gp-section"><h4>常一起构词</h4><div class="gp-chips">${partners.map((p) => `
          <button type="button" class="gp-chip" data-act="${S.nodes.has("entry:" + p.id) ? "select" : "focus"}" data-key="entry:${esc(p.id)}">
            <b>${esc(p.label)}</b><span>${esc(p.meaning || "")} · 共现 ${p.co}</span>
          </button>`).join("")}</div></div>`
      : "";

    const manualRows = rel.manual.map(({ e, n: other }) => `
      <div class="gp-rel">
        <span class="gpr-main" data-act="select" data-key="${esc(other.key)}">
          <b>${esc(other.label)}</b><em>${esc(relLabel(e))}${e.note ? " · " + esc(e.note) : ""}</em>
        </span>
        <span>
          <button type="button" data-act="edit-edge" data-id="${e.id}" title="编辑关系">编辑</button>
          <button type="button" data-act="del-edge" data-id="${e.id}" title="删除关系">删除</button>
        </span>
      </div>`).join("");

    const derivedRows = rel.other.map(({ e, n: other }) => `
      <div class="gp-rel">
        <span class="gpr-main" data-act="select" data-key="${esc(other.key)}">
          <b>${esc(other.label)}</b><em>${esc(relLabel(e))}</em>
        </span>
      </div>`).join("");

    const partRows = rel.part.map(({ e, n: other }) => `
      <div class="gp-rel">
        <span class="gpr-main" data-act="select" data-key="${esc(other.key)}">
          <b>${esc(other.label)}</b><em>${isWord ? "该单词的词素" : "使用该词素"}</em>
        </span>
      </div>`).join("");

    const manualBlock = `
      <div class="gp-section">
        <h4>关系 · 人工可编辑</h4>
        ${manualRows || `<p class="gp-note">还没有人工关系。用「＋ 关系」把同源、派生、对照等关联接起来，会独立于构词数据保存。</p>`}
        ${derivedRows || partRows ? `<h4 style="margin-top:16px">派生关系（只读）</h4>${partRows}${derivedRows}` : ""}
        <p class="gp-note" style="margin-top:10px">构词关系来自切分数据，改它要编辑单词切分；同源、派生等关系存放在人工关系表，可随时增删。</p>
      </div>`;

    const books = (detail && detail.books) || [];
    const bookBlock = books.length
      ? `<div class="gp-section"><h4>词霸天下</h4>${books.map((b) => `
          <div class="gp-rel"><span class="gpr-main"><a href="/book/#/${b.slug}/section/${b.no}"><b>第 ${b.no} 节</b> <em>${esc(b.section_title || "")}</em></a></span></div>`).join("")}</div>`
      : "";

    const stats = isWord
      ? `<div class="gp-section"><h4>规模</h4><div class="gp-stats">
           <div><b>${detail ? num(detail.siblings_total || 0) : "—"}</b><span>同族词</span></div>
           <div><b>${(n.parts || []).length}</b><span>切分片段</span></div>
           <div><b>${rel.manual.length}</b><span>人工关系</span></div>
         </div></div>`
      : `<div class="gp-section"><h4>规模</h4><div class="gp-stats">
           <div><b>${detail ? num(detail.words_total || 0) : num(n.family || 0)}</b><span>关联单词</span></div>
           <div><b>${n.degree || 0}</b><span>画布连线</span></div>
           <div><b>${rel.manual.length}</b><span>人工关系</span></div>
         </div></div>`;

    return `
      <p class="gp-kicker">${isWord ? "Word" : TYPE_EN[n.type] || "Entry"} · 节点</p>
      <div class="gp-head">
        <div class="gp-label">${esc(n.label)}</div>
        <span class="gp-type">${esc(TYPE_ZH[n.type] || "")}</span>
      </div>
      <div class="gp-badges">${badges.join("")}</div>
      <div class="gp-meaning">${esc(n.meaning) || (isWord ? "暂无释义" : "暂未收录释义")}${n.meaning_en ? `<em>${esc(n.meaning_en)}</em>` : ""}</div>
      ${actions}
      ${stats}
      ${originBlock}
      ${chainBlock}
      ${wordsBlock}
      ${partnerBlock}
      ${manualBlock}
      ${evidenceBlock}
      ${bookBlock}
      ${!detail ? `<p class="gp-note gp-loading" style="margin-top:14px">正在读取完整档案…</p>` : ""}`;
  }

  function renderEdgePanel(key) {
    const e = S.edges.get(key);
    if (!e) return renderOverview();
    const a = nodeByKey(e.source);
    const b = nodeByKey(e.target);
    return `
      <p class="gp-kicker">Relation · 关系</p>
      <div class="gp-head">
        <div class="gp-label" style="font-size:26px">${esc(relLabel(e))}</div>
        <span class="gp-type">${e.manual ? "人工关系" : "派生关系"}</span>
      </div>
      <div class="gp-meaning">${esc(a ? a.label : e.source)} → ${esc(b ? b.label : e.target)}</div>
      ${e.note ? `<p class="gp-note" style="margin-top:10px">${esc(e.note)}</p>` : ""}
      <div class="gp-actions">
        ${e.manual ? `<button type="button" data-act="edit-edge" data-id="${e.id}">编辑标签</button>
        <button type="button" class="danger" data-act="del-edge" data-id="${e.id}">删除关系</button>` : `<span class="gp-note">派生关系由数据生成，不能直接删除。</span>`}
        ${a ? `<button type="button" data-act="select" data-key="${esc(a.key)}">看左端</button>` : ""}
        ${b ? `<button type="button" data-act="select" data-key="${esc(b.key)}">看右端</button>` : ""}
      </div>`;
  }

  function selectNode(key) {
    if (!S.nodes.has(key)) {
      if (S.loadingKey === key) return;
      S.loadingKey = key;
      const [kind, id] = splitKey(key);
      loadCenter(kind, id, { reset: true, select: key }).finally(() => {
        if (S.loadingKey === key) S.loadingKey = null;
      });
      return;
    }
    S.selected = key;
    S.selectedEdge = null;
    S.hood = new Set([key]);
    S.edgeList.forEach((e) => {
      if (e.source === key) S.hood.add(e.target);
      else if (e.target === key) S.hood.add(e.source);
    });
    renderPanel();
    redraw();
  }

  /* ---------------- 弹窗基座 ---------------- */

  function openModal(inner, setup) {
    closeModal();
    const wrap = document.createElement("div");
    wrap.className = "graph-modal";
    wrap.innerHTML = `<div class="gm-card" role="dialog" aria-modal="true">${inner}</div>`;
    modalHost().appendChild(wrap);
    S.modalEl = wrap;
    wrap.addEventListener("click", (ev) => { if (ev.target === wrap) closeModal(); });
    wrap.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeModal(); });
    if (setup) setup(wrap);
    const focusable = wrap.querySelector("input, select, textarea, button");
    if (focusable) focusable.focus();
    return wrap;
  }

  function closeModal() {
    if (S.modalEl) {
      S.modalEl.remove();
      S.modalEl = null;
    }
  }

  function openHelpModal() {
    openModal(`
      <div class="gm-head"><h3>关系图谱怎么用</h3><button type="button" data-close>×</button></div>
      <div class="gm-note" style="line-height:2">
        · 单击节点：右侧检视器显示字源、释义、相关单词与关系。<br>
        · 悬停节点：浮出字源卡，含语言、词源形式、演变链与词源摘录。<br>
        · 双击节点：把它的一阶关系并进画布，用来逐层扩展。<br>
        · 拖动结点：钉住位置；拖动空白：平移；滚轮：缩放。<br>
        · 关系分两类：构词关系由单词切分派生（只读），人工关系可增删改。<br>
        · 写入操作落在本机 SQLite，并记入后台日志；如果服务端设了 ADMIN_TOKEN，会提示输入令牌。
      </div>
      <div class="gm-foot"><button type="button" class="btn" data-close>知道了</button></div>`,
    (el) => el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal)));
  }

  /* ---------------- 词素表单 ---------------- */

  async function openEntryForm(node) {
    const isNew = !node;
    let n = node || {};
    if (!isNew) {
      // 画布上的 origin 是截断版，编辑前先取完整档案，避免保存时截断词源正文
      let d = S.detailCache.get(node.key);
      if (!d) {
        try {
          d = await apiGet(`/api/graph/node/entry/${encodeURIComponent(node.id)}`);
          S.detailCache.set(node.key, d);
        } catch (e) {
          toast(`读取完整档案失败：${e.message}`);
        }
      }
      if (d) n = Object.assign({}, node, d);
    }
    const form = `
      <div class="gm-head"><h3>${isNew ? "新增词素" : "编辑词素"}</h3><button type="button" data-close>×</button></div>
      <p class="gm-note">词素是词根、前缀、后缀与字母。新增后即可在任意单词的切分与关系里引用。</p>
      <div class="gm-grid">
        <div class="gm-field"><label>类型</label>
          <select id="efType" ${isNew ? "" : "disabled"}>
            <option value="root">词根 root</option>
            <option value="prefix">前缀 prefix</option>
            <option value="suffix">后缀 suffix</option>
            <option value="letter">字母 letter</option>
          </select>
        </div>
        <div class="gm-field"><label>ID</label><input id="efId" value="${esc(isNew ? "" : n.id)}" ${isNew ? "" : "readonly"} placeholder="如 fer、trans、-ment" />
          <small>${isNew ? "留空则用 form 作 ID；ID 是切分与关系里引用的主键。" : "ID 是主键，不可修改。"}</small>
        </div>
        <div class="gm-field"><label>形式 form</label><input id="efForm" value="${esc(isNew ? "" : n.form || "")}" placeholder="fer / trans- / -ment" /></div>
        <div class="gm-field"><label>显示 display</label><input id="efDisplay" value="${esc(isNew ? "" : n.display || "")}" placeholder="fer-（可选）" /></div>
        <div class="gm-field wide"><label>中文释义 meaning_zh</label><input id="efMeaning" value="${esc(isNew ? "" : n.meaning || "")}" placeholder="携带；承受" /></div>
        <div class="gm-field wide"><label>英文释义 meaning_en</label><input id="efMeaningEn" value="${esc(isNew ? "" : n.meaning_en || "")}" placeholder="to bear, carry" /></div>
        <div class="gm-field"><label>语言</label><input id="efLanguage" value="${esc(isNew ? "" : n.language || "")}" placeholder="拉丁语 / 古希腊语" /></div>
        <div class="gm-field"><label>词源形式 etymon</label><input id="efEtymon" value="${esc(isNew ? "" : n.etymon || "")}" placeholder="ferre" /></div>
        <div class="gm-field wide"><label>变体 variants</label><input id="efVariants" value="${esc(isNew ? "" : (n.variants || []).join(", "))}" placeholder="fer, lat（逗号分隔，指向库内已有词素 ID）" /></div>
        <div class="gm-field wide"><label>词源正文 origin_zh</label><textarea id="efOrigin" placeholder="只写有出处的内容；来源请在条目页的「原文依据」里补。">${esc(isNew ? "" : n.origin || "")}</textarea></div>
        <div class="gm-field wide"><label class="gm-check"><input type="checkbox" id="efUncertain" ${!isNew && n.uncertain ? "checked" : ""} /> 词源存疑（学界无定论）</label></div>
      </div>
      <div class="gm-error" id="efErr" hidden></div>
      <div class="gm-foot">
        <button type="button" class="btn ghost" data-close>取消</button>
        <button type="button" class="btn" id="efSave">${isNew ? "创建" : "保存"}</button>
      </div>`;
    openModal(form,
    (el) => {
      el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
      if (!isNew && el.querySelector("#efType")) el.querySelector("#efType").value = n.type || "root";
      const err = el.querySelector("#efErr");
      el.querySelector("#efSave").addEventListener("click", async () => {
        const body = {
          type: el.querySelector("#efType").value,
          form: el.querySelector("#efForm").value.trim(),
          display: el.querySelector("#efDisplay").value.trim(),
          meaning_zh: el.querySelector("#efMeaning").value.trim(),
          meaning_en: el.querySelector("#efMeaningEn").value.trim(),
          language: el.querySelector("#efLanguage").value.trim(),
          etymon: el.querySelector("#efEtymon").value.trim(),
          origin_zh: el.querySelector("#efOrigin").value.trim(),
          variants: el.querySelector("#efVariants").value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean),
          uncertain: el.querySelector("#efUncertain").checked ? 1 : 0,
        };
        if (!body.form) { err.hidden = false; err.textContent = "form 不能为空"; return; }
        const btn = el.querySelector("#efSave");
        btn.disabled = true;
        try {
          if (isNew) {
            const id = el.querySelector("#efId").value.trim();
            if (id) body.id = id;
            const res = await adminSend("/api/admin/entries", "POST", body);
            closeModal();
            toast(`已新增词素 ${res.id}`);
            S.detailCache.clear();
            loadCenter("entry", res.id, { reset: true, select: `entry:${res.id}` });
          } else {
            await adminSend(`/api/admin/entries/${encodeURIComponent(n.id)}`, "PATCH", body);
            closeModal();
            toast("词素已更新");
            S.detailCache.delete(n.key);
            refreshNode(n.key);
            loadCenter(S.opts.kind, S.opts.id, { reset: true, select: n.key });
          }
        } catch (e) {
          err.hidden = false;
          err.textContent = e.message;
          btn.disabled = false;
        }
      });
    });
  }

  /* ---------------- 单词表单 ---------------- */

  function openWordForm(node) {
    const isNew = !node;
    const n = node || {};
    const parts = isNew ? [] : (n.parts || []).map((p) => ({ surface: p.s, morpheme_id: p.id || "" }));
    openModal(`
      <div class="gm-head"><h3>${isNew ? "新增单词" : "编辑单词"}</h3><button type="button" data-close>×</button></div>
      <p class="gm-note">切分片段拼接必须与单词完全一致；每段可绑定库内词素，也可留空作为连接成分。</p>
      <div class="gm-grid">
        <div class="gm-field"><label>单词</label><input id="wfWord" value="${esc(isNew ? "" : n.form || n.label)}" ${isNew ? "" : "readonly"} placeholder="transfer" /></div>
        <div class="gm-field"><label>词性 pos</label><input id="wfPos" value="${esc(isNew ? "" : n.pos || "")}" placeholder="v. / n. / adj." /></div>
        <div class="gm-field"><label>核心词根 root_id</label><input id="wfRoot" value="${esc(isNew ? "" : n.root || "")}" placeholder="fer" /></div>
        <div class="gm-field"><label>中文释义</label><input id="wfGloss" value="${esc(isNew ? "" : n.meaning || "")}" placeholder="转移；换乘" /></div>
      </div>
      <div class="gm-field wide" style="margin-top:14px">
        <label>构词切分</label>
        <div class="gm-parts" id="wfParts"></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px">
          <button type="button" class="tool-btn" id="wfAddPart">＋ 连接成分</button>
          <input id="wfSearch" placeholder="搜索词素后添加…" style="flex:1;min-width:150px;border:1px solid var(--line);background:var(--panel);color:var(--text);padding:7px 9px;font-size:12px;outline:0" />
        </div>
        <div class="gm-target-list" id="wfSuggest" hidden></div>
        <div class="gm-part-hint">左侧填 surface（单词里的实际拼写），右侧填词素 ID；留空即连接成分。</div>
      </div>
      <div class="gm-error" id="wfErr" hidden></div>
      <div class="gm-foot">
        <button type="button" class="btn ghost" data-close>取消</button>
        <button type="button" class="btn" id="wfSave">${isNew ? "创建" : "保存"}</button>
      </div>`,
    (el) => {
      el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
      const rows = el.querySelector("#wfParts");
      const drawRows = () => {
        rows.innerHTML = parts.map((p, i) => `
          <div class="gm-part-row">
            <input data-i="${i}" data-f="surface" value="${esc(p.surface)}" placeholder="surface" />
            <input data-i="${i}" data-f="morpheme_id" value="${esc(p.morpheme_id || "")}" placeholder="词素 ID（可空）" />
            <button type="button" data-i="${i}" data-del="1" title="删除这一段">×</button>
          </div>`).join("");
        rows.querySelectorAll("input").forEach((inp) => {
          inp.addEventListener("input", () => {
            const i = Number(inp.dataset.i);
            parts[i][inp.dataset.f] = inp.value;
          });
        });
        rows.querySelectorAll("[data-del]").forEach((b) => {
          b.addEventListener("click", () => { parts.splice(Number(b.dataset.i), 1); drawRows(); });
        });
      };
      drawRows();
      el.querySelector("#wfAddPart").addEventListener("click", () => { parts.push({ surface: "", morpheme_id: "" }); drawRows(); });

      const sug = el.querySelector("#wfSuggest");
      const sInput = el.querySelector("#wfSearch");
      let timer = null;
      sInput.addEventListener("input", () => {
        clearTimeout(timer);
        const q = sInput.value.trim();
        if (!q) { sug.hidden = true; sug.innerHTML = ""; return; }
        timer = setTimeout(async () => {
          try {
            const res = await apiGet(`/api/graph/search?q=${encodeURIComponent(q)}&limit=8`);
            const items = (res.nodes || []).filter((x) => x.kind === "entry");
            if (!items.length) { sug.hidden = true; return; }
            sug.innerHTML = items.map((x) => `
              <div class="gm-target" data-id="${esc(x.id)}" data-form="${esc(String(x.form || "").replace(/^-+|-+$/g, ""))}">
                <b>${esc(x.label)}</b><span>${esc(x.meaning || "")}</span><em>${esc(TYPE_ZH[x.type] || "")}</em>
              </div>`).join("");
            sug.hidden = false;
            sug.querySelectorAll(".gm-target").forEach((t) => t.addEventListener("click", () => {
              parts.push({ surface: t.dataset.form, morpheme_id: t.dataset.id });
              drawRows();
              sug.hidden = true;
              sInput.value = "";
            }));
          } catch { sug.hidden = true; }
        }, 220);
      });

      const err = el.querySelector("#wfErr");
      el.querySelector("#wfSave").addEventListener("click", async () => {
        const word = el.querySelector("#wfWord").value.trim().toLowerCase();
        const body = {
          pos: el.querySelector("#wfPos").value.trim(),
          gloss_zh: el.querySelector("#wfGloss").value.trim(),
          root_id: el.querySelector("#wfRoot").value.trim() || null,
        };
        const cleaned = parts.filter((p) => p.surface);

        if (!word) {
          err.hidden = false; err.textContent = "单词不能为空"; return;
        }
        if (cleaned.length && cleaned.map((p) => p.surface).join("").toLowerCase() !== word) {
          err.hidden = false;
          err.textContent = `切分拼接为「${cleaned.map((p) => p.surface).join("")}」，与单词「${word}」不一致`;
          return;
        }
        const btn = el.querySelector("#wfSave");
        btn.disabled = true;
        try {
          if (isNew) {
            await adminSend("/api/admin/words", "POST", Object.assign({ word }, body, {
              parts: cleaned.map((p) => ({ surface: p.surface, morpheme_id: p.morpheme_id || null })),
            }));
            closeModal();
            toast(`已新增单词 ${word}`);
            S.detailCache.clear();
            loadCenter("word", word, { reset: true });
          } else {
            await adminSend(`/api/admin/words/${encodeURIComponent(n.id)}`, "PATCH", body);
            if (cleaned.length) {
              await adminSend(`/api/admin/words/${encodeURIComponent(n.id)}/parts`, "PUT", {
                parts: cleaned.map((p) => ({ surface: p.surface, morpheme_id: p.morpheme_id || null })),
                root_id: body.root_id,
              });
            }
            closeModal();
            toast("单词已更新");
            S.detailCache.delete(n.key);
            loadCenter("word", n.id, { reset: false, select: n.key });
          }
        } catch (e) {
          err.hidden = false;
          err.textContent = e.message;
          btn.disabled = false;
        }
      });
    });
  }

  /* ---------------- 关系表单 ---------------- */

  function openEdgeForm(node, edge) {
    const isNew = !edge;
    const src = node || null;
    let target = null;
    openModal(`
      <div class="gm-head"><h3>${isNew ? "添加人工关系" : "编辑人工关系"}</h3><button type="button" data-close>×</button></div>
      <p class="gm-note">${isNew
        ? `从「${esc(src ? src.label : "")}」连一条人工关系到另一个词素或单词。人工关系独立于构词数据，可随时删除。`
        : "修改关系的类型、标签或备注。"}</p>
      ${isNew ? `
      <div class="gm-field wide">
        <label>目标节点</label>
        <input id="gfSearch" placeholder="搜索词根、词缀或单词…" autocomplete="off" />
        <div class="gm-target-list" id="gfList" hidden></div>
        <small>选中后会显示在下方。</small>
        <div id="gfPicked" style="margin-top:10px"></div>
      </div>` : ""}
      <div class="gm-grid" style="margin-top:14px">
        <div class="gm-field"><label>关系类型</label>
          <select id="gfRel">${REL_OPTIONS.map(([v, t]) => `<option value="${v}" ${edge && edge.rel === v ? "selected" : ""}>${t}</option>`).join("")}</select>
        </div>
        <div class="gm-field"><label>标签（可选）</label><input id="gfLabel" value="${esc(edge ? edge.label || "" : "")}" placeholder="留空则用关系类型名" /></div>
        <div class="gm-field wide"><label>备注</label><textarea id="gfNote" placeholder="记录依据或需要核对的地方">${esc(edge ? edge.note || "" : "")}</textarea></div>
      </div>
      <div class="gm-error" id="gfErr" hidden></div>
      <div class="gm-foot">
        <button type="button" class="btn ghost" data-close>取消</button>
        <button type="button" class="btn" id="gfSave">${isNew ? "创建关系" : "保存"}</button>
      </div>`,
    (el) => {
      el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
      const err = el.querySelector("#gfErr");
      if (isNew) {
        const input = el.querySelector("#gfSearch");
        const list = el.querySelector("#gfList");
        const picked = el.querySelector("#gfPicked");
        let timer = null;
        input.addEventListener("input", () => {
          clearTimeout(timer);
          const q = input.value.trim();
          if (!q) { list.hidden = true; return; }
          timer = setTimeout(async () => {
            try {
              const res = await apiGet(`/api/graph/search?q=${encodeURIComponent(q)}&limit=10`);
              const items = res.nodes || [];
              if (!items.length) {
                list.innerHTML = `<div class="gm-target"><span>没有匹配的节点，试试更短的词</span></div>`;
                list.hidden = false;
                return;
              }
              list.innerHTML = items.map((x) => `
                <div class="gm-target" data-kind="${esc(x.kind)}" data-id="${esc(x.id)}" data-key="${esc(x.key)}" data-label="${esc(x.label)}" data-type="${esc(x.type)}">
                  <b>${esc(x.label)}</b><span>${esc(x.meaning || "")}</span><em>${esc(TYPE_ZH[x.type] || "")}</em>
                </div>`).join("");
              list.hidden = false;
              list.querySelectorAll(".gm-target").forEach((t) => t.addEventListener("click", () => {
                if (src && t.dataset.key === src.key) { err.hidden = false; err.textContent = "不能连到自己"; return; }
                target = { kind: t.dataset.kind, id: t.dataset.id, key: t.dataset.key, label: t.dataset.label, type: t.dataset.type };
                picked.innerHTML = `<span class="gp-badge gold">已选</span> <b style="font-family:var(--serif);color:var(--gold-2);font-size:16px">${esc(target.label)}</b> <span style="font-size:11px;color:var(--muted)">${esc(TYPE_ZH[target.type] || "")}</span>`;
                list.hidden = true;
                input.value = target.label;
              }));
            } catch { list.hidden = true; }
          }, 220);
        });
      }
      el.querySelector("#gfSave").addEventListener("click", async () => {
        const body = {
          rel: el.querySelector("#gfRel").value,
          label: el.querySelector("#gfLabel").value.trim(),
          note: el.querySelector("#gfNote").value.trim(),
        };
        const btn = el.querySelector("#gfSave");
        btn.disabled = true;
        try {
          if (isNew) {
            if (!target) throw new Error("请先选择目标节点");
            const [srcKind, srcId] = splitKey(src.key);
            await adminSend("/api/admin/graph/edges", "POST", Object.assign({}, body, {
              src_kind: srcKind, src_id: srcId, dst_kind: target.kind, dst_id: target.id,
            }));
            closeModal();
            toast("关系已创建");
            S.detailCache.clear();
            loadCenter(S.opts.kind, S.opts.id, { reset: true, select: src.key });
          } else {
            await adminSend(`/api/admin/graph/edges/${edge.id}`, "PATCH", body);
            closeModal();
            toast("关系已更新");
            S.detailCache.clear();
            loadCenter(S.opts.kind, S.opts.id, { reset: false, select: S.selected });
          }
        } catch (e) {
          err.hidden = false;
          err.textContent = e.message;
          btn.disabled = false;
        }
      });
    });
  }

  function editEdge(id) {
    const e = Array.from(S.edges.values()).find((x) => x.manual && x.id === id);
    if (!e) return;
    openEdgeForm(null, e);
  }

  async function deleteEdge(id) {
    confirmDialog({
      title: "删除这条关系？",
      note: "只删除人工关系，不影响单词切分与词源数据。",
      okText: "删除关系",
      danger: true,
      onConfirm: async () => {
        await adminSend(`/api/admin/graph/edges/${id}`, "DELETE");
        toast("关系已删除");
        S.detailCache.clear();
        loadCenter(S.opts.kind, S.opts.id, { reset: false, select: S.selected });
      },
    });
  }

  /* ---------------- 删除节点 ---------------- */

  async function deleteNode(node) {
    const isWord = node.kind === "word";
    let detail = S.detailCache.get(node.key);
    if (!detail) {
      try { detail = await apiGet(`/api/graph/node/${node.kind}/${encodeURIComponent(node.id)}`); S.detailCache.set(node.key, detail); } catch {}
    }
    const refs = !isWord && detail ? detail.words_total || 0 : 0;
    const note = isWord
      ? "删除单词会连同它的切分一起移除，相关词素的词族计数会重算。此操作不可撤销。"
      : refs
        ? `有 ${num(refs)} 个单词使用这个词素。确认删除会同时删除这些单词及其切分、原文依据与人工关系。此操作不可撤销。`
        : "该词素暂未被单词使用。删除会一并移除它的原文依据与人工关系。";
    confirmDialog({
      title: `删除「${node.label}」？`,
      note,
      okText: refs || isWord ? "确认删除" : "删除词素",
      danger: true,
      onConfirm: async () => {
        const path = `/api/admin/${isWord ? "words" : "entries/" + encodeURIComponent(node.id)}${isWord ? "/" + encodeURIComponent(node.id) : (refs ? "?force=1" : "")}`;
        const res = await adminSend(path, "DELETE");
        toast(isWord ? "单词已删除" : `词素已删除${res && res.removed_words ? `，连带 ${res.removed_words} 个单词` : ""}`);
        S.detailCache.clear();
        S.selected = null;
        S.hood = null;
        if (S.centerKey === node.key) {
          const fallback = S.nodeList.find((n) => n.key !== node.key && n.kind === "entry");
          location.hash = fallback
            ? `#/graph/entry/${encodeURIComponent(fallback.id)}`
            : "#/graph";
        } else {
          loadCenter(S.opts.kind, S.opts.id, { reset: true });
        }
      },
    });
  }

  function confirmDialog(opts) {
    openModal(`
      <div class="gm-head"><h3>${esc(opts.title || "确认操作")}</h3><button type="button" data-close>×</button></div>
      <p class="gm-note">${esc(opts.note || "")}</p>
      <div class="gm-error" id="cfErr" hidden></div>
      <div class="gm-foot">
        <button type="button" class="btn ghost" data-close>取消</button>
        <button type="button" class="btn ${opts.danger ? "" : ""}" id="cfOk" style="${opts.danger ? "border-color:rgba(196,122,106,.6);color:var(--danger)" : ""}">${esc(opts.okText || "确认")}</button>
      </div>`,
    (el) => {
      el.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
      const err = el.querySelector("#cfErr");
      el.querySelector("#cfOk").addEventListener("click", async () => {
        const btn = el.querySelector("#cfOk");
        btn.disabled = true;
        try {
          await opts.onConfirm();
          closeModal();
        } catch (e) {
          err.hidden = false;
          err.textContent = e.message;
          btn.disabled = false;
        }
      });
    });
  }

  function refreshNode(key) {
    if (!S.rootEl) return;
    S.detailCache.delete(key);
  }

  /* ---------------- 搜索 ---------------- */

  function initSearch(container) {
    const input = container.querySelector("#graphSearch");
    const box = container.querySelector("#graphSuggest");
    const signal = S.ac.signal;
    let timer = null;
    let items = [];
    let active = -1;

    const close = () => { box.hidden = true; box.innerHTML = ""; active = -1; };

    input.addEventListener("input", () => {
      clearTimeout(timer);
      const q = input.value.trim();
      if (!q) { close(); return; }
      timer = setTimeout(async () => {
        try {
          const res = await apiGet(`/api/graph/search?q=${encodeURIComponent(q)}&limit=14`);
          items = res.nodes || [];
          if (!S.mounted) return;
          if (!items.length) {
            box.innerHTML = `<div class="gs-row"><span>没有找到「${esc(q)}」</span></div>`;
            box.hidden = false;
            return;
          }
          box.innerHTML = items.map((x, i) => `
            <div class="gs-row" data-i="${i}" data-kind="${esc(x.kind)}" data-id="${esc(x.id)}">
              <b>${esc(x.label)}</b>
              <span>${esc(x.meaning || x.pos || "")}</span>
              <em>${esc(TYPE_ZH[x.type] || "")}</em>
            </div>`).join("");
          box.hidden = false;
          active = -1;
        } catch {
          close();
        }
      }, 220);
    }, { signal });

    input.addEventListener("keydown", (ev) => {
      if (box.hidden) {
        if (ev.key === "Enter" && input.value.trim()) {
          apiGet(`/api/graph/search?q=${encodeURIComponent(input.value.trim())}&limit=1`)
            .then((res) => {
              const first = (res.nodes || [])[0];
              if (first) { close(); loadCenter(first.kind, first.id, { reset: true, select: first.key }); }
              else toast("没有匹配的节点");
            }).catch(() => {});
        }
        return;
      }
      const rows = Array.from(box.querySelectorAll(".gs-row"));
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        active = Math.min(rows.length - 1, active + 1);
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        active = Math.max(0, active - 1);
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        const row = rows[active >= 0 ? active : 0];
        if (row) row.click();
      } else if (ev.key === "Escape") {
        close();
      }
      rows.forEach((r, i) => r.classList.toggle("on", i === active));
    }, { signal });

    box.addEventListener("click", (ev) => {
      const row = ev.target.closest(".gs-row[data-id]");
      if (!row) return;
      close();
      const kind = row.dataset.kind;
      const id = row.dataset.id;
      loadCenter(kind, id, { reset: true, select: `${kind}:${id}` });
    }, { signal });

    document.addEventListener("click", (ev) => {
      if (!S.mounted) return;
      if (ev.target.closest(".graph-search")) return;
      close();
    }, { signal });
  }

  /* ---------------- 对外 ---------------- */
  window.EtymoGraph = {
    mount,
    unmount,
    // 调试用：读取当前画布节点与视图，便于自动化核对
    debug: () => ({
      nodes: S.nodeList.map((n) => ({ key: n.key, label: n.label, x: n.x, y: n.y, r: n.r })),
      view: { x: S.view.x, y: S.view.y, k: S.view.k },
      center: S.centerKey,
      selected: S.selected,
      alpha: S.alpha,
      w: S.W,
      h: S.H,
    }),
    screenOf: (key) => {
      const n = S.nodes.get(key);
      if (!n) return null;
      const canvas = S.canvas;
      const rect = canvas.getBoundingClientRect();
      const p = worldToScreen(n.x, n.y);
      return { x: rect.left + p.x, y: rect.top + p.y, r: n.r * S.view.k };
    },
  };
})();
