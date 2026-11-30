/* ============================================================
   词源图谱 · 后台管理
   无框架、无构建。所有写操作都直接落到 SQLite。
   ============================================================ */
(() => {
  "use strict";

  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const BASE = location.protocol === "file:" || location.port !== "8000" ? "http://127.0.0.1:8000" : "";

  const state = {
    tab: "overview",
    token: localStorage.getItem("etym_admin_token") || "",
    catalog: null,
    filters: {
      entries: { type: "", status: "", q: "" },
      sources: { tier: "", status: "", q: "" },
      research: { status: "", q: "" },
    },
    jobsTimer: null,
  };

  const esc = (v) =>
    String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (n) => Number(n || 0).toLocaleString("zh-CN");
  const date = (s) => (s ? String(s).slice(0, 16) : "—");
  const typeZh = (t) => ({ letter: "字母", root: "词根", prefix: "前缀", suffix: "后缀" }[t] || t || "");
  const statusZh = (s) => ({ published: "已发布", draft: "草稿", rejected: "已退回" }[s] || s || "—");
  const tierZh = (t) => ({ official: "官方", academic: "学术", community: "社区 · 非官方", web: "网络 · 未核实" }[t] || "未分级");
  const confZh = (c) => ({ high: "高", medium: "中", low: "低" }[c] || "—");

  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("on");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("on"), 2400);
  }

  async function api(path, { method = "GET", body = null } = {}) {
    const headers = { Accept: "application/json" };
    if (body) headers["Content-Type"] = "application/json";
    if (state.token) headers["X-Admin-Token"] = state.token;
    const res = await fetch(BASE + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
    if (res.status === 401) {
      openTokenDrawer();
      throw new Error("需要访问令牌");
    }
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        detail = j.detail || detail;
      } catch (e) {}
      throw new Error(detail);
    }
    return res.json();
  }

  /* ---------------- 抽屉 ---------------- */
  function openDrawer(kicker, title, html) {
    $("#drawerKicker").textContent = kicker;
    $("#drawerTitle").textContent = title;
    $("#drawerBody").innerHTML = html;
    $("#drawer").classList.add("on");
    $("#drawer").setAttribute("aria-hidden", "false");
    $("#drawerMask").classList.add("on");
  }
  function closeDrawer() {
    $("#drawer").classList.remove("on");
    $("#drawer").setAttribute("aria-hidden", "true");
    $("#drawerMask").classList.remove("on");
  }
  $("#drawerClose").onclick = closeDrawer;
  $("#drawerMask").onclick = closeDrawer;
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeDrawer();
  });

  function openTokenDrawer() {
    openDrawer(
      "ACCESS",
      "访问令牌",
      `<p class="drawer-note">仅当后端设置了环境变量 <code>ADMIN_TOKEN</code> 时需要填写。默认本机运行无需令牌，直接留空保存即可。</p>
       <label class="field"><span>X-Admin-Token</span><input class="input" id="tokenInput" value="${esc(state.token)}" placeholder="留空表示不使用" /></label>
       <div class="drawer-actions"><button class="btn gold" id="tokenSave">保存</button></div>`
    );
    $("#tokenSave").onclick = () => {
      state.token = $("#tokenInput").value.trim();
      localStorage.setItem("etym_admin_token", state.token);
      closeDrawer();
      toast("令牌已保存");
      render();
    };
  }
  $("#tokenBtn").onclick = openTokenDrawer;

  /* ---------------- 概览 ---------------- */
  async function renderOverview() {
    const d = await api("/api/admin/overview");
    state.ai = d.ai;
    setAiPill(d.ai);
    const entries = Object.values(d.entries || {}).reduce((a, b) => a + b, 0);
    const tierTotal = Object.values(d.tiers || {}).reduce((a, b) => a + b, 0) || 1;
    const tierRows = Object.entries(d.tiers || {})
      .map(
        ([k, v]) => `<div class="tier-bar"><div class="tb-top"><span>${esc(tierZh(k))}</span><span>${num(v)}</span></div><div class="tb-track"><div class="tb-fill" style="width:${Math.round((v / tierTotal) * 100)}%"></div></div></div>`
      )
      .join("");
    const jobRows = (d.jobs || [])
      .map(
        (j) => `<div class="job-line"><span>#${j.id} · ${esc(j.kind)} · ${esc(j.query || "")}</span><span class="progress">${j.done}/${j.total} · ${esc(j.status)}</span></div>`
      )
      .join("");
    const logRows = (d.logs || [])
      .slice(0, 8)
      .map(
        (l) => `<div class="mini-row"><span>${esc(l.action)} · ${esc(l.target)}</span><span>${esc(date(l.created_at))}</span></div>`
      )
      .join("");

    $("#content").innerHTML = `
      <div class="page-head">
        <div>
          <div class="kicker">Overview</div>
          <h1>词源档案 · 控制台</h1>
          <div class="sub">${entries} 个词素条目 · ${num(d.words)} 个单词 · ${num(d.sources)} 条信息源 · ${num(d.research)} 条网络探源</div>
        </div>
        <div class="actions">
          <button class="btn gold" data-go="expand">批量探源</button>
          <button class="btn" data-go="research">审核草稿</button>
        </div>
      </div>

      <div class="stats">
        <div class="stat"><div class="s-label">Morphemes</div><div class="s-num">${num(entries)}</div><div class="s-note">26 字母 · 67 词根 · 36 词缀</div></div>
        <div class="stat"><div class="s-label">Words</div><div class="s-num">${num(d.words)}</div><div class="s-note">已进入词族的正式词条</div></div>
        <div class="stat"><div class="s-label">Sources</div><div class="s-num">${num(d.sources)}</div><div class="s-note">每条都带原文与可核对链接</div></div>
        <div class="stat"><div class="s-label">Drafts</div><div class="s-num">${num(d.research)}</div><div class="s-note">${d.ai ? "AI 总结已启用" : "未配置 AI · 仅存原文"}</div></div>
      </div>

      <div class="overview-grid">
        <div class="panel">
          <div class="panel-head"><h2>来源性质分布</h2><span class="hint">非官方来源会被前台显式标注</span></div>
          <div class="tier-bars">
            ${tierRows || `<div class="empty">暂无来源</div>`}
            <div class="drawer-note" style="margin-top:26px">社区编纂（Wiktionary / Wikipedia）与一般网络来源都会在页面上标注「非官方」，并保留原始页面链接，读者可逐条核对。</div>
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><h2>最近任务</h2><span class="hint">后台线程 · 限速 1.2s</span></div>
          <div class="mini-list">${jobRows || `<div class="empty">暂无任务</div>`}</div>
          <div class="panel-head" style="border-top:1px solid var(--line)"><h2>最近操作</h2></div>
          <div class="mini-list">${logRows || `<div class="empty">暂无操作</div>`}</div>
        </div>
      </div>`;
    $$("[data-go]").forEach((b) => (b.onclick = () => switchTab(b.dataset.go)));
    renderFx();
  }

  function setAiPill(ai) {
    const el = $("#aiPill");
    el.textContent = ai ? "AI 总结 · 已启用" : "AI 总结 · 未配置";
    el.className = "pill " + (ai ? "on" : "off");
  }
  function renderFx() {
    $$(".stat").forEach((el, i) => {
      el.style.opacity = 0;
      el.style.transform = "translateY(8px)";
      setTimeout(() => {
        el.style.transition = ".5s cubic-bezier(.2,.7,.2,1)";
        el.style.opacity = 1;
        el.style.transform = "none";
      }, i * 60);
    });
  }

  /* ---------------- 词源条目 ---------------- */
  async function loadEntries() {
    const f = state.filters.entries;
    const qs = new URLSearchParams({ limit: "1000" });
    if (f.type) qs.set("type", f.type);
    if (f.status) qs.set("status", f.status);
    if (f.q) qs.set("q", f.q);
    const rows = await api("/api/admin/entries?" + qs.toString());
    $("#entryBody").innerHTML = rows.length
      ? rows
          .map(
            (e) => `<tr class="row" data-entry="${esc(e.id)}">
              <td><div class="mono">${esc(e.form)}</div><span class="sub">${esc(e.display || e.id)}</span></td>
              <td><span class="tag ${esc(e.type)}">${esc(typeZh(e.type))}</span>${e.uncertain ? ` <span class="tag warn">存疑</span>` : ""}</td>
              <td>${esc(e.meaning_zh || "")}</td>
              <td>${num(e.family_count)}</td>
              <td><span class="tag ${e.status === "draft" ? "warn" : "ok"}">${esc(statusZh(e.status))}</span></td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="5"><div class="empty">没有匹配的条目</div></td></tr>`;
    $$("[data-entry]").forEach((tr) => (tr.onclick = () => openEntry(tr.dataset.entry)));
  }

  async function renderEntries() {
    $("#content").innerHTML = `
      <div class="page-head">
        <div><div class="kicker">Morphemes</div><h1>词源条目</h1><div class="sub">字母、词根、前缀、后缀 —— 每个条目的原文依据都可追溯</div></div>
        <div class="actions"><button class="btn" data-go="sources">查看信息源</button></div>
      </div>
      <div class="filters">
        <select class="select" id="fType">
          <option value="">全部类型</option>
          ${["letter", "root", "prefix", "suffix"].map((t) => `<option value="${t}" ${state.filters.entries.type === t ? "selected" : ""}>${typeZh(t)}</option>`).join("")}
        </select>
        <select class="select" id="fStatus">
          <option value="">全部状态</option>
          ${["published", "draft", "rejected"].map((s) => `<option value="${s}" ${state.filters.entries.status === s ? "selected" : ""}>${statusZh(s)}</option>`).join("")}
        </select>
        <input class="input search" id="fQ" placeholder="搜索字形 / 释义 / 词源形式" value="${esc(state.filters.entries.q)}" />
        <span class="hint" id="entryCount"></span>
      </div>
      <div class="panel" style="margin-top:16px"><div class="panel-body flush table-wrap">
        <table><thead><tr><th>字形</th><th>类型</th><th>中文含义</th><th>词族</th><th>状态</th></tr></thead>
        <tbody id="entryBody"><tr><td colspan="5"><div class="empty">读取中…</div></td></tr></tbody></table>
      </div></div>`;
    $("#fType").onchange = (e) => { state.filters.entries.type = e.target.value; loadEntries(); };
    $("#fStatus").onchange = (e) => { state.filters.entries.status = e.target.value; loadEntries(); };
    let t;
    $("#fQ").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { state.filters.entries.q = e.target.value.trim(); loadEntries(); }, 260); };
    $$("[data-go]").forEach((b) => (b.onclick = () => switchTab(b.dataset.go)));
    await loadEntries();
    $("#entryCount").textContent = `${$("#entryBody").querySelectorAll("tr.row").length} 条`;
  }

  async function openEntry(id) {
    try {
      const d = await api("/api/admin/entry/" + encodeURIComponent(id) + "/detail");
      const front =
        d.type === "letter" ? `/#/letter/${encodeURIComponent(d.id)}` : d.type === "root" ? `/#/root/${encodeURIComponent(d.id)}` : `/#/affix/${encodeURIComponent(d.id)}`;
      const evs = (d.evidence || [])
        .map(
          (ev) => `<div class="mini-row" style="align-items:flex-start">
            <div style="min-width:0"><b>${esc(ev.label || "来源")}</b><div class="drawer-note" style="margin-top:4px">${esc(ev.site)} · ${esc(ev.page)} · ${esc(ev.tier_label)}</div></div>
            <a class="link" href="${esc(ev.link)}" target="_blank" rel="noopener">核对 ↗</a>
          </div>`
        )
        .join("");
      openDrawer(
        "MORPHEME",
        d.form,
        `<div class="meta-grid">
          <div class="meta-cell"><div class="k">ID</div><div class="v">${esc(d.id)}</div></div>
          <div class="meta-cell"><div class="k">类型</div><div class="v">${esc(typeZh(d.type))}</div></div>
          <div class="meta-cell"><div class="k">语言</div><div class="v">${esc(d.language || "—")}</div></div>
          <div class="meta-cell"><div class="k">词族</div><div class="v">${num(d.family_count)} 词</div></div>
        </div>
        <label class="field"><span>中文含义</span><textarea class="textarea" id="eMeaning">${esc(d.meaning_zh || "")}</textarea></label>
        <label class="field"><span>词源说明（中文）</span><textarea class="textarea" id="eOrigin" style="min-height:160px">${esc(d.origin_zh || "")}</textarea></label>
        <div class="form-grid">
          <label class="field"><span>状态</span><select class="select" id="eStatus">
            ${["published", "draft", "rejected"].map((s) => `<option value="${s}" ${d.status === s ? "selected" : ""}>${statusZh(s)}</option>`).join("")}
          </select></label>
          <label class="field"><span>学界存疑</span><select class="select" id="eUncertain">
            <option value="0" ${!d.uncertain ? "selected" : ""}>否</option><option value="1" ${d.uncertain ? "selected" : ""}>是</option>
          </select></label>
        </div>
        <div class="drawer-actions"><button class="btn gold" id="eSave">保存修改</button><a class="btn" href="${front}" target="_blank">前台查看 ↗</a></div>
        <div class="drawer-section"><div class="kicker">Sources · ${(d.evidence || []).length}</div><div class="mini-list">${evs || `<div class="empty">暂无来源</div>`}</div></div>`
      );
      $("#eSave").onclick = async () => {
        try {
          await api("/api/admin/entries/" + encodeURIComponent(id), {
            method: "PATCH",
            body: {
              meaning_zh: $("#eMeaning").value,
              origin_zh: $("#eOrigin").value,
              status: $("#eStatus").value,
              uncertain: Number($("#eUncertain").value),
            },
          });
          toast("条目已保存");
          closeDrawer();
          if (state.tab === "entries") loadEntries();
        } catch (e) { toast(e.message); }
      };
    } catch (e) { toast(e.message); }
  }

  /* ---------------- 信息源 ---------------- */
  async function loadSources() {
    const f = state.filters.sources;
    const qs = new URLSearchParams({ limit: "1000" });
    if (f.tier) qs.set("tier", f.tier);
    if (f.status) qs.set("status", f.status);
    if (f.q) qs.set("q", f.q);
    const rows = await api("/api/admin/sources?" + qs.toString());
    state.sources = rows;
    $("#sourceBody").innerHTML = rows.length
      ? rows
          .map(
            (s) => `<tr class="row" data-source="${s.id}">
              <td><div class="strong">${esc(s.entry_form || s.entry_id)}</div><span class="sub">${esc(s.entry_id)} · ${esc(typeZh(s.entry_type))}</span></td>
              <td><div class="strong">${esc(s.label || "来源")}</div><span class="sub">${esc(s.site)} / ${esc(s.page)}</span><span class="tag ${s.tier === "community" || s.tier === "web" ? "warn" : "gold"}" style="margin-top:6px">${esc(tierZh(s.tier))}</span></td>
              <td><span class="tag ${s.status === "rejected" ? "bad" : "ok"}">${esc(statusZh(s.status))}</span></td>
              <td><span class="clip">${esc(s.quote || "")}</span></td>
              <td><a class="link" href="${esc(s.link)}" target="_blank" rel="noopener">原文 ↗</a></td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="5"><div class="empty">没有匹配的信息源</div></td></tr>`;
    $$("[data-source]").forEach((tr) => (tr.onclick = (e) => { if (e.target.closest("a")) return; openSource(Number(tr.dataset.source)); }));
  }

  async function renderSources() {
    if (!state.catalog) state.catalog = await api("/api/admin/catalog");
    $("#content").innerHTML = `
      <div class="page-head">
        <div><div class="kicker">Evidence</div><h1>信息源</h1><div class="sub">所有原文、站点、链接、来源性质与审核状态统一入库</div></div>
        <div class="actions"><button class="btn gold" id="addSource">＋ 新增来源</button></div>
      </div>
      <div class="filters">
        <select class="select" id="sTier">
          <option value="">全部性质</option>
          ${["official", "academic", "community", "web"].map((t) => `<option value="${t}" ${state.filters.sources.tier === t ? "selected" : ""}>${tierZh(t)}</option>`).join("")}
        </select>
        <select class="select" id="sStatus">
          <option value="">全部状态</option>
          ${["published", "draft", "rejected"].map((s) => `<option value="${s}" ${state.filters.sources.status === s ? "selected" : ""}>${statusZh(s)}</option>`).join("")}
        </select>
        <input class="input search" id="sQ" placeholder="搜索词素 / 站点 / 原文" value="${esc(state.filters.sources.q)}" />
        <span class="hint" id="sourceCount"></span>
      </div>
      <div class="panel" style="margin-top:16px"><div class="panel-body flush table-wrap">
        <table><thead><tr><th>词素</th><th>来源 / 性质</th><th>状态</th><th>原文摘录</th><th>链接</th></tr></thead>
        <tbody id="sourceBody"><tr><td colspan="5"><div class="empty">读取中…</div></td></tr></tbody></table>
      </div></div>`;
    $("#addSource").onclick = () => openSourceForm();
    $("#sTier").onchange = (e) => { state.filters.sources.tier = e.target.value; loadSources(); };
    $("#sStatus").onchange = (e) => { state.filters.sources.status = e.target.value; loadSources(); };
    let t;
    $("#sQ").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { state.filters.sources.q = e.target.value.trim(); loadSources(); }, 260); };
    await loadSources();
    $("#sourceCount").textContent = `${state.sources.length} 条`;
  }

  function sourceFields(s = {}, locked = false) {
    return `
      <label class="field"><span>所属词素 ID</span><input class="input" id="srcEntry" value="${esc(s.entry_id || "")}" list="entryList" placeholder="例如 fer / trans / tion" ${locked ? "readonly" : ""} />
        <datalist id="entryList">${(state.catalog || []).map((c) => `<option value="${esc(c.id)}">${esc(c.form)} · ${esc(c.meaning_zh || "")}</option>`).join("")}</datalist>
      </label>
      <div class="form-grid">
        <label class="field"><span>来源标签</span><input class="input" id="srcLabel" value="${esc(s.label || "")}" placeholder="如：维基词典 · 词源" /></label>
        <label class="field"><span>来源性质</span><select class="select" id="srcTier">
          ${["official", "academic", "community", "web"].map((t) => `<option value="${t}" ${ (s.tier || "web") === t ? "selected" : ""}>${tierZh(t)}</option>`).join("")}
        </select></label>
        <label class="field"><span>站点</span><input class="input" id="srcSite" value="${esc(s.site || "")}" placeholder="en.wiktionary.org" /></label>
        <label class="field"><span>页面名</span><input class="input" id="srcPage" value="${esc(s.page || "")}" placeholder="fer" /></label>
      </div>
      <label class="field"><span>原始链接（可留空，系统按站点/页面拼）</span><input class="input" id="srcUrl" value="${esc(s.url || "")}" placeholder="https://…" /></label>
      <label class="field"><span>原文摘录</span><textarea class="textarea" id="srcQuote" style="min-height:150px">${esc(s.quote || "")}</textarea></label>
      <div class="form-grid">
        <label class="field"><span>状态</span><select class="select" id="srcStatus">
          ${["published", "draft", "rejected"].map((x) => `<option value="${x}" ${(s.status || "published") === x ? "selected" : ""}>${statusZh(x)}</option>`).join("")}
        </select></label>
        <label class="field"><span>备注</span><input class="input" id="srcNote" value="${esc(s.note || "")}" placeholder="可选" /></label>
      </div>`;
  }

  async function openSourceForm() {
    if (!state.catalog) state.catalog = await api("/api/admin/catalog");
    openDrawer(
      "NEW SOURCE",
      "新增信息源",
      `${sourceFields()}
       <div class="drawer-note" style="margin-bottom:16px">没有官方授权词典时，请如实选择「社区 · 非官方」或「网络 · 未核实」。前台会据此显示徽章。</div>
       <div class="drawer-actions"><button class="btn gold" id="srcSave">保存并发布</button></div>`
    );
    $("#srcSave").onclick = async () => {
      try {
        await api("/api/admin/sources", {
          method: "POST",
          body: {
            entry_id: $("#srcEntry").value.trim(), label: $("#srcLabel").value.trim(), tier: $("#srcTier").value,
            site: $("#srcSite").value.trim(), page: $("#srcPage").value.trim(), url: $("#srcUrl").value.trim(),
            quote: $("#srcQuote").value.trim(), status: $("#srcStatus").value, note: $("#srcNote").value.trim(),
          },
        });
        toast("信息源已入库");
        closeDrawer();
        if (state.tab === "sources") renderSources();
      } catch (e) { toast(e.message); }
    };
  }

  function openSource(id) {
    const s = (state.sources || []).find((x) => x.id === id);
    if (!s) return;
    openDrawer(
      "SOURCE #" + s.id,
      s.entry_form || s.entry_id,
      `${sourceFields(s, true)}
       <div class="drawer-actions">
         <button class="btn gold" id="srcSave">保存修改</button>
         <button class="btn danger" id="srcDel">删除来源</button>
       </div>`
    );
    $("#srcSave").onclick = async () => {
      try {
        await api("/api/admin/sources/" + id, {
          method: "PATCH",
          body: {
            label: $("#srcLabel").value.trim(), tier: $("#srcTier").value, site: $("#srcSite").value.trim(),
            page: $("#srcPage").value.trim(), url: $("#srcUrl").value.trim(), quote: $("#srcQuote").value.trim(),
            status: $("#srcStatus").value, note: $("#srcNote").value.trim(),
          },
        });
        toast("来源已更新");
        closeDrawer();
        renderSources();
      } catch (e) { toast(e.message); }
    };
    $("#srcDel").onclick = async () => {
      if (!confirm("确定删除这条信息源？该操作会写入操作日志。")) return;
      try {
        await api("/api/admin/sources/" + id, { method: "DELETE" });
        toast("来源已删除");
        closeDrawer();
        renderSources();
      } catch (e) { toast(e.message); }
    };
  }

  /* ---------------- 探源记录 ---------------- */
  async function loadResearch() {
    const f = state.filters.research;
    const qs = new URLSearchParams({ limit: "500" });
    if (f.status) qs.set("status", f.status);
    if (f.q) qs.set("q", f.q);
    const rows = await api("/api/admin/research?" + qs.toString());
    $("#researchBody").innerHTML = rows.length
      ? rows
          .map(
            (r) => `<tr class="row" data-rid="${r.id}">
              <td><div class="strong">${esc(r.word)}</div><span class="sub">${esc(r.pos || "")} ${esc(r.gloss_zh || "")}</span></td>
              <td>${r.root_id ? `<span class="tag root">${esc(r.root_id)}</span>` : `<span class="tag">—</span>`}</td>
              <td><span class="tag ${r.confidence === "high" ? "ok" : r.confidence === "medium" ? "warn" : "bad"}">${esc(confZh(r.confidence))}</span></td>
              <td><span class="tag ${r.status === "published" ? "ok" : r.status === "rejected" ? "bad" : "warn"}">${esc(statusZh(r.status))}</span></td>
              <td><span class="clip">${esc(r.source_site)} / ${esc(r.source_page)}</span></td>
              <td>${esc(date(r.created_at))}</td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="6"><div class="empty">暂无探源记录</div></td></tr>`;
    $$("[data-rid]").forEach((tr) => (tr.onclick = () => openResearch(Number(tr.dataset.rid))));
  }

  async function renderResearch() {
    $("#content").innerHTML = `
      <div class="page-head">
        <div><div class="kicker">Research</div><h1>探源记录</h1><div class="sub">网络抓取的草稿先在这里校订，再决定是否收入正式词族</div></div>
        <div class="actions"><button class="btn gold" data-go="expand">新增探源</button></div>
      </div>
      <div class="filters">
        <select class="select" id="rStatus">
          <option value="">全部状态</option>
          ${["draft", "published", "rejected"].map((s) => `<option value="${s}" ${state.filters.research.status === s ? "selected" : ""}>${statusZh(s)}</option>`).join("")}
        </select>
        <input class="input search" id="rQ" placeholder="搜索单词 / 中文 / 原文" value="${esc(state.filters.research.q)}" />
        <span class="hint" id="researchCount"></span>
      </div>
      <div class="panel" style="margin-top:16px"><div class="panel-body flush table-wrap">
        <table><thead><tr><th>单词</th><th>词根</th><th>切分可信度</th><th>状态</th><th>来源</th><th>抓取时间</th></tr></thead>
        <tbody id="researchBody"><tr><td colspan="6"><div class="empty">读取中…</div></td></tr></tbody></table>
      </div></div>`;
    $("#rStatus").onchange = (e) => { state.filters.research.status = e.target.value; loadResearch(); };
    let t;
    $("#rQ").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { state.filters.research.q = e.target.value.trim(); loadResearch(); }, 260); };
    $$("[data-go]").forEach((b) => (b.onclick = () => switchTab(b.dataset.go)));
    await loadResearch();
    $("#researchCount").textContent = `${$("#researchBody").querySelectorAll("tr.row").length} 条`;
  }

  async function openResearch(id) {
    try {
      const r = await api("/api/admin/research/" + id);
      const morphs = (r.morphemes || [])
        .map((m) => `<span class="morph ${esc(m.type || "")}">${esc(m.surface)}${m.id ? ` · ${esc(m.id)}` : ""}</span>`)
        .join("");
      openDrawer(
        "RESEARCH #" + r.id,
        r.word,
        `<div class="meta-grid">
          <div class="meta-cell"><div class="k">来源</div><div class="v"><a class="link" href="${esc(r.source_link)}" target="_blank" rel="noopener">${esc(r.source_site)} / ${esc(r.source_page)} ↗</a></div></div>
          <div class="meta-cell"><div class="k">性质</div><div class="v">${esc(r.tier_label)}</div></div>
          <div class="meta-cell"><div class="k">状态</div><div class="v">${esc(statusZh(r.status))}</div></div>
          <div class="meta-cell"><div class="k">切分</div><div class="v">${esc(confZh(r.confidence))} · ${r.root_id ? "词根 " + esc(r.root_id) : "无匹配词根"}</div></div>
        </div>
        <div class="kicker">Source text</div>
        <blockquote class="quote">${esc(r.etymology_en || "（未抓到原文）")}</blockquote>
        <div class="kicker">Morphemes</div>
        <div class="morphs">${morphs || `<span class="drawer-note">未做强行切分</span>`}</div>
        <div class="form-grid">
          <label class="field"><span>词性</span><input class="input" id="rPos" value="${esc(r.pos || "")}" /></label>
          <label class="field"><span>中文释义</span><input class="input" id="rGloss" value="${esc(r.gloss_zh || "")}" /></label>
        </div>
        <label class="field"><span>中文词源说明（必须依据原文）</span><textarea class="textarea" id="rZh" style="min-height:170px">${esc(r.etymology_zh || r.summary_zh || "")}</textarea></label>
        <label class="field"><span>核心词根 ID</span><input class="input" id="rRoot" value="${esc(r.root_id || "")}" placeholder="留空表示不进入词族" /></label>
        <label class="field"><span>备注 / 不确定之处</span><textarea class="textarea" id="rNote" style="min-height:70px">${esc(r.note || "")}</textarea></label>
        <div class="drawer-actions">
          <button class="btn gold" id="rSave">保存草稿</button>
          <button class="btn" id="rPublish">审核发布</button>
          <button class="btn" id="rRetry">重新探源</button>
          <button class="btn danger" id="rReject">退回</button>
        </div>
        <div class="drawer-note" style="margin-top:16px">发布时只有能被词素切分完整还原、且核心词根存在于词库的单词才会进入正式词族；否则仅作为网络探源公开展示。</div>`
      );
      $("#rSave").onclick = async () => {
        try {
          await api("/api/admin/research/" + id, {
            method: "PATCH",
            body: { pos: $("#rPos").value, gloss_zh: $("#rGloss").value, etymology_zh: $("#rZh").value, root_id: $("#rRoot").value.trim() || null, note: $("#rNote").value },
          });
          toast("探源记录已保存");
          closeDrawer();
          loadResearch();
        } catch (e) { toast(e.message); }
      };
      $("#rPublish").onclick = async () => {
        try {
          const res = await api("/api/admin/research/" + id + "/publish", { method: "POST" });
          toast(res.published ? (res.added ? "已收入词族" : res.reason || "已发布") : res.reason || "未发布");
          closeDrawer();
          loadResearch();
        } catch (e) { toast(e.message); }
      };
      $("#rRetry").onclick = async () => {
        try {
          await api("/api/admin/research/" + id + "/retry", { method: "POST" });
          toast("已提交重新探源");
        } catch (e) { toast(e.message); }
      };
      $("#rReject").onclick = async () => {
        try {
          await api("/api/admin/research/" + id, { method: "PATCH", body: { status: "rejected" } });
          toast("已退回");
          closeDrawer();
          loadResearch();
        } catch (e) { toast(e.message); }
      };
    } catch (e) { toast(e.message); }
  }

  /* ---------------- AI 拓展 ---------------- */
  async function renderExpand() {
    const jobs = await api("/api/admin/jobs?limit=20");
    $("#content").innerHTML = `
      <div class="page-head">
        <div><div class="kicker">AI Expansion</div><h1>AI 拓展</h1><div class="sub">库外单词自动抓取可引用词源；单词表逐个查源，结果进入待审核草稿</div></div>
        <div class="actions"><button class="btn" data-go="research">查看草稿</button></div>
      </div>
      <div class="expand-grid">
        <div class="expand-box">
          <h2>单个单词</h2>
          <p>输入一个库外单词。系统会先查正式词库，再抓取 Wiktionary 英语词源章节。没有原文时不会生成任何推断。</p>
          <div style="display:flex;gap:10px;flex-wrap:wrap">
            <input class="input" id="xWord" placeholder="serendipity" style="flex:1;min-width:180px" />
            <button class="btn gold" id="xOne">探源</button>
          </div>
        </div>
        <div class="expand-box">
          <h2>单词表</h2>
          <p>每行一个，或用空格 / 逗号分隔，单次最多 200 个。任务在后台线程逐个抓取，默认间隔 1.2 秒以降低限流风险。</p>
          <textarea class="textarea" id="xList" placeholder="invisible&#10;deportation&#10;serendipity"></textarea>
          <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:14px">
            <label style="display:flex;gap:8px;align-items:center;font-size:11px;color:var(--faint)"><input type="checkbox" id="xAi" checked /> 允许 AI 总结（需后端配置 API Key）</label>
            <button class="btn gold" id="xBatch" style="margin-left:auto">开始批量探源</button>
          </div>
        </div>
      </div>
      <div class="panel">
        <div class="panel-head"><h2>任务队列</h2><span class="hint" id="jobHint">${jobs.some((j) => j.status === "running") ? "有任务运行中 · 自动刷新" : "空闲"}</span></div>
        <div class="panel-body flush table-wrap">
          <table style="min-width:640px"><thead><tr><th>ID</th><th>类型</th><th>目标</th><th>进度</th><th>状态</th><th>开始</th><th>结束</th></tr></thead>
          <tbody id="jobBody">${jobs
            .map(
              (j) => `<tr><td>#${j.id}</td><td>${esc(j.kind)}</td><td>${esc(j.query || "")}</td><td><span class="tag ${j.status === "done" ? "ok" : j.status === "error" ? "bad" : "warn"}">${j.done}/${j.total} · ${j.failed} 失败</span></td><td>${esc(j.status)}</td><td>${esc(date(j.created_at))}</td><td>${esc(date(j.finished_at))}</td></tr>`
            )
            .join("") || `<tr><td colspan="7"><div class="empty">暂无任务</div></td></tr>`}</tbody></table>
        </div>
      </div>`;
    $$("[data-go]").forEach((b) => (b.onclick = () => switchTab(b.dataset.go)));
    const submit = async (body, btn) => {
      btn.disabled = true;
      btn.textContent = "提交中…";
      try {
        const res = await api("/api/admin/expand", { method: "POST", body });
        toast(res.job_id ? `任务 #${res.job_id} 已启动` : res.message || "无需处理");
        switchTab("expand");
      } catch (e) {
        toast(e.message);
        btn.disabled = false;
      }
    };
    $("#xOne").onclick = () => {
      const word = $("#xWord").value.trim();
      if (!word) return toast("请输入单词");
      submit({ word, use_ai: $("#xAi").checked }, $("#xOne"));
    };
    $("#xBatch").onclick = () => {
      const words = $("#xList").value.trim();
      if (!words) return toast("请粘贴单词表");
      submit({ words, use_ai: $("#xAi").checked }, $("#xBatch"));
    };
    if (jobs.some((j) => j.status === "running")) {
      clearTimeout(state.jobsTimer);
      state.jobsTimer = setTimeout(() => {
        if (state.tab === "expand") renderExpand().catch(() => {});
      }, 2000);
    }
  }

  /* ---------------- 操作日志 ---------------- */
  async function renderLog() {
    const rows = await api("/api/admin/log?limit=200");
    $("#content").innerHTML = `
      <div class="page-head">
        <div><div class="kicker">Audit</div><h1>操作日志</h1><div class="sub">条目修改、来源增删、发布与任务，全部留痕</div></div>
      </div>
      <div class="log-list" style="margin-top:26px">
        ${rows
          .map(
            (l) => `<div class="log-item"><span class="t">${esc(date(l.created_at))}</span><span class="a">${esc(l.action)}</span><span class="d">${esc(l.target)} · ${esc(l.detail || "")}</span></div>`
          )
          .join("") || `<div class="empty">暂无日志</div>`}
      </div>`;
  }

  /* ---------------- 路由 ---------------- */
  function switchTab(tab) {
    state.tab = tab;
    $$(".nav-item").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    clearTimeout(state.jobsTimer);
    render().catch((e) => {
      $("#content").innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`;
    });
  }

  async function render() {
    if (state.tab !== "overview") setAiPill(state.ai);
    switch (state.tab) {
      case "overview": return renderOverview();
      case "entries": return renderEntries();
      case "sources": return renderSources();
      case "research": return renderResearch();
      case "expand": return renderExpand();
      case "log": return renderLog();
      default: return renderOverview();
    }
  }

  $$(".nav-item").forEach((b) => (b.onclick = () => switchTab(b.dataset.tab)));
  render().catch((e) => {
    $("#content").innerHTML = `<div class="empty">后端未连通：${esc(e.message)}<br />请确认 8000 端口已启动</div>`;
  });
})();
