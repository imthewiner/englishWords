/* ============================================================
   词源图谱 · API 客户端
   前后端完全分离：前端只依赖 HTTP JSON 接口。
   若页面由后端同端口托管（:8000），走同源；否则指向本机 8000。
   ============================================================ */

const API = (() => {
  const isFile = location.protocol === "file:";
  const samePort = location.port === "8000";
  const BASE = isFile || !samePort ? "http://127.0.0.1:8000" : "";

  const cache = new Map();

  async function get(path, { fresh = false } = {}) {
    const url = BASE + path;
    if (!fresh && cache.has(url)) return cache.get(url);
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    if (!res.ok) throw new Error(`HTTP ${res.status} · ${path}`);
    const data = await res.json();
    cache.set(url, data);
    return data;
  }

  async function post(path, body) {
    const res = await fetch(BASE + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(body || {}),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status} · ${path}`);
    return res.json();
  }

  return {
    base: BASE || location.origin,
    meta: () => get("/api/meta"),
    letters: () => get("/api/letters"),
    entries: (type, limit = 500) => get(`/api/entries?type=${encodeURIComponent(type)}&limit=${limit}`),
    entry: (id) => get(`/api/entry/${encodeURIComponent(id)}`),
    words: (limit = 300) => get(`/api/words?limit=${limit}`),
    word: (w) => get(`/api/word/${encodeURIComponent(w)}`),
    lookup: (w) => get(`/api/lookup/${encodeURIComponent(w)}`, { fresh: true }),
    research: (w) => post("/api/research/word", { word: w }),
    search: (q) => get(`/api/search?q=${encodeURIComponent(q)}`),
  };
})();
