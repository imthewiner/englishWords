import sqlite3, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
con = sqlite3.connect(os.path.join(ROOT, "data", "db", "etymology.db"))
cur = con.cursor()
print(cur.execute("select type, count(*) from entries group by type").fetchall())
print("evidence", cur.execute("select count(*) from evidence").fetchone())
print("parts", cur.execute("select count(*) from word_parts").fetchone())
print("avg family", cur.execute("select avg(family_count) from entries where type='root'").fetchone())
print("top families", cur.execute("select id, family_count from entries where type='root' order by family_count desc limit 8").fetchall())
print("words sample", cur.execute("select word, gloss_zh from words order by random() limit 5").fetchall())
print("uncertain roots", cur.execute("select count(*) from entries where type='root' and uncertain=1").fetchone())
