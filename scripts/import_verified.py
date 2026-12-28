"""Validate public chart observations against current community identities."""
import csv
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"backend"))
from shikar.research import SCHEMA, record, validated


def ingest(path, root):
    with closing(sqlite3.connect((root/"shikar.db").resolve().as_uri()+"?mode=ro",uri=True)) as main:
        labels = {i:(c,n) for i,c,n in main.execute("SELECT id,city,name FROM xiaoqu")}
    with closing(sqlite3.connect(root/"research.sqlite")) as db, db, path.open(encoding="utf-8-sig") as f:
        db.executescript(SCHEMA)
        accepted = conflicts = 0
        for r in csv.DictReader(f):
            city, name, link = validated(dict(city=r["city"],name=r["name"],url=r["url"],budget=1,area=1,rooms=1))
            cid = link.rsplit("/",1)[1][:-5]
            price = int(r["price_cny_m2"])
            month = r["month"]
            stamp = datetime.fromisoformat(r["observed_at"].replace("Z","+00:00"))
            if (labels.get(r["xiaoqu_id"])!=(city,name) or r["xiaoqu_id"]!=city+"|"+cid
                    or not re.fullmatch("20[0-9]{2}-(0[1-9]|1[012])",month)
                    or not 0<price<10000000 or r["source"]!="fang_chart_listing"
                    or not stamp.tzinfo or stamp>datetime.now(timezone.utc)+timedelta(minutes=10)
                    or month>stamp.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m")):
                raise ValueError(r["xiaoqu_id"])
            if record(db,city,cid,name,month,price,link,int(stamp.timestamp())):
                accepted += 1
            else:
                conflicts += 1
        print("validated",accepted,"conflicts",conflicts)


if __name__=="__main__":
    ingest(Path(sys.argv[1]),Path(sys.argv[2]))
