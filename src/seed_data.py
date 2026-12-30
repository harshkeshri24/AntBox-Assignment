
import csv
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

# Reproducible dataset
random.seed(42)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(exist_ok=True)

# Fixed reference time for consistent demo results
AS_OF = datetime(2026, 12, 30, 12, 0)

CARRIERS = ["FedEx", "DHL", "UPS", "BlueDart"]

orders = []
tracking_events = []
invoices = []


def format_date(date, index):
    """Introduce mixed date formats."""
    formats = [
        "%Y-%m-%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%m-%d-%Y %H:%M:%S"
    ]
    return date.strftime(formats[index % 3])


def add_event(order_id, status, timestamp):
    tracking_events.append({
        "event_id": f"EVT-{len(tracking_events) + 1:04d}",
        "order_id": order_id,
        "status": status,
        "timestamp": timestamp.isoformat()
    })


# -----------------------------------
# SYSTEM 1: ERP Orders
# -----------------------------------

for i in range(1, 61):

    order_id = f"ORD-{i:04d}"
    carrier = random.choice(CARRIERS)

    tier = random.choice(["Enterprise", "Standard"])

    order_date = AS_OF - timedelta(
        days=random.randint(8, 25)
    )

    promised_date = order_date + timedelta(days=4)

    order_value = random.randint(500, 5000)
    contracted_rate = random.randint(80, 350)

    cancelled = i % 17 == 0

    orders.append({
        "order_id": order_id,
        "customer_name": f"Customer-{i:03d}",
        "customer_tier": tier,
        "carrier": carrier,
        "order_date": format_date(order_date, i),
        "promised_date": format_date(promised_date, i),
        "order_value": order_value,
        "contracted_rate": contracted_rate,
        "order_status": "Cancelled" if cancelled else "Active"
    })

    # -----------------------------------
    # SYSTEM 2: Carrier Tracking
    # -----------------------------------

    if not cancelled:

        add_event(
            order_id,
            "PickedUp",
            order_date + timedelta(hours=2)
        )

        add_event(
            order_id,
            "InTransit",
            order_date + timedelta(days=1)
        )

        if i % 7 == 0:

            # Stalled shipment
            add_event(
                order_id,
                "Delayed",
                order_date + timedelta(days=2)
            )

        else:

            if i % 5 == 0:
                # Late delivery
                delivered_at = promised_date + timedelta(days=2)
            else:
                # On-time delivery
                delivered_at = promised_date - timedelta(hours=6)

            add_event(
                order_id,
                "OutForDelivery",
                delivered_at - timedelta(hours=4)
            )

            add_event(
                order_id,
                "Delivered",
                delivered_at
            )

    # -----------------------------------
    # SYSTEM 3: Billing Ledger
    # -----------------------------------

    invoice_amount = contracted_rate

    if i % 4 == 0:
        # Billing overcharge
        invoice_amount += random.randint(25, 150)

    invoices.append({
        "invoice_id": f"INV-{i:04d}",
        "order_id": order_id,
        "carrier": carrier,
        "invoice_date": format_date(
            order_date + timedelta(days=6), i
        ),
        "amount": f"${invoice_amount:.2f}"
        if i % 3 == 0 else f"{invoice_amount:.2f}",
        "currency": "USD"
    })


# -----------------------------------
# INTRODUCE INTENTIONAL DATA FAULTS
# -----------------------------------

# Fault 1: Duplicate ERP orders
orders.extend([
    orders[0].copy(),
    orders[5].copy()
])

# Fault 2: Missing carrier code
orders[9]["carrier"] = ""

# Fault 3: Duplicate tracking webhooks
tracking_events.extend([
    event.copy() for event in tracking_events[:10]
])

# Fault 4: Orphan tracking events
for i in range(1, 6):
    add_event(
        f"UNKNOWN-{i:03d}",
        "InTransit",
        AS_OF - timedelta(days=3)
    )

# Fault 5: Invalid tracking timestamp
tracking_events.append({
    "event_id": "EVT-INVALID",
    "order_id": "ORD-0001",
    "status": "Delivered",
    "timestamp": "invalid-date"
})

# Fault 6: Out-of-order tracking events
random.shuffle(tracking_events)

# Fault 7: Exact duplicate invoices
invoices.extend([
    invoice.copy() for invoice in invoices[:5]
])

# Fault 8: Duplicate shipment charges
for i in range(5):
    duplicate = invoices[i].copy()
    duplicate["invoice_id"] = f"INV-DUP-{i + 1:03d}"
    invoices.append(duplicate)

# Fault 9: Orphan invoices
for i in range(1, 6):
    invoices.append({
        "invoice_id": f"INV-ORPHAN-{i:03d}",
        "order_id": f"UNKNOWN-{i:03d}",
        "carrier": "DHL",
        "invoice_date": "2026-12-20 10:00:00",
        "amount": "150.00",
        "currency": "USD"
    })

# Fault 10: Invalid invoice amount
invoices.append({
    "invoice_id": "INV-INVALID",
    "order_id": "ORD-0002",
    "carrier": orders[1]["carrier"],
    "invoice_date": "2026-12-20 10:00:00",
    "amount": "not-a-number",
    "currency": "USD"
})


# -----------------------------------
# SAVE DATASET FILES
# -----------------------------------

def save_csv(filename, records):
    with open(
        DATA_DIR / filename,
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=records[0].keys()
        )

        writer.writeheader()
        writer.writerows(records)


save_csv("orders.csv", orders)
save_csv("invoices.csv", invoices)

with open(
    DATA_DIR / "tracking_events.json",
    "w",
    encoding="utf-8"
) as file:

    json.dump(tracking_events, file, indent=4)


print("=" * 45)
print("SWIFTSHIP LOGISTICS - DATASET GENERATED")
print("=" * 45)
print(f"ERP orders:       {len(orders)}")
print(f"Tracking events:  {len(tracking_events)}")
print(f"Invoices:         {len(invoices)}")
print(f"Data directory:   {DATA_DIR}")
print("=" * 45)
print("Messy dataset generated successfully!")
