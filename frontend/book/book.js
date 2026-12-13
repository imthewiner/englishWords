/* ============================================================
   词霸天下 · 语料浏览 / 背诵 / 默写
   数据来自 /api/books、/api/book/{slug}、/api/book/{slug}/section/{no}
   ============================================================ */

const BASE = (typeof API !== "undefined" && API.base) || "";
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) =>
  String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  books: [],
  book: null,
  section: null,
  mode: "list", // list | drill
  shuffle: false,
  drill: { order: [], i: 0, right: 0, wrong: 0, revealed: false, checked: false },
};

async function getJSON(path) {
  const res = await fetch(BASE + path, { headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error("HTTP " + res.status + " " + path);
  return res.json();
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 1800);
}

/* ---------------- 主题 ---------------- */
(function initTheme() {
  const saved = localStorage.getItem("etymo-theme");
  if (saved) document.documentElement.dataset.theme = saved;
  $("#themeBtn").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "day" ? "night" : "day";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("etymo-theme", next);
    } catch {}
  });
})();

/* ---------------- 书目 ---------------- */
async function loadBooks() {
  state.books = await getJSON("/api/books");
  const words = state.books.reduce((a, b) => a + (b.word_count || 0), 0);
  const secs = state.books.reduce((a, b) => a + (b.section_count || 0), 0);
  $("#stat").textContent = `${state.books.length} 册 · ${secs} 节 · ${words.toLocaleString()} 词条`;
  renderBooks();
}

function renderBooks() {
  $("#bookList").innerHTML = state.books
    .map(
      (b) => `<button class="book-card${state.book && state.book.slug === b.slug ? " on" : ""}" data-slug="${esc(b.slug)}">
        <b>${esc(b.title)}</b>
        <span>${b.pages} 页 · ${b.section_count} 节 · ${b.word_count.toLocaleString()} 词</span>
      </button>`
    )
    .join("");
}

/* ---------------- 词根节 ---------------- */
async function selectBook(slug) {
  const book = await getJSON("/api/book/" + encodeURIComponent(slug));
  state.book = book;
  state.section = null;
  renderBooks();
  $("#midTitle").textContent = "词根节";
  $("#midSub").textContent = `${book.title} · ${book.section_count} 节`;
  $("#secList").innerHTML = book.sections
    .map((s) => {
      const meaning = (s.meaning_zh || "").trim();
      const dup = meaning && s.title.includes(meaning);
      return `<button class="sec-item" data-no="${s.no}">
        <i>${s.no}</i>
        <span><b>${esc(s.title)}</b>${dup ? "" : `<small>${esc(meaning)}</small>`}</span>
        <u>${s.word_count}</u>
      </button>`;
    })
    .join("");
  $("#mainPanel").innerHTML = `<div class="empty-hint"><span class="boot-mark">Æ</span><p>选择词根节，查看词源与词条。</p></div>`;
}

/* ---------------- 单节 ---------------- */
async function selectSection(no, view) {
  const data = await getJSON(`/api/book/${encodeURIComponent(state.book.slug)}/section/${no}`);
  state.section = data;
  state.mode = view === "drill" ? "drill" : "list";
  document.querySelectorAll(".sec-item").forEach((el) =>
    el.classList.toggle("on", Number(el.dataset.no) === Number(no))
  );
  renderSection();
}

function rootPanel(d) {
  const root = d.root;
  const parts = [];
  if (d.etymology_zh)
    parts.push(`<div class="ety-block"><h3>词源</h3><p>${esc(d.etymology_zh)}</p></div>`);
  if (d.extension_zh)
    parts.push(`<div class="ety-block"><h3>引申</h3><p>${esc(d.extension_zh)}</p></div>`);
  const bits = [
    `原书 PDF 第 ${d.page} 页起`,
    `${d.word_count} 词`,
  ];
  if (root && root.meaning_zh) bits.push(`词根义：${root.meaning_zh}`);
  if (root && root.language) bits.push(root.language);
  if (d.forms && d.forms.length) bits.push(`形式：${d.forms.map((f) => "-" + f + "-").join(" / ")}`);
  return `<div class="sec-hero">
      <div class="sec-kicker">${esc(d.book.title)} · 第 ${d.no} 节</div>
      <h1>${esc(d.title)}</h1>
      <div class="sec-meta">${bits.map((x) => `<span>${esc(x)}</span>`).join("")}
        ${root ? `<a data-root="${esc(root.id)}">查看词根页 →</a>` : ""}
      </div>
    </div>${parts.join("")}`;
}

function wordRow(w) {
  const word = w.word || "";
  let html = esc(word);
  if (w.root_start != null && w.root_end != null) {
    const a = esc(word.slice(0, w.root_start));
    const b = esc(word.slice(w.root_start, w.root_end));
    const c = esc(word.slice(w.root_end));
    html = `${a}<mark>${b}</mark>${c}`;
  }
  const pos = (w.pos || []).map((p) => `<em>${esc(p)}.</em>`).join("");
  const gloss = w.gloss_zh || "（原书此条无释义）";
  // 源数据 gloss 已自带词性（n. / vt. …），避免重复标注
  const showPos = (w.pos || []).length && !/^\s*(n|vt|vi|v|adj|adv|prep|conj|pron|num|int|art|abbr)\./.test(gloss);
  return `<div class="wrow${w.match_type === "assimilated" ? " assim" : ""}">
    <div class="w">${html}</div>
    <div class="ipa">${esc(w.ipa || "")}</div>
    <div class="g">${showPos ? pos : ""}${esc(gloss)}</div>
    <div class="f">${w.freq_rank ? "#" + w.freq_rank : ""}</div>
  </div>`;
}

function renderSection() {
  const d = state.section;
  const drillBtn = `<button class="btn primary" id="toDrill">默写本节</button>`;
  const listBtn = `<button class="btn" id="toList"${state.mode === "list" ? " hidden" : ""}>列表</button>`;
  $("#mainPanel").innerHTML = `
    ${rootPanel(d)}
    <div class="tools">
      ${listBtn}
      ${drillBtn}
      <div class="grow"></div>
      <span class="chip">词条 <b>${d.words.length}</b></span>
      <span class="chip">词根定位 <b>${d.words.filter((w) => w.root_start != null).length}</b></span>
    </div>
    <div id="body"></div>`;

  $("#toDrill").addEventListener("click", () => {
    state.mode = "drill";
    startDrill();
  });
  const back = $("#toList");
  if (back) back.addEventListener("click", () => {
    state.mode = "list";
    renderSection();
  });
  const rootLink = $("[data-root]");
  if (rootLink)
    rootLink.addEventListener("click", () => {
      location.href = "/#/entry/" + encodeURIComponent(rootLink.dataset.root);
    });

  if (state.mode === "drill") startDrill();
  else renderList();
}

function renderList() {
  const d = state.section;
  $("#body").innerHTML = `<div class="word-list">${d.words.map(wordRow).join("")}</div>`;
}

/* ---------------- 默写 ---------------- */
function startDrill() {
  const words = state.section.words.slice();
  const order = words.map((w, i) => i);
  if (state.shuffle) {
    for (let i = order.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [order[i], order[j]] = [order[j], order[i]];
    }
  }
  state.drill = { order, i: 0, right: 0, wrong: 0, revealed: false, checked: false };
  $("#body").innerHTML = `
    <div class="drill">
      <div class="drill-card">
        <div class="drill-hint">默写 · 看释义写单词</div>
        <div class="drill-gloss" id="dGloss"></div>
        <div class="drill-sub" id="dSub"></div>
        <input class="drill-input" id="dInput" autocomplete="off" autocapitalize="off" spellcheck="false"
               placeholder="输入英文单词后回车" />
        <div class="drill-answer" id="dAnswer"></div>
        <div class="drill-row">
          <button class="btn primary" id="dCheck">检查</button>
          <button class="btn" id="dShow">不会，看答案</button>
          <div class="grow" style="flex:1"></div>
          <span class="drill-stat" id="dStat"></span>
        </div>
      </div>
    </div>`;
  $("#dCheck").addEventListener("click", checkDrill);
  $("#dShow").addEventListener("click", () => revealDrill(true));
  $("#dInput").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    if (state.drill.checked) nextDrill();
    else checkDrill();
  });
  paintDrill();
}

function currentWord() {
  const d = state.section;
  return d.words[state.drill.order[state.drill.i]];
}

function paintDrill() {
  const { order, i } = state.drill;
  if (i >= order.length) return finishDrill();
  const w = currentWord();
  $("#dGloss").textContent = w.gloss_zh || "（此条无释义）";
  const bits = [];
  if (w.ipa) bits.push(w.ipa);
  if (w.freq_rank) bits.push("词频 #" + w.freq_rank);
  const root = state.section.root;
  if (root && root.display) bits.push("词根 " + root.display);
  $("#dSub").textContent = bits.join(" · ");
  $("#dAnswer").textContent = "";
  const input = $("#dInput");
  input.value = "";
  input.className = "drill-input";
  input.disabled = false;
  input.focus();
  state.drill.checked = false;
  $("#dCheck").textContent = "检查";
  paintStat();
}

function paintStat() {
  const { i, right, wrong, order } = state.drill;
  $("#dStat").textContent = `${i + 1}/${order.length} · 对 ${right} · 错 ${wrong}`;
}

function norm(s) {
  return String(s || "").toLowerCase().trim().replace(/\s+/g, " ");
}

function checkDrill() {
  const w = currentWord();
  const input = $("#dInput");
  if (!norm(input.value)) {
    toast("先输入再检查");
    return;
  }
  const ok = norm(input.value) === norm(w.word);
  if (ok) {
    state.drill.right += 1;
    input.classList.add("ok");
    $("#dAnswer").textContent = "";
    toast("对：" + w.word);
    state.drill.checked = true;
    paintStat();
    setTimeout(nextDrill, 420);
  } else {
    state.drill.wrong += 1;
    input.classList.add("bad");
    $("#dAnswer").innerHTML = `<span style="color:var(--danger)">×</span> 正确：${esc(w.word)}　<span class="drill-stat">回车继续</span>`;
    state.drill.checked = true;
    $("#dCheck").textContent = "下一条";
    $("#dInput").disabled = true;
    paintStat();
  }
}

function revealDrill(counted) {
  const w = currentWord();
  if (counted) state.drill.wrong += 1;
  $("#dAnswer").innerHTML = `答案：${esc(w.word)} <span class="drill-stat">回车继续</span>`;
  state.drill.checked = true;
  $("#dCheck").textContent = "下一条";
  $("#dInput").disabled = true;
  $("#dInput").classList.add("bad");
  paintStat();
}

function nextDrill() {
  state.drill.i += 1;
  paintDrill();
}

function finishDrill() {
  const { right, wrong, order } = state.drill;
  const total = order.length;
  const rate = total ? Math.round((right / total) * 100) : 0;
  $("#body").innerHTML = `<div class="drill"><div class="drill-card">
      <div class="drill-hint">本节默写完成</div>
      <div class="drill-gloss">${right} / ${total}　正确率 ${rate}%</div>
      <div class="drill-sub">错 ${wrong} 条。可重来一轮，或换随机顺序。</div>
      <div class="drill-row">
        <button class="btn primary" id="again">再来一轮</button>
        <button class="btn" id="againShuffle">随机顺序</button>
        <button class="btn" id="backList">回到列表</button>
      </div>
    </div></div>`;
  $("#again").addEventListener("click", () => {
    state.shuffle = false;
    startDrill();
  });
  $("#againShuffle").addEventListener("click", () => {
    state.shuffle = true;
    startDrill();
  });
  $("#backList").addEventListener("click", () => {
    state.mode = "list";
    renderSection();
  });
}

/* ---------------- 搜索 ---------------- */
async function doSearch(q) {
  if (!q.trim()) return;
  const hits = await getJSON("/api/book-search?q=" + encodeURIComponent(q.trim()));
  if (!hits.length) {
    $("#mainPanel").innerHTML = `<div class="empty-hint"><span class="boot-mark">∅</span><p>没有匹配的词条。</p></div>`;
    return;
  }
  const byWord = new Map();
  for (const h of hits) {
    const key = h.word;
    if (!byWord.has(key)) byWord.set(key, []);
    byWord.get(key).push(h);
  }
  const rows = [];
  for (const [word, list] of byWord) {
    const h = list[0];
    rows.push(`<div class="hit" data-slug="${esc(h.slug)}" data-no="${h.no}">
      <b>${esc(word)}</b>
      <span>${esc(h.gloss_zh || "（无释义）")}</span>
      <u>${esc(h.section_title)}${list.length > 1 ? " · " + list.length + " 处" : ""}</u>
    </div>`);
  }
  $("#mainPanel").innerHTML = `<div class="sec-hero">
      <div class="sec-kicker">全库检索</div>
      <h1>“${esc(q)}”</h1>
      <div class="sec-meta"><span>${hits.length} 条命中 · ${byWord.size} 个词</span></div>
    </div><div class="hit-group">${rows.join("")}</div>`;
  document.querySelectorAll(".hit").forEach((el) =>
    el.addEventListener("click", async () => {
      if (!state.book || state.book.slug !== el.dataset.slug) await selectBook(el.dataset.slug);
      await selectSection(Number(el.dataset.no));
      location.hash = `#/${el.dataset.slug}/${el.dataset.no}`;
      window.scrollTo({ top: 0, behavior: "smooth" });
    })
  );
}

$("#q").addEventListener("keydown", (e) => {
  if (e.key === "Enter") doSearch(e.target.value);
});

$("#bookList").addEventListener("click", (e) => {
  const card = e.target.closest(".book-card");
  if (card) location.hash = `#/${card.dataset.slug}`;
});
$("#secList").addEventListener("click", (e) => {
  const item = e.target.closest(".sec-item");
  if (item && state.book) location.hash = `#/${state.book.slug}/${item.dataset.no}`;
});

/* ---------------- 路由 ---------------- */
async function route() {
  const m = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  try {
    if (!m.length) {
      state.section = null;
      $("#mainPanel").innerHTML = `<div class="empty-hint"><span class="boot-mark">Æ</span><p>选择词根节，查看词源、引申与词条。</p></div>`;
      return;
    }
    const [slug, no, view] = m;
    if (!state.book || state.book.slug !== slug) await selectBook(slug);
    if (no) await selectSection(Number(no), view);
  } catch (err) {
    $("#mainPanel").innerHTML = `<div class="empty-hint"><span class="boot-mark">!</span><p>载入失败：${esc(err.message)}</p></div>`;
  }
}

window.addEventListener("hashchange", route);
loadBooks().then(route).catch((err) => {
  $("#bookList").innerHTML = `<p class="side-stat">载入失败：${esc(err.message)}</p>`;
});
