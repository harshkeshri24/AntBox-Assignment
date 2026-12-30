"""Demo contract. All naive timestamps represent UTC and all amounts are USD cents."""
from datetime import datetime

AS_OF = datetime(2026, 12, 30, 12, 0)
CURRENCY = "USD"
BILLING_TOLERANCE_CENTS = 100  # A single invoice must exceed contract by more than $1.
MULTIPLE_INVOICE_TOLERANCE_CENTS = 0
SLA_PENALTY_RATES = {"Enterprise": 15000, "Standard": 5000}
STALL_HOURS = 48
STALLED_EXPOSURE_CENTS = 2500
ACTIVE_SCANS = ("PickedUp", "InTransit", "Delayed", "OutForDelivery")
TRACKING_STATUSES = (*ACTIVE_SCANS, "Delivered")

BILLING = "Billing Overcharge"
SLA = "SLA Breach"
STALL = "Stalled Shipment"
CONFLICT = "Orphan or Conflict"
ATTRIBUTION_PRIORITY = (BILLING, SLA, STALL)
