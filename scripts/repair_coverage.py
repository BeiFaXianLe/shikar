"""Restore missing districts from consistent source records after weekly rebuilds."""
import csv
import json
import sqlite3
from collections import defaultdict, Counter
from pathlib import Path
from contextlib import closing


def repair(root):
    exact, plates, names = (defaultdict(set) for _ in range(3))
    valid = {"北京": "东城 西城 朝阳 海淀 丰台 石景山 通州 大兴 房山 门头沟 昌平 顺义 密云 怀柔 平谷 延庆".split(),
             "天津": "和平 河北 河东 河西 南开 红桥 东丽 西青 北辰 津南 武清 宝坻 宁河 静海 蓟州 滨海新区".split()}
    def add(city, name, plate, district):
        if all((city, name, plate, district)) and district not in ("未分区", "未知", "其他", "其它"):
            exact[city, name, plate].add(district)
            plates[city, plate].add(district)
            names[city, plate].add(name)
    for filename in ("history2019.csv", "fang_2026.csv", "fang_preview_all.csv"):
        path = root / filename
        if path.exists():
            with path.open(encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    add(row["city"], row["xiaoqu_name"], row["plate"], row["district"])
    source = root / "district-evidence.json"
    if source.exists():
        for xid, name, district, plate in json.loads(source.read_text("utf8")):
            add(xid.split("|")[0], name, plate, district)
    counts = Counter()
    with closing(sqlite3.connect((root/"shikar.db").resolve().as_uri()+"?mode=rw",uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute("SELECT city,name,plate,district FROM xiaoqu WHERE district<>''"):
            add(*row)
        db.execute("CREATE TABLE IF NOT EXISTS district_review(id TEXT PRIMARY KEY, reason TEXT, candidates TEXT)")
        db.execute("DELETE FROM district_review")
        for xid, city, name, plate in db.execute("SELECT id,city,name,plate FROM xiaoqu WHERE coalesce(district,'')=''").fetchall():
            matches = exact[city,name,plate]
            candidates = plates[city,plate]
            if len(matches)==1:
                district, reason = next(iter(matches)), "exact"
            elif not matches and len(candidates)==1 and len(names[city,plate])>=5 and plate not in ("其他","其它","城区","周边"):
                district, reason = next(iter(candidates)), "plate"
            else:
                reason = "conflict" if len(candidates)>1 else "unknown"
                db.execute("INSERT INTO district_review VALUES(?,?,?)",(xid,reason,",".join(sorted(candidates))))
                counts[city+reason]+=1
                continue
            if district not in valid.get(city, []):
                db.execute("INSERT INTO district_review VALUES(?,?,?)",(xid,"nonstandard",district))
                counts[city+"nonstandard"]+=1
                continue
            db.execute("UPDATE xiaoqu SET district=? WHERE id=? AND coalesce(district,'')=''",(district,xid))
            counts[city+reason]+=1
    return dict(counts)


if __name__=="__main__":
    print("district repair",repair(Path(__file__).resolve().parents[1]/"data"))
