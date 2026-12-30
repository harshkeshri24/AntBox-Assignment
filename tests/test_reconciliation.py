from pathlib import Path
from src.ingestion import ingest
from src.reconciliation import reconcile,summary
from src.diagnosis import explain,email_drafts

def test_seed_reconciliation_grounded(tmp_path):
    db=tmp_path/"x.db";ingest(Path(__file__).parents[1]/"data",db);d=reconcile(db)
    assert {"SLA Breach","Billing Overcharge","Stalled Shipment","Orphan or Conflict"} <= set(d.exception_type)
    assert int(d.attributed_impact_cents.sum())==summary(d)["total_cents"]
    assert int(d.attributed_impact_cents.sum())<=int(d.impact_cents.sum())
    assert (d.groupby("order_id").attributed_impact_cents.apply(lambda values:(values>0).sum())<=1).all()
    row=d[d.exception_type=="Billing Overcharge"].iloc[0].to_dict()
    assert row["order_id"] in explain(row)
    drafts=email_drafts(row)
    assert row["order_id"] in drafts["Carrier dispute notice"]
    assert f"${row['invoiced_cents']/100:.2f}" in drafts["Carrier dispute notice"]
    assert int(d[d.exception_type=="Billing Overcharge"].impact_cents.sum())>0
    assert int(d[d.exception_type=="SLA Breach"].impact_cents.sum())>0
    assert int(d[d.exception_type=="Stalled Shipment"].impact_cents.sum())>0

def test_out_of_order_uses_timestamp(tmp_path):
    from src.database import connect
    db=tmp_path/"x.db";ingest(Path(__file__).parents[1]/"data",db);con=connect(db)
    # Add a regression after delivery and then a later Delivered webhook with a
    # lexically earlier ID. Timestamp order must win, and the regression remains.
    con.execute("insert into tracking_events values(?,?,?,?,?)",("ZZ-EARLIER-ID","ORD-0001","InTransit","2026-12-29 11:00:00","{}"))
    con.execute("insert into tracking_events values(?,?,?,?,?)",("EVT-0000","ORD-0001","Delivered","2026-12-30 11:00:00","{}"))
    con.commit();con.close();d=reconcile(db)
    assert d[d.order_id=="ORD-0001"].latest_status.eq("Delivered").all()
    assert "Orphan or Conflict" in set(d[d.order_id=="ORD-0001"].exception_type)
