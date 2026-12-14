"""关系图谱只读冒烟测试（不写库）。

用法：python scripts/test_graph_api.py

覆盖：统计、以词素/单词为中心的子图、节点档案、搜索，以及若干错误路径。
需要 fastapi 与 httpx（TestClient 依赖）。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import app  # noqa: E402

client = TestClient(app)
failed: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS" if cond else "FAIL"), name, detail)
    if not cond:
        failed.append(name)


def main() -> int:
    r = client.get("/api/graph/stats")
    check("stats 200", r.status_code == 200)
    stats = r.json()
    check("stats 有词素与单词", stats.get("words", 0) > 1000 and stats.get("parts", 0) > 1000,
          f"words={stats.get('words')} parts={stats.get('parts')}")

    r = client.get("/api/graph/subgraph", params={"kind": "entry", "id": "fer"})
    check("entry 子图 200", r.status_code == 200)
    sub = r.json()
    keys = {n["key"] for n in sub.get("nodes", [])}
    check("子图含中心节点", "entry:fer" in keys)
    check("子图含单词节点", any(k.startswith("word:") for k in keys))
    check("子图含构词边", any(e["rel"] == "part" for e in sub.get("edges", [])))
    check("节点数不超上限", len(sub.get("nodes", [])) <= 320, f"{len(sub.get('nodes', []))}")

    r = client.get("/api/graph/subgraph", params={"kind": "word", "id": "transfer"})
    check("word 子图 200", r.status_code == 200)
    wsub = r.json()
    wkeys = {n["key"] for n in wsub.get("nodes", [])}
    check("单词子图含词素", any(k.startswith("entry:") for k in wkeys))
    check("单词子图含同族", any(e["rel"] == "sibling" for e in wsub.get("edges", [])))

    r = client.get("/api/graph/node/entry/fer")
    check("entry 档案 200", r.status_code == 200)
    node = r.json()
    check("档案含释义", bool(node.get("meaning")))
    check("档案含证据字段", "evidence" in node)
    check("档案含人工关系字段", "manual" in node)

    r = client.get("/api/graph/search", params={"q": "transfer", "limit": 6})
    check("搜索 200", r.status_code == 200)
    nodes = r.json().get("nodes", [])
    check("同名单词优先", bool(nodes) and nodes[0]["kind"] == "word", nodes[0]["key"] if nodes else "空")

    r = client.get("/api/graph/subgraph", params={"kind": "entry", "id": "no-such-entry"})
    check("缺失词素 404", r.status_code == 404)
    r = client.get("/api/graph/subgraph", params={"kind": "nope", "id": "fer"})
    check("非法 kind 422", r.status_code == 422)

    print()
    if failed:
        print("失败:", ", ".join(failed))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
