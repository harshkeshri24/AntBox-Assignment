import csv
import json
import shutil
from pathlib import Path
from src.ingestion import ingest, parse_date, money_cents

def test_seed_ingestion_idempotent(tmp_path):
    root=Path(__file__).parents[1]/"data"; db=tmp_path/"test.db"
    a=ingest(root,db); b=ingest(root,db)
    assert a["orders"]["accepted"]>=50 and a["tracking"]["raw"]>=150 and a["invoices"]["raw"]>=50
    assert all(x["accepted"]==0 for x in b.values())
    assert b["tracking"]["duplicate"]>0 and b["invoices"]["duplicate"]>0
    assert a["orders"] == {"raw": 62, "accepted": 60, "duplicate": 2, "quarantined": 0}
    assert a["tracking"] == {"raw": 236, "accepted": 225, "duplicate": 10, "quarantined": 1}
    assert a["invoices"] == {"raw": 76, "accepted": 70, "duplicate": 5, "quarantined": 1}

def test_parsing_and_money():
    assert parse_date("14/12/2026 12:00:00").startswith("2026-12-14")
    assert parse_date("12-05-2026 12:00:00").startswith("2026-12-05")
    assert parse_date("2026-12-14T12:00:00").startswith("2026-12-14")
    assert money_cents("$1,234.56")==123456

def test_quarantine_and_orphans(tmp_path):
    db=tmp_path/"test.db"; s=ingest(Path(__file__).parents[1]/"data",db)
    from src.database import connect
    con=connect(db)
    assert con.execute("select count(*) from quarantine").fetchone()[0]>=2
    assert con.execute("select count(*) from orphan_evidence").fetchone()[0]>=10
    reasons={row[0] for row in con.execute("select reason from quarantine").fetchall()}
    assert any("Malformed timestamp" in reason for reason in reasons)
    assert any("Malformed monetary amount" in reason for reason in reasons)
    assert con.execute("select count(*) from invoices where invoice_id='INV-0001'").fetchone()[0]==1
    before=con.execute("select count(*) from quarantine").fetchone()[0]; ingest(Path(__file__).parents[1]/"data",db)
    assert con.execute("select count(*) from quarantine").fetchone()[0]==before
    con.close()

def test_conflicting_reuse_of_same_id_is_quarantined_idempotently(tmp_path):
    source=Path(__file__).parents[1]/"data"
    copied=tmp_path/"data"; shutil.copytree(source,copied)
    rows=list(csv.DictReader((copied/"orders.csv").open(encoding="utf-8")))
    conflict=rows[0].copy(); conflict["customer_name"]="Unexpected customer for reused ID"
    rows.append(conflict)
    with (copied/"orders.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0].keys()); writer.writeheader(); writer.writerows(rows)
    db=tmp_path/"conflict.db"
    ingest(copied,db)
    from src.database import connect
    con=connect(db)
    first=con.execute("select count(*) from quarantine where source='orders' and record_id='ORD-0001' and reason='Conflicting duplicate record ID'").fetchone()[0]
    assert first==1
    ingest(copied,db)
    second=con.execute("select count(*) from quarantine where source='orders' and record_id='ORD-0001' and reason='Conflicting duplicate record ID'").fetchone()[0]
    assert second==1
    con.close()
