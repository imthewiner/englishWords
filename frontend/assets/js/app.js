/* ============================================================
   词源图谱 · 前端应用
   纯原生 JS，hash 路由，无构建步骤。
   ============================================================ */

(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const view = $("#view");
  const searchInput = $("#searchInput");
  const searchPanel = $("#searchPanel");

  const TYPE_ZH = { letter: "字母", root: "词根", prefix: "前缀", suffix: "后缀" };
  const LANG_SHORT = { 拉丁语: "LATIN", 古希腊语: "GREEK", 字母: "LETTER", 英语: "ENGLISH" };

  const state = {
    meta: null,
    letters: null,
    roots: null,
    prefixes: null,
    suffixes: null,
    words: null,
    wordsPromise: null,
  };

  let seq = 0;

  /* ---------------- utils ---------------- */

  const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));

  const typeZh = (t) => TYPE_ZH[t] || t || "";

  const langShort = (l) => LANG_SHORT[l] || (l ? String(l).toUpperCase() : "");

  function sourceUrl(ev) {
    if (!ev) return "#";
    if (ev.link) return ev.link;
    if (ev.url) return ev.url;
    if (!ev.site || !ev.page) return "#";
    const path = String(ev.page).split("/").map(encodeURIComponent).join("/");
    return `https://${ev.site}/wiki/${path}`;
  }

  const TIER_ZH = {
    official: "官方 / 授权",
    academic: "学术来源",
    community: "非官方 · 社区编纂",
    web: "非官方 · 网络来源",
  };
  const tierText = (t) => TIER_ZH[t] || "来源未分级";

  function hashFor(e) {
    if (!e) return "#/";
    if (e.type === "letter") return `#/letter/${encodeURIComponent(e.id)}`;
    if (e.type === "root") return `#/root/${encodeURIComponent(e.id)}`;
    return `#/affix/${encodeURIComponent(e.id)}`;
  }

  const wordHash = (w) => `#/word/${encodeURIComponent(w)}`;

  function chainPreview(chain) {
    if (!Array.isArray(chain) || !chain.length) return "";
    return chain.map((x) => (typeof x === "string" ? x : x.form)).join(" → ");
  }

  function paragraphs(text) {
    if (!text) return "";
    return String(text)
      .split(/\n+/)
      .filter(Boolean)
      .map((p) => `<p>${esc(p)}</p>`)
      .join("");
  }

  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function setNav(section) {
    document.querySelectorAll("[data-nav]").forEach((a) => {
      a.classList.toggle("on", a.dataset.nav === section);
    });
  }

  function setTitle(t) {
    document.title = t ? `${t} · 词源图谱` : "词源图谱 · Etymologion";
  }

  function showBoot(text = "正在展开词源图谱…") {
    view.innerHTML = `<div class="boot"><span class="boot-mark">Æ</span><p>${esc(text)}</p></div>`;
  }

  function fail(err) {
    view.innerHTML = `
      <div class="view-enter">
        <div class="empty">
          <p style="font-family:var(--serif);font-size:26px;color:var(--gold-2)">图谱暂时无法展开</p>
          <p>${esc(err && err.message ? err.message : "未知错误")}</p>
          <p style="font-size:12px;margin-top:16px">请确认后端已启动：<br>
            <code style="color:var(--muted)">python -m uvicorn backend.app:app --port 8000</code>
          </p>
        </div>
      </div>`;
  }

  /* ---------------- shared data ---------------- */

  async function loadShared() {
    if (state.meta) return state;
    const [meta, letters, roots, affixes] = await Promise.all([
      API.meta(), API.letters(), API.entries("root", 200), API.entries("prefix,suffix", 200),
    ]);
    state.meta = meta;
    state.letters = letters;
    state.roots = roots.filter((e) => e.type === "root");
    state.prefixes = affixes.filter((e) => e.type === "prefix");
    state.suffixes = affixes.filter((e) => e.type === "suffix");
    return state;
  }

  function loadWords() {
    if (!state.wordsPromise) state.wordsPromise = API.words(300).then((w) => (state.words = w));
    return state.wordsPromise;
  }

  /* ---------------- components ---------------- */

  function letterTile(l, i) {
    const anc = (l.extra && l.extra.ancestor_meaning) || l.meaning_zh || "";
    const short = String(anc).split(/[（(；;]/)[0].trim();
    return `
      <a class="letter-tile" href="${hashFor(l)}" title="${esc(l.form)} · ${esc(l.meaning_zh)}">
        <span class="idx">${String(i + 1).padStart(2, "0")}</span>
        <span class="glyph">${esc(l.form)}</span>
        <span class="cap">${esc(short)}</span>
      </a>`;
  }

  function rootCard(r) {
    const chain = chainPreview(r.chain);
    return `
      <a class="root-card" href="${hashFor(r)}">
        <div class="rc-top">
          <span class="rc-form">${esc(r.display || r.form)}</span>
          <span class="rc-lang">${esc(langShort(r.language))}</span>
        </div>
        <div class="rc-meaning">${esc(r.meaning_zh)}</div>
        <div class="rc-chain" title="${esc(chain)}">${esc(chain)}</div>
        <div class="rc-foot">
          <span>${r.uncertain ? "学界存疑" : "词源档案"}</span>
          <span class="rc-count">${r.family_count} 词</span>
        </div>
      </a>`;
  }

  function affixChip(a) {
    return `
      <a class="chip" href="${hashFor(a)}">
        <b>${esc(a.display || a.form)}</b>
        <span>${esc(a.meaning_zh)}</span>
      </a>`;
  }

  function segLine(w, emIds = []) {
    const parts = w.parts || [];
    if (!parts.length) return `<span class="seg">${esc(w.word)}</span>`;
    return parts
      .map((p) => {
        if (!p.morpheme_id) return `<span class="seg link">${esc(p.surface)}</span>`;
        const em = emIds.includes(p.morpheme_id) ? " is-em" : "";
        return `<span class="seg ${esc(p.type || "")}${em}">${esc(p.surface)}</span>`;
      })
      .join("");
  }

  function wordCard(w, emIds = []) {
    return `
      <a class="word-card" href="${wordHash(w.word)}">
        <div class="wc-top">
          <span class="wc-word">${esc(w.word)}</span>
          <span class="wc-pos">${esc(w.pos)}</span>
        </div>
        <div class="wc-gloss">${esc(w.gloss)}</div>
        <div class="wc-seg">${segLine(w, emIds)}</div>
      </a>`;
  }

  function wordGrid(words, emIds = [], note = "") {
    if (!words || !words.length) return `<div class="empty">${esc(note || "暂无收录")}</div>`;
    return `<div class="word-grid">${words.map((w) => wordCard(w, emIds)).join("")}</div>`;
  }

  function evidenceCard(ev) {
    const tier = ev.tier || "web";
    return `
      <div class="evidence-card">
        <div class="ev-head">
          <div class="ev-label">${esc(ev.label || "词源原文")}</div>
          <span class="ev-tier ${esc(tier)}">${esc(ev.tier_label || tierText(tier))}</span>
        </div>
        <blockquote>${esc(ev.quote)}</blockquote>
        ${ev.note ? `<div class="ev-note">${esc(ev.note)}</div>` : ""}
        <div class="ev-foot">
          <span>${esc(ev.site)} · ${esc(ev.page)} · 抓取于 ${esc(ev.retrieved_at)}</span>
          <a class="ev-link" href="${esc(sourceUrl(ev))}" target="_blank" rel="noopener noreferrer">核对信息源 ↗</a>
        </div>
      </div>`;
  }

  function timeline(chain) {
    if (!Array.isArray(chain) || !chain.length) return `<div class="empty">暂无演变链记录</div>`;
    const items = chain.map((raw) => {
      if (typeof raw === "string") {
        const m = raw.match(/^(\S+)\s+(.*)$/);
        return m ? { stage: m[1], form: m[2], note: "" } : { stage: "—", form: raw, note: "" };
      }
      return raw;
    });
    return `<div class="timeline">${items
      .map(
        (it) => `
        <div class="tl-item">
          <div class="tl-stage">${esc(it.stage || "")}</div>
          <div class="tl-form">${esc(it.form || "")}</div>
          ${it.note ? `<div class="tl-note">${esc(it.note)}</div>` : ""}
        </div>`
      )
      .join("")}</div>`;
  }

  function partnerChips(partners) {
    if (!partners || !partners.length) return "";
    return `<div class="partner-grid">${partners
      .map(
        (p) => `
        <a class="partner" href="${hashFor(p)}">
          <b>${esc(p.display || p.id)}</b>
          <span>${esc(typeZh(p.type))} · ${esc(p.meaning_zh)} · 共现 ${p.co}</span>
        </a>`
      )
      .join("")}</div>`;
  }

  function sectionHead(kicker, title, count, right = "") {
    return `
      <div class="section-head">
        <span class="kicker">${esc(kicker)}</span>
        <h2>${esc(title)}</h2>
        <span class="rule"></span>
        ${count ? `<span class="count">${esc(count)}</span>` : ""}
        ${right}
      </div>`;
  }

  function breadcrumb(items) {
    return `<div class="breadcrumb">${items
      .map((it, i) =>
        i === items.length - 1
          ? `<span>${esc(it.label)}</span>`
          : `<a href="${it.href}">${esc(it.label)}</a><span class="sep">/</span>`
      )
      .join("")}</div>`;
  }

  /* ---------------- pages ---------------- */

  async function renderHome() {
    const token = ++seq;
    setNav("home");
    setTitle(null);
    showBoot();
    try {
      await loadShared();
      if (token !== seq) return;
      const { meta, letters, roots, prefixes, suffixes } = state;
      const langs = meta.languages || [];

      view.innerHTML = `
        <div class="view-enter">
          <section class="hero">
            <div class="hero-ghost" aria-hidden="true">Æ</div>
            <div class="hero-inner">
              <div class="hero-kicker">Archive of Origins · 词源档案</div>
              <h1>每一个单词，<br>都是一场<em>迁徙</em>。</h1>
              <p class="hero-sub">
                从埃及的牛头图符，到腓尼基的 ʾālep，再到今天的 <b>A</b>；
                从拉丁语 ferre（携带），到英语的 transfer、refer、fertile。
                这里把字母、词根与单词串成一条可追溯的路径，每一段词源都附有原文出处。
              </p>
              <div class="hero-stats">
                <div class="hero-stat"><b>${meta.letters}</b><span>Letters 字母</span></div>
                <div class="hero-stat"><b>${meta.roots}</b><span>Roots 词根</span></div>
                <div class="hero-stat"><b>${meta.words}</b><span>Words 单词</span></div>
                <div class="hero-stat"><b>${meta.evidence}</b><span>Citations 原文</span></div>
              </div>
              <div class="hero-actions">
                <a class="btn" href="#/letter/A">从字母 A 开始</a>
                <a class="btn ghost" href="#/graph/entry/fer">打开关系图谱</a>
                <button class="btn ghost" id="randomBtn">随机漫游一条词源</button>
                <a class="btn ghost" href="#/roots">浏览全部词根</a>
              </div>
            </div>
          </section>

          <section class="section" id="alphabet">
            ${sectionHead("I · Alphabet", "二十六枚源头", `${letters.length} 个字母`)}
            <div class="alphabet" id="alphabetGrid">
              ${letters.map((l, i) => letterTile(l, i)).join("")}
            </div>
            <p style="margin-top:18px;font-size:12.5px;color:var(--faint);letter-spacing:.04em">
              字母的形状与名称，多半来自腓尼基字母；而腓尼基字母又可上溯到更早的图符。点击任一字母，查看它的演变链与原文依据。
            </p>
          </section>

          <section class="section" id="roots">
            ${sectionHead("II · Roots", "意义的最小单位", `${roots.length} 个词根 · ${langs.map((l) => l.language + " " + l.count).join(" / ")}`,
              `<a class="btn ghost" href="#/roots" style="margin-bottom:6px">全部词根 →</a>`)}
            <div class="grid-roots">
              ${roots.slice(0, 12).map(rootCard).join("")}
            </div>
          </section>

          <section class="section" id="affixes">
            ${sectionHead("III · Affixes", "前后缀：意义的转向", `${prefixes.length} 前缀 · ${suffixes.length} 后缀`)}
            <div style="margin-bottom:22px">
              <div class="kicker" style="font-size:10px;letter-spacing:.3em;color:var(--faint);margin-bottom:10px">PREFIXES · 前缀</div>
              <div class="chip-row">${prefixes.map(affixChip).join("")}</div>
            </div>
            <div>
              <div class="kicker" style="font-size:10px;letter-spacing:.3em;color:var(--faint);margin-bottom:10px">SUFFIXES · 后缀</div>
              <div class="chip-row">${suffixes.map(affixChip).join("")}</div>
            </div>
          </section>

          <section class="section">
            ${sectionHead("IV · Provenance", "不编造，只转述有出处的内容", "")}
            <div class="prose" style="max-width:900px">
              <p>
                本图谱的每一条词源叙述，都对应一条抓取留存的外文原文（Wiktionary 词源章节 / Wikipedia 字母史条目），
                并在条目页以「原文依据」原样呈现，附来源页面与抓取日期。学界仍有争议的词根会明确标注「存疑」，
                不把某一种假说当作定论。
              </p>
              <div class="hero-actions" style="margin-top:22px">
                <a class="btn ghost" href="#/about">阅读数据与方法</a>
              </div>
            </div>
          </section>
        </div>`;

      $("#randomBtn").addEventListener("click", () => {
        const pool = state.roots.concat(state.prefixes, state.suffixes);
        const pick = pool[Math.floor(Math.random() * pool.length)];
        location.hash = hashFor(pick);
      });
    } catch (err) {
      if (token === seq) fail(err);
    }
  }

  async function renderEntryPage(id) {
    const token = ++seq;
    setNav("");
    showBoot("正在调取词源档案…");
    try {
      await loadShared();
      const e = await API.entry(id);
      if (token !== seq) return;
      setNav(e.type === "letter" ? "home" : e.type === "root" ? "roots" : "affixes");
      setTitle(e.display || e.form);

      const isLetter = e.type === "letter";
      const extra = e.extra || {};
      const chain = e.chain || [];

      /* 面板主字形与副标题 */
      let panelMain = e.form || e.display;
      let panelSub = typeZh(e.type) + (e.language ? ` · ${e.language}` : "");
      let panelNote = "";
      if (isLetter) {
        const first = chain[0];
        panelNote = first ? `${first.form} · ${first.stage}` : "";
        panelSub = `第 ${String(state.letters.findIndex((x) => x.id === e.id) + 1).padStart(2, "0")} 枚字母`;
      } else if (e.etymon) {
        panelNote = e.etymon;
      } else if (chain.length) {
        const c = chain[0];
        panelNote = typeof c === "string" ? c : c.form;
      }

      const variantChips = (e.variants || []).length
        ? `<span>变体 <b>${e.variants.map((v) => esc(v)).join(" / ")}</b></span>`
        : "";

      const metaRows = [];
      if (isLetter) {
        if (extra.ipa) metaRows.push(`<span>名称读音 <b>${esc(extra.ipa)}</b></span>`);
        if (extra.ancestor) metaRows.push(`<span>祖先 <b>${esc(extra.ancestor)}</b></span>`);
        if (extra.phonetic) metaRows.push(`<span>音值 <b>${esc(extra.phonetic)}</b></span>`);
      } else {
        if (e.meaning_en) metaRows.push(`<span>英文释义 <b>${esc(e.meaning_en)}</b></span>`);
        if (e.etymon) metaRows.push(`<span>词源形式 <b>${esc(e.etymon)}</b></span>`);
        metaRows.push(`<span>词族 <b>${e.family_count} 词</b></span>`);
      }

      const bc = [{ label: "总览", href: "#/" }];
      if (isLetter) bc.push({ label: "字母馆", href: "#/" });
      else if (e.type === "root") bc.push({ label: "词根馆", href: "#/roots" });
      else bc.push({ label: "词缀廊", href: "#/affixes" });
      bc.push({ label: e.display || e.form });

      /* 面板主字形：按长度缩放，避免长词缀折行 */
      const glen = String(panelMain).length;
      const gcls = glen <= 2 ? "" : glen <= 4 ? " g4" : glen <= 6 ? " g6" : " g8";

      view.innerHTML = `
        <div class="view-enter">
          ${breadcrumb(bc)}

          <section class="entry-hero">
            <div class="glyph-panel">
              <div class="glyph-main${gcls}">${esc(panelMain)}</div>
              <div class="glyph-sub">${esc(panelSub)}</div>
              ${panelNote ? `<div class="glyph-ancestor">${esc(panelNote)}</div>` : ""}
            </div>

            <div class="entry-head">
              <div class="badges">
                <span class="badge gold">${esc(typeZh(e.type))}</span>
                ${e.language && e.language !== typeZh(e.type) ? `<span class="badge">${esc(e.language)}</span>` : ""}
                ${e.uncertain ? `<span class="badge warn">词源存疑 · 仅列主流假说</span>` : ""}
              </div>
              <h1 class="entry-title${!isLetter && String(e.meaning_zh || "").length > 9 ? " long" : ""}">${esc(isLetter ? (e.display || e.form) : e.meaning_zh)}</h1>
              <div class="entry-gloss">
                ${isLetter
                  ? `${esc(e.meaning_zh)}${extra.ancestor ? `<em>${esc(extra.ancestor)}</em>` : ""}`
                  : `${esc(e.display || e.form)}${e.meaning_en ? `<em>${esc(e.meaning_en)}</em>` : ""}`}
              </div>
              <div class="entry-origin">${paragraphs(e.origin_zh)}</div>
              <div class="entry-meta">${metaRows.join("")}${variantChips}</div>
              <div class="entry-graph-cta">
                <a class="btn graph-btn" href="#/graph/entry/${encodeURIComponent(e.id)}">
                  <span class="gb-icon" aria-hidden="true">◎</span>
                  <span class="gb-text">在关系图谱中查看<em>看它与关联词素、${e.family_count ? `${e.family_count} 个单词` : "相关单词"}怎么连起来</em></span>
                  <span class="gb-arrow" aria-hidden="true">→</span>
                </a>
              </div>
              ${e.uncertain ? `<p style="margin-top:20px;font-size:12.5px;color:var(--danger);line-height:1.8">该词根的更早来源在学界尚无定论，此处只记录主流假说，并保留原文供读者自行核对。</p>` : ""}
            </div>
          </section>

          <section class="section">
            ${sectionHead("Chain", "形与义的演变", `${chain.length} 个阶段`)}
            ${timeline(chain)}
          </section>

          <section class="section">
            ${sectionHead("Evidence", "原文依据", `${(e.evidence || []).length} 条`)}
            ${(e.evidence || []).length ? e.evidence.map(evidenceCard).join("") : `<div class="empty">该条目暂未附原文</div>`}
          </section>

          ${renderEntryWords(e)}

          ${(e.partners || []).length ? `
          <section class="section">
            ${sectionHead("Partners", "常与它一起构词", `${e.partners.length} 个`)}
            ${partnerChips(e.partners)}
          </section>` : ""}
        </div>`;

      if (isLetter) fillLetterWords(e, token);
    } catch (err) {
      if (token === seq) fail(err);
    }
  }

  function renderEntryWords(e) {
    if (e.type === "root") {
      return `
        <section class="section">
          ${sectionHead("Family", "同一词根的词族", `${(e.words || []).length} 词`, `<span class="count" style="color:var(--gold)">词根部分已强化显示</span>`)}
          ${wordGrid(e.words, [e.id], "该词根暂未关联单词")}
        </section>`;
    }
    if (e.type === "prefix" || e.type === "suffix") {
      return `
        <section class="section">
          ${sectionHead("Family", "带这个" + (e.type === "prefix" ? "前缀" : "后缀") + "的单词", `${(e.words || []).length} 词`, `<span class="count" style="color:var(--gold)">词缀部分已强化显示</span>`)}
          ${wordGrid(e.words, [e.id], "暂未关联单词")}
        </section>`;
    }
    return `
      <section class="section" id="letterWords">
        ${sectionHead("Words", `以 ${e.form} 开头的单词`, "")}
        <div id="letterWordBox"><div class="empty">正在调取…</div></div>
      </section>
      <section class="section">
        ${sectionHead("Roots", `以 ${e.form} 起首的词根`, `${(e.roots || []).length} 个`)}
        ${(e.roots || []).length ? `<div class="grid-roots">${e.roots.map(rootCard).join("")}</div>` : `<div class="empty">暂无</div>`}
      </section>`;
  }

  async function fillLetterWords(e, token) {
    try {
      await loadWords();
      if (token !== seq) return;
      const box = $("#letterWordBox");
      if (!box) return;
      const L = String(e.form).toLowerCase();
      const list = (state.words || []).filter((w) => w.word.toLowerCase().startsWith(L));
      box.innerHTML = wordGrid(list, [], "暂无");
    } catch (err) {
      /* 忽略：不影响主内容 */
    }
  }

  async function renderWordPage(word) {
    const token = ++seq;
    setNav("roots");
    showBoot("正在解剖这个词…");
    let w;
    try {
      w = await API.word(word);
    } catch (err) {
      if (token !== seq) return;
      if (!/404/.test(String(err.message || ""))) {
        fail(err);
        return;
      }
      return renderLookupPage(word, token);
    }
    if (token !== seq) return;
    renderWordDetail(w);
  }

  function renderWordDetail(w) {
    setTitle(w.word);
    const parts = w.parts || [];
    const morphemes = parts.filter((p) => p.morpheme_id);
    const branchNodes = parts
      .map((p, i) => {
        const isLink = !p.morpheme_id;
        const cls = isLink ? "branch-node" : `branch-node ${p.type || ""}`;
        const typeLabel = isLink ? "连接成分" : typeZh(p.type);
        const body = `
          <div class="bn-type">${esc(typeLabel)}</div>
          <div class="bn-surface">${esc(p.surface)}</div>
          <div class="bn-meaning">${esc(isLink ? "不单独分析" : p.meaning_zh || "")}</div>`;
        const inner = isLink
          ? `<div class="${cls}">${body}</div>`
          : `<a class="${cls}" href="${hashFor({ id: p.morpheme_id, type: p.type })}">${body}</a>`;
        return inner + (i < parts.length - 1 ? `<div class="branch-link" aria-hidden="true"></div>` : "");
      })
      .join("");

    const notes = morphemes
      .map(
        (p) => `
        <a class="part-note" href="${hashFor({ id: p.morpheme_id, type: p.type })}" style="display:block">
          <div class="pn-h">
            <span class="pn-form">${esc(p.display || p.surface)}</span>
            <span class="pn-type">${esc(typeZh(p.type))}</span>
          </div>
          <div class="pn-meaning">${esc(p.meaning_zh || "")}</div>
          <div style="margin-top:10px;font-size:11px;letter-spacing:.12em;color:var(--gold)">查看词源 →</div>
        </a>`
      )
      .join("");

    const sharedIds = morphemes.map((p) => p.morpheme_id);
    const family = w.family || [];

    view.innerHTML = `
      <div class="view-enter">
        ${breadcrumb([
          { label: "总览", href: "#/" },
          { label: "单词", href: "#/roots" },
          { label: w.word },
        ])}

        <section class="word-hero">
          <div class="badges">
            <span class="badge gold">单词</span>
            ${w.pos ? `<span class="badge">${esc(w.pos)}</span>` : ""}
            <span class="badge">${morphemes.length} 个词素</span>
          </div>
          <h1 class="word-title">${esc(w.word)}</h1>
          <div class="word-sub">
            <span>${esc(w.gloss)}</span>
            ${w.root ? `<span>核心词根 <b>${esc(w.root)}</b></span>` : ""}
          </div>
          <div class="word-graph-cta">
            <a class="btn graph-btn" href="#/graph/word/${encodeURIComponent(w.word)}">
              <span class="gb-icon" aria-hidden="true">◎</span>
              <span class="gb-text">在关系图谱中查看<em>看这个词与同族、词素、共现词怎么连起来</em></span>
              <span class="gb-arrow" aria-hidden="true">→</span>
            </a>
          </div>
        </section>

        <section class="section">
          ${sectionHead("Anatomy", "构词解剖", "点击任一词素，展开它的词源")}
          <div class="branch">${branchNodes}</div>
          <div class="part-notes">${notes}</div>
        </section>

        <section class="section">
          ${sectionHead("Family", "同族词 · 共享词素", `${family.length} 词`, `<span class="count" style="color:var(--gold)">共享部分已强化</span><a class="head-link" href="#/graph/word/${encodeURIComponent(w.word)}">在图谱中展开 →</a>`)}
          ${family.length ? wordGrid(family, sharedIds) : `<div class="empty">暂无同族词</div>`}
        </section>

        <section class="section">
          <p style="font-size:12.5px;color:var(--faint);line-height:1.9;max-width:760px">
            构词切分依据各词素条目所记录的词源形式；每段词源均可回到对应词素页的「原文依据」核对。
          </p>
        </section>
      </div>`;
  }

  const CONF_ZH = { high: "切分可信度高", medium: "切分可信度中", low: "切分可信度低" };

  async function renderLookupPage(word, token) {
    setNav("roots");
    let data;
    try {
      data = await API.lookup(word);
    } catch (err) {
      if (token === seq) fail(err);
      return;
    }
    if (token !== seq) return;
    if (data.in_db && data.word) {
      try {
        const w = await API.word(word);
        if (token === seq) renderWordDetail(w);
      } catch (err) {
        if (token === seq) fail(err);
      }
      return;
    }
    renderProbePage(word, data);
  }

  function pollResearch(word, tries = 0) {
    setTimeout(async () => {
      try {
        const d = await API.lookup(word);
        if (d.research) {
          renderWordPage(word);
          return;
        }
      } catch (err) {
        /* 继续等 */
      }
      if (tries < 18) pollResearch(word, tries + 1);
    }, 1600);
  }

  function renderProbePage(word, data) {
    setTitle(word);
    const r = data.research;
    let body = "";

    if (r) {
      const parts = Array.isArray(r.morphemes) ? r.morphemes : [];
      const chips = parts.length
        ? parts
            .map((p) => {
              const label = `${p.surface}${p.id ? ` · ${typeZh(p.type)}` : ""}`;
              return p.id
                ? `<a class="probe-chip ${esc(p.type || "")}" href="${hashFor({ id: p.id, type: p.type })}">${esc(label)}</a>`
                : `<span class="probe-chip link">${esc(label)}</span>`;
            })
            .join("")
        : `<span class="probe-empty">未匹配到库内已知词根，不做强行切分。</span>`;
      const zh = r.etymology_zh || r.summary_zh;
      body = `
        <div class="probe-grid">
          <div class="probe-main">
            <div class="probe-kicker">网络探源 · 原文摘录</div>
            <blockquote class="probe-quote">${esc(r.etymology_en || "未抓取到词源段落。")}</blockquote>
            ${
              zh
                ? `<div class="probe-zh">${paragraphs(zh)}</div>`
                : `<div class="probe-note">中文说明尚未生成。${esc(r.note || "")}</div>`
            }
            <div class="probe-kicker" style="margin-top:28px">构词切分</div>
            <div class="probe-chips">${chips}</div>
            <div class="probe-foot">
              <span>${esc(CONF_ZH[r.confidence] || "可信度未评估")}</span>
              ${r.root_id ? `<a href="${hashFor({ id: r.root_id, type: "root" })}">核心词根 ${esc(r.root_id)} →</a>` : ""}
            </div>
          </div>
          <aside class="probe-side">
            <div class="probe-source-card">
              <div class="psc-kicker">信息来源</div>
              <div class="psc-site">${esc(r.source_site || "网络")}</div>
              <div class="psc-page">${esc(r.source_page || r.word)}</div>
              <a class="psc-link" href="${esc(r.source_link || "#")}" target="_blank" rel="noopener noreferrer">打开原始页面 ↗</a>
              <div class="psc-row"><span>性质</span><b>${esc(r.tier_label || "非官方")}</b></div>
              <div class="psc-row"><span>状态</span><b>${r.status === "published" ? "已审核发布" : "待校订草稿"}</b></div>
              <div class="psc-row"><span>抓取</span><b>${esc((r.created_at || "").slice(0, 10))}</b></div>
            </div>
            <p class="psc-disclaimer">该词尚未进入正式词库。以上仅为信息源原文与机器切分，需后台审核后才收入词族。</p>
          </aside>
        </div>`;
    } else {
      body = `
        <div class="probe-empty-state">
          <div class="pes-mark">?</div>
          <p>词库中还没有 <b>${esc(word)}</b>。可以发起一次探源：只抓取 Wiktionary 的英语词源章节，保留原文与链接，不做无依据的推断。</p>
          <button class="btn gold" id="probeBtn">开始探源 →</button>
          <p class="pes-fine">${data.ai ? "已配置 AI 总结，会依据原文生成中文说明。" : "当前未配置 AI 模型：仅保存英文原文，中文留待校订。"}</p>
        </div>`;
    }

    view.innerHTML = `
      <div class="view-enter">
        ${breadcrumb([{ label: "总览", href: "#/" }, { label: "单词", href: "#/roots" }, { label: word }])}
        <section class="word-hero probe-hero">
          <div class="badges">
            <span class="badge">库外词</span>
            <span class="badge ${r && r.status === "published" ? "gold" : ""}">${r ? (r.status === "published" ? "网络探源 · 已审核" : "网络探源 · 待校订") : "尚未探源"}</span>
          </div>
          <h1 class="word-title">${esc(word)}</h1>
          <div class="word-sub">
            <span>正式词库暂无收录，以下内容来自公开信息源</span>
          </div>
        </section>
        ${body}
      </div>`;

    const btn = $("#probeBtn");
    if (btn) {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        btn.textContent = "正在连接信息源…";
        try {
          await API.research(word);
          pollResearch(word);
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "开始探源 →";
          toast("探源启动失败，请稍后重试");
        }
      });
    }
  }

  async function renderRoots() {
    const token = ++seq;
    setNav("roots");
    setTitle("词根馆");
    showBoot();
    try {
      await loadShared();
      if (token !== seq) return;
      view.innerHTML = `
        <div class="view-enter">
          ${breadcrumb([{ label: "总览", href: "#/" }, { label: "词根馆" }])}
          <h1 class="entry-title" style="font-size:clamp(38px,5vw,64px)">词根馆</h1>
          <p style="margin-top:14px;color:var(--muted);max-width:640px">
            词根是单词里承载核心意义的单位。以下 ${state.roots.length} 个拉丁/希腊词根，每一个都附有词源原文与词族。
          </p>
          <div class="chip-row" style="margin-top:24px" id="rootFilter">
            <button class="btn ghost on" data-lang="" style="padding:7px 14px">全部 ${state.roots.length}</button>
            <button class="btn ghost" data-lang="拉丁语" style="padding:7px 14px">拉丁语 ${state.roots.filter((r) => r.language === "拉丁语").length}</button>
            <button class="btn ghost" data-lang="古希腊语" style="padding:7px 14px">古希腊语 ${state.roots.filter((r) => r.language === "古希腊语").length}</button>
            <div class="search-wrap" style="width:240px;margin-left:auto">
              <svg class="search-icon" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M16.5 16.5 21 21"/></svg>
              <input id="rootFilterQ" placeholder="按词根或释义筛选" style="border:0;background:transparent;outline:0;color:var(--text);padding:8px;font-size:12.5px;width:100%" />
            </div>
          </div>
          <div class="grid-roots" id="rootGrid" style="margin-top:26px"></div>
        </div>`;

      let lang = "";
      let q = "";
      const draw = () => {
        const list = state.roots.filter(
          (r) =>
            (!lang || r.language === lang) &&
            (!q || (r.form + " " + r.meaning_zh + " " + (r.etymon || "")).toLowerCase().includes(q.toLowerCase()))
        );
        $("#rootGrid").innerHTML = list.length
          ? list.map(rootCard).join("")
          : `<div class="empty" style="grid-column:1/-1">没有匹配的词根</div>`;
      };
      draw();
      $("#rootFilter").addEventListener("click", (ev) => {
        const btn = ev.target.closest("[data-lang]");
        if (!btn) return;
        lang = btn.dataset.lang;
        $("#rootFilter").querySelectorAll("[data-lang]").forEach((b) => b.classList.toggle("on", b === btn));
        draw();
      });
      $("#rootFilterQ").addEventListener("input", (ev) => {
        q = ev.target.value.trim();
        draw();
      });
    } catch (err) {
      if (token === seq) fail(err);
    }
  }

  async function renderAffixes() {
    const token = ++seq;
    setNav("affixes");
    setTitle("词缀廊");
    showBoot();
    try {
      await loadShared();
      if (token !== seq) return;
      view.innerHTML = `
        <div class="view-enter">
          ${breadcrumb([{ label: "总览", href: "#/" }, { label: "词缀廊" }])}
          <h1 class="entry-title" style="font-size:clamp(38px,5vw,64px)">词缀廊</h1>
          <p style="margin-top:14px;color:var(--muted);max-width:640px">
            前缀改变方向，后缀改变词性。它们是单词的分支节点，点进去即可看到同缀词族。
          </p>

          <section class="section">
            ${sectionHead("Prefixes", "前缀 · 意义的转向", `${state.prefixes.length} 个`)}
            <div class="grid-roots">
              ${state.prefixes.map((a) => `
                <a class="root-card" href="${hashFor(a)}">
                  <div class="rc-top"><span class="rc-form">${esc(a.display || a.form)}</span><span class="rc-lang">PREFIX</span></div>
                  <div class="rc-meaning">${esc(a.meaning_zh)}</div>
                  <div class="rc-chain">${esc(chainPreview(a.chain))}</div>
                  <div class="rc-foot"><span>词缀档案</span><span class="rc-count">${a.family_count} 词</span></div>
                </a>`).join("")}
            </div>
          </section>

          <section class="section">
            ${sectionHead("Suffixes", "后缀 · 词性的落点", `${state.suffixes.length} 个`)}
            <div class="grid-roots">
              ${state.suffixes.map((a) => `
                <a class="root-card" href="${hashFor(a)}">
                  <div class="rc-top"><span class="rc-form">${esc(a.display || a.form)}</span><span class="rc-lang">SUFFIX</span></div>
                  <div class="rc-meaning">${esc(a.meaning_zh)}</div>
                  <div class="rc-chain">${esc(chainPreview(a.chain))}</div>
                  <div class="rc-foot"><span>词缀档案</span><span class="rc-count">${a.family_count} 词</span></div>
                </a>`).join("")}
            </div>
          </section>
        </div>`;
    } catch (err) {
      if (token === seq) fail(err);
    }
  }

  async function renderAbout() {
    const token = ++seq;
    setNav("about");
    setTitle("数据与方法");
    showBoot();
    try {
      await loadShared();
      if (token !== seq) return;
      const m = state.meta;
      view.innerHTML = `
        <div class="view-enter">
          ${breadcrumb([{ label: "总览", href: "#/" }, { label: "数据与方法" }])}
          <div class="prose">
            <h2>不编造，是这个图谱的第一原则</h2>
            <p>
              市面上的词源内容常常在「可能」「据说」之间滑走。本图谱采用一条更笨但更可靠的流程：
              <strong>先取原文，再写中文，再建库，最后才做页面</strong>。任何一条词源叙述，都能在条目页底部找到它对应的外文原句、来源页面与抓取日期。
            </p>

            <div class="stat-strip">
              <div class="stat-cell"><b>${m.letters}</b><span>字母</span></div>
              <div class="stat-cell"><b>${m.roots}</b><span>词根</span></div>
              <div class="stat-cell"><b>${m.prefixes + m.suffixes}</b><span>词缀</span></div>
              <div class="stat-cell"><b>${m.words}</b><span>单词</span></div>
              <div class="stat-cell"><b>${m.evidence}</b><span>原文依据</span></div>
            </div>

            <h3>一、取原文</h3>
            <p>
              字母条目取 Wiktionary 各字母的 Translingual 词源章节，并参照 Wikipedia 字母条目的 History 部分；
              词根与词缀取对应拉丁/希腊语词条（如 ferre、trans-）的 Etymology 章节。抓取脚本对请求做了限速与退避，
              原文逐条落盘缓存，避免二次转述时失真。
            </p>

            <h3>二、写中文</h3>
            <p>
              中文叙述只做两件事：把原文说清楚，把演变链排清楚。原文没有说的，不补；原文只给假说的，标明假说。
              目前有 ${state.roots.filter((r) => r.uncertain).length} 个词根的更早来源存在学术争议，条目上会显示「词源存疑」标记。
            </p>

            <h3>三、建库</h3>
            <p>
              数据落在 SQLite（entries / words / word_parts / evidence 四张表），同时导出为 Markdown 文档：
              字母 26 篇、词根与词缀各一篇，另有一份总索引。页面与文档共享同一份数据。
            </p>

            <h3>四、切分与校验</h3>
            <p>
              每个单词都被切分为「前缀 / 词根 / 后缀 / 连接成分」，构建时强制校验：
              <strong>所有切分片段拼接必须与单词拼写完全一致</strong>，不一致即中止构建。这也是页面上能对词根做强化显示的前提。
            </p>

            <h3>数据边界</h3>
            <p>
              当前收录 ${m.words} 个单词，偏向拉丁/希腊词源的学术与日常词汇；不包含所有英语单词，也不处理民间词源（folk etymology）传闻。
              若要扩充，向种子 JSON 增加条目后重新构建即可，校验会拦住任何拼写不匹配的切分。
            </p>

            <h3>技术结构</h3>
            <p>
              后端 FastAPI 只读 SQLite，暴露 JSON 接口；前端为无构建的原生静态页面，通过 hash 路由与接口通信，可独立部署。
              移动端与桌面端共用一套版式，仅在栅格与构词分支方向上做切换。
            </p>
          </div>
        </div>`;
    } catch (err) {
      if (token === seq) fail(err);
    }
  }

  async function renderSearch(q) {
    const token = ++seq;
    setNav("");
    setTitle(`搜索 ${q}`);
    showBoot("正在检索…");
    try {
      await loadShared();
      const res = await API.search(q);
      if (token !== seq) return;
      const entries = res.entries || [];
      const words = res.words || [];
      view.innerHTML = `
        <div class="view-enter">
          ${breadcrumb([{ label: "总览", href: "#/" }, { label: `搜索「${q}」` }])}
          <h1 class="entry-title" style="font-size:clamp(30px,4vw,48px)">“${esc(q)}”</h1>
          <section class="section">
            ${sectionHead("Entries", "词素与字母", `${entries.length} 条`)}
            ${entries.length ? `<div class="grid-roots">${entries.map((e) => `
              <a class="root-card" href="${hashFor(e)}">
                <div class="rc-top"><span class="rc-form">${esc(e.display || e.form)}</span><span class="rc-lang">${esc(typeZh(e.type))}</span></div>
                <div class="rc-meaning">${esc(e.meaning_zh)}</div>
                <div class="rc-foot"><span>${e.family_count ? e.family_count + " 词" : "词源档案"}</span><span class="rc-count">查看 →</span></div>
              </a>`).join("")}</div>` : `<div class="empty">没有匹配的词素</div>`}
          </section>
          <section class="section">
            ${sectionHead("Words", "单词", `${words.length} 条`)}
            ${words.length ? `<div class="word-grid">${words.map((w) => `
              <a class="word-card" href="${wordHash(w.word)}">
                <div class="wc-top"><span class="wc-word">${esc(w.word)}</span><span class="wc-pos">${esc(w.pos)}</span></div>
                <div class="wc-gloss">${esc(w.gloss_zh)}</div>
                <div class="wc-seg"><span class="seg root">${esc(w.root_id || "")}</span></div>
              </a>`).join("")}</div>` : `<div class="empty">没有匹配的单词</div>`}
          </section>
        </div>`;
    } catch (err) {
      if (token === seq) fail(err);
    }
  }

  /* ---------------- 关系图谱页面 ---------------- */

  function renderGraph(rest) {
    setNav("graph");
    setTitle("关系图谱");
    const kind = rest[0] === "word" ? "word" : "entry";
    const id = rest.slice(1).join("/") || "fer";
    if (!window.EtymoGraph) {
      fail(new Error("关系图谱脚本未加载"));
      return;
    }
    view.innerHTML = `<div class="view-enter" id="graphRoot"></div>`;
    try {
      window.EtymoGraph.mount($("#graphRoot"), { kind, id });
    } catch (err) {
      fail(err);
    }
  }

  /* ---------------- router ---------------- */

  function route() {
    if (window.EtymoGraph) window.EtymoGraph.unmount();
    const raw = location.hash.replace(/^#\/?/, "");
    const parts = raw.split("/").filter(Boolean).map((s) => {
      try { return decodeURIComponent(s); } catch { return s; }
    });
    window.scrollTo(0, 0);
    closeSearch();

    if (!parts.length) return renderHome();
    const [head, ...rest] = parts;
    if (head === "roots") return renderRoots();
    if (head === "affixes") return renderAffixes();
    if (head === "graph") return renderGraph(rest);
    if (head === "about") return renderAbout();
    if (head === "letter") return renderEntryPage(rest[0]);
    if (head === "root") return renderEntryPage(rest[0]);
    if (head === "affix") return renderEntryPage(rest[0]);
    if (head === "word") return renderWordPage(rest[0]);
    if (head === "search") return renderSearch(rest.join("/"));
    return renderHome();
  }

  /* ---------------- search ---------------- */

  let searchTimer = null;

  function closeSearch() {
    searchPanel.hidden = true;
    searchPanel.innerHTML = "";
  }

  function renderSearchPanel(res, q) {
    const entries = res.entries || [];
    const words = res.words || [];
    if (!entries.length && !words.length) {
      searchPanel.innerHTML = `<div class="search-empty">没有找到「${esc(q)}」</div>`;
      searchPanel.hidden = false;
      return;
    }
    const rows = [];
    entries.slice(0, 8).forEach((e) => {
      rows.push(`<div class="search-row" data-href="${hashFor(e)}">
        <b>${esc(e.display || e.form)}</b>
        <span>${esc(typeZh(e.type))} · ${esc(e.meaning_zh)}</span>
      </div>`);
    });
    words.slice(0, 8).forEach((w) => {
      rows.push(`<div class="search-row" data-href="${wordHash(w.word)}">
        <b>${esc(w.word)}</b>
        <span>${esc(w.pos)} · ${esc(w.gloss_zh)}</span>
      </div>`);
    });
    searchPanel.innerHTML = rows.join("");
    searchPanel.hidden = false;
  }

  searchInput.addEventListener("input", () => {
    const q = searchInput.value.trim();
    clearTimeout(searchTimer);
    if (!q) return closeSearch();
    searchTimer = setTimeout(async () => {
      try {
        const res = await API.search(q);
        renderSearchPanel(res, q);
      } catch {
        closeSearch();
      }
    }, 220);
  });

  searchInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      const q = searchInput.value.trim();
      if (!q) return;
      const first = searchPanel.querySelector(".search-row");
      if (first) location.hash = first.dataset.href;
      else location.hash = `#/search/${encodeURIComponent(q)}`;
      closeSearch();
      searchInput.blur();
    }
    if (ev.key === "Escape") closeSearch();
  });

  searchPanel.addEventListener("click", (ev) => {
    const row = ev.target.closest(".search-row");
    if (!row) return;
    location.hash = row.dataset.href;
    closeSearch();
    searchInput.value = "";
  });

  document.addEventListener("click", (ev) => {
    if (ev.target.closest(".search-wrap")) return;
    closeSearch();
  });

  /* ---------------- theme ---------------- */

  const themeBtn = $("#themeBtn");
  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem("etymo-theme", t); } catch {}
  }
  try {
    const saved = localStorage.getItem("etymo-theme");
    if (saved) applyTheme(saved);
  } catch {}
  themeBtn.addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme === "day" ? "night" : "day");
  });

  /* ---------------- boot ---------------- */

  window.addEventListener("hashchange", route);
  route();
})();
