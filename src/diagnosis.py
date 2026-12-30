"""Plain-language evidence and drafts. All values come from the selected finding."""
from contextlib import closing

from .config import STALL_HOURS
from .database import connect


def diagnosis(row):
    oid = row["order_id"]
    kind = row["exception_type"]
    if isinstance(row.get("raw_evidence"), str) or row.get("orphan"):
        if "record_id" not in row:
            fact = f"An unmatched record in {row['evidence_source']} references {oid}."
        elif row["evidence_source"] == "invoices":
            fact = f"Invoice {row['record_id']} bills ${row['invoiced_cents']/100:.2f} against {oid}."
        else:
            fact = f"Event {row['record_id']} reports {row['latest_status']} at {row['latest_event_at']} for {oid}."
        return (
            f"{fact} No matching ERP order was found.",
            "The order reference may be incorrect or missing from the ERP export.",
            "Match the source ID to the ERP export before assigning any exposure.",
        )
    rate, total = row["contracted_rate_cents"], row["invoiced_cents"]
    scan = (f"{row['latest_status']} at {row['latest_event_at']} UTC."
            if row["latest_event_at"] else "No valid carrier scan is available.")
    observed = f"{oid} · Contract ${rate/100:.2f}, invoice total ${total/100:.2f}. {scan}"
    details = row.get("invoice_details") or []
    if kind == "Billing Overcharge" and details:
        observed += " " + " ".join(
            f"{invoice_id} billed ${amount/100:.2f} on {issued} UTC."
            for invoice_id, issued, amount in details
        )
    elif row.get("invoice_ids"):
        observed += " Invoices " + ", ".join(row["invoice_ids"]) + "."
    if row.get("tracking_conflict"):
        observed += (" A pre-delivery scan is dated at or after a delivery scan. "
                     "SLA and stall estimates and customer updates are withheld pending verification.")
    if kind == "Billing Overcharge":
        if row["order_status"] == "Cancelled":
            observed += " The ERP marks this order as cancelled."
            cause = "The cancellation may have reached billing after the invoice was issued."
            action = "Check the cancellation against the ledger and request a full credit."
        elif len(row.get("invoice_ids", [])) > 1:
            if details and details[0][2] > rate:
                observed += f" The first charge exceeds the contract by ${(details[0][2] - rate)/100:.2f}."
            cause = "Billing may have posted the same service more than once."
            action = "Check for separate services, then dispute the duplicate and any rate variance."
        else:
            cause = "The carrier may have used a different tariff or added a surcharge."
            action = "Check the rate card and request documentation or a credit for the excess."
    elif kind == "SLA Breach":
        observed += f" Delivery was due {row['promised_date']} UTC."
        cause = ("Transit delays may have caused the late delivery." if row["latest_status"] == "Delivered"
                 else "The shipment may be delayed or the delivery scan may be missing.")
        action = "Confirm delivery with the carrier and check the customer’s SLA terms."
    elif kind == "Stalled Shipment":
        observed += f" The latest scan is over {STALL_HOURS} hours old."
        cause = "The shipment may be held in transit or the tracking feed may be delayed."
        action = "Request the current location and next scan from the carrier."
    else:
        cause = "A scan may have been recorded against the wrong shipment."
        action = "Verify proof of delivery against the event sequence before updating the customer."
    return observed, cause, action


def explain(row):
    observed, cause, action = diagnosis(row)
    return f"Observed evidence\n{observed}\n\nPossible cause\n{cause}\n\nRecommended action\n{action}"


def email_drafts(row):
    if row.get("orphan") or isinstance(row.get("raw_evidence"), str):
        return {}
    oid = row["order_id"]
    drafts = {}
    if row["exception_type"] == "Billing Overcharge":
        carrier = row["carrier"]
        greeting = f"Hello {carrier} team" if carrier != "Unknown" else "Hello billing team"
        references = ", ".join(row.get("invoice_ids", []))
        charge = f"charges for {oid}" + (f" ({references})" if references else "")
        reason = ("The ERP marks this shipment as cancelled. " if row["order_status"] == "Cancelled"
                  else "")
        drafts["Carrier dispute notice"] = (
            f"Subject: Shipment billing review — {oid}\n\n{greeting},\n\n"
            f"Please review the {charge}. Our contracted rate is "
            f"${row['contracted_rate_cents']/100:.2f} and the recorded total is "
            f"${row['invoiced_cents']/100:.2f}. {reason}"
            f"We are disputing ${row['impact_cents']/100:.2f}. "
            "Please provide the supporting line items or issue a credit.\n\n"
            "Thank you,\nSwiftShip Logistics"
        )
    if (row["order_status"] != "Cancelled" and not row.get("tracking_conflict")
            and row["exception_type"] != "Orphan or Conflict"):
        status = {"InTransit": "In transit", "PickedUp": "Picked up",
                  "OutForDelivery": "Out for delivery"}.get(row["latest_status"], row["latest_status"])
        update = (f"The latest carrier update for {oid} was “{status}” at {row['latest_event_at']} UTC."
                  if row["latest_event_at"] else f"We are waiting for a carrier update for {oid}.")
        if row["latest_status"] != "Delivered":
            update += " We will share a revised delivery time as soon as the carrier confirms it."
        else:
            if row["latest_event_at"] > row["promised_date"]:
                update += " We apologize for the late delivery."
            update += " If you haven't received the shipment, please reply so we can check proof of delivery with the carrier."
        drafts["Customer shipment update"] = (
            f"Subject: Shipment update — {oid}\n\nHello {row['customer_name']},\n\n"
            f"{update}\n\nRegards,\nSwiftShip Logistics"
        )
    return drafts


def evidence(db_path=None):
    with closing(connect(db_path)) as con:
        return con.execute("SELECT * FROM quarantine ORDER BY source,record_id").fetchall()
