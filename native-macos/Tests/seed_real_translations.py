"""Seed isolated test SQLite with real translations matched by source_text (test-only, isolated dir only)."""
import json
import sqlite3
import sys
import re

db_path = sys.argv[1]
map_path = sys.argv[2]
pairs = json.load(open(map_path, encoding="utf-8"))


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


src_map = {}
for p in pairs:
    key = norm(p["source"].replace("FL:", ""))
    src_map.setdefault(key, p)

conn = sqlite3.connect(db_path)
conn.row_factory = sqlite3.Row
rows = conn.execute("SELECT sentence_id, source_text, kind, translation_status FROM sentences").fetchall()
matched = 0
for r in rows:
    st = r["source_text"]
    entry = src_map.get(norm(st))
    if entry is not None:
        if entry["preserved"] or r["translation_status"] == "preserved":
            conn.execute(
                "UPDATE sentences SET translation_status='preserved', final_translation=source_text WHERE sentence_id=?",
                (r["sentence_id"],),
            )
        else:
            conn.execute(
                "UPDATE sentences SET translation_status='completed', final_translation=?, revision=1 WHERE sentence_id=?",
                (entry["zh"], r["sentence_id"]),
            )
            matched += 1

# Match figure labels by source_text
fls = conn.execute("SELECT label_id, source_text FROM figure_labels").fetchall()
fl_matched = 0
fl_map = {norm(p["source"][3:]): p["zh"] for p in pairs if p["source"].startswith("FL:")}
for f in fls:
    z = fl_map.get(norm(f["source_text"]))
    if z:
        conn.execute("UPDATE figure_labels SET translation=? WHERE label_id=?", (z, f["label_id"]))
        fl_matched += 1

conn.execute("UPDATE documents SET status='completed', translated_sentences=(SELECT COUNT(*) FROM sentences WHERE translation_status IN ('completed','preserved'))")
conn.commit()
conn.close()
print(f"Seeded {matched}/{len(rows)} sentences and {fl_matched} figure labels from real translations")
