"""就地迁移现有数据库到后台版结构（幂等，不重建数据）。"""
from __future__ import annotations

import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
from db_schema import ensure_schema  # noqa: E402

DB = os.path.join(ROOT, "data", "db", "etymology.db")


def main() -> None:
    if not os.path.exists(DB):
        print("数据库不存在，请先运行 python scripts/build_db.py")
        sys.exit(1)
    con = sqlite3.connect(DB)
    ensure_schema(con)
    print("schema ok")
    print("evidence", con.execute("select count(*) from evidence").fetchone()[0])
    print("research", con.execute("select count(*) from research").fetchone()[0])
    con.close()


if __name__ == "__main__":
    main()
