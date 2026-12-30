# SwiftShip evidence notes

Supporting calculations for the candidate's own analysis. The reporting cutoff is **30 December 2026, 12:00 UTC**. The three synthetic feeds lack timezone offsets. All timestamps are interpreted as UTC.

## Source reconciliation

| Feed | Raw | Matched | Preserved orphans | Exact repeats | Quarantined |
| --- | ---: | ---: | ---: | ---: | ---: |
| ERP | 62 | 60 | 0 | 2 | 0 |
| Tracking | 236 | 220 | 5 | 10 | 1 |
| Invoices | 76 | 65 | 5 | 5 | 1 |
| Total | 374 | 345 | 10 | 17 | 2 |

- 355 accepted rows include ten orphan records across five unknown order references. The $750 face value of unmatched invoices awaits ERP validation and contributes $0.
- Quarantine contains EVT-INVALID on ORD-0001 with timestamp `invalid-date` and INV-INVALID on ORD-0002 with amount `not-a-number`. The rejection rate is 2/374 = 0.53%. Orphan rate is 10/374 = 2.67%.
- The ERP carrier is blank on ORD-0010. Its $150 estimate remains under Unknown even though the invoice says DHL. The reporting policy uses ERP attribution.
- The files contain eight stale shipments. Outage frequency and downtime require carrier availability telemetry.

## Financial reconciliation

| Finding | Count | Gross | Excluded for overlap | Attributed |
| --- | ---: | ---: | ---: | ---: |
| Billing discrepancy | 22 | $3,212 | $0 | $3,212 |
| SLA breach | 19 | $2,050 | $600 | $1,450 |
| Stalled shipment | 8 | $200 | $200 | $0 |
| Orphan or conflict | 10 | $0 | $0 | $0 |
| **Total** | **59** | **$5,462** | **$800** | **$4,662** |

The 35 positive orders each contribute once. Billing wins first, then SLA, then stalls. Six SLA estimates overlap billing. All eight stalls overlap SLA, and two of those also overlap billing. All ten seed findings in the last category are orphans. An unresolved delivery conflict would exclude the order from the SLA numerator and denominator, stall pricing and customer updates. Billing remains independently assessable.

- **Billing** accounts for 68.9% of attributed exposure. The 22 orders comprise 14 rate-only cases ($1,237), five with separate charges ($1,299) and three billed cancellations ($676). Splitting the $82 initial rate excess out of ORD-0004 gives $1,319 in rate differences, $1,217 in additional charges and $676 in cancellation charges. Both breakdowns describe the same $3,212.
- **SLA** covers 60 orders less three cancellations. Of 49 delivered shipments, 11 arrived late. Eight shipments were overdue and undelivered. Enterprise has 11/32 breaches and Standard 8/25. Overall 19/57 = 33.3%. The configured $150/$50 estimates apply to eight Enterprise and five Standard orders after overlap.
- **Carrier exposure** totals FedEx $1,352, DHL $1,346, BlueDart $945, UPS $869 and Unknown $150.

## Highest-priority evidence

| Order | Recorded evidence | Attributed amount |
| --- | --- | ---: |
| ORD-0004 · FedEx | INV-0004 and INV-DUP-004 each billed $274 on 11 Dec at 12:00. Contract $192. EVT-0016 delivered 9 Dec at 06:00. Check a possible duplicate and $82 rate excess. | $356 |
| ORD-0051 · DHL | INV-0051 billed $347 on 26 Dec at 12:00 against a $347 contract. ERP marks it cancelled. The cancellation timestamp is unavailable. Check cancellation terms. | $347 |
| ORD-0002 · DHL | INV-0002 and INV-DUP-002 each billed $296 on 11 Dec at 12:00. Contract $296. EVT-0008 delivered 9 Dec at 06:00. Verify whether the second service was authorized. | $296 |

The three amounts sum to $999. A confirmed difference means a comparison against the demo contract rule. Actual service authorization, refunds, credit postings and paid penalties require additional records.

## Assumptions and measurable evidence

Orders span 5–22 December 2026. A monthly scenario requires a comparable number of batches per month, a billing credit rate and a fraction of penalties avoided. For one comparable batch, the modeled opportunity is $3,212 × credit rate + $1,450 × avoidance rate. At 100% for both the ceiling is $4,662. The $18,000 monthly figure is scenario context. The feeds contain no history of realized savings.

Available measures include breaches per eligible order, stale active shipments per active shipment, and quarantine and orphan rates per raw record. Actual credits per month, validated dispute recovery rate and time to resolution require credit, claim and closure records. Future operational inputs include stable ERP keys, rate cards and cancellation terms, carrier retries and outage telemetry, customer contacts and access controls.

[Calculation rules](src/config.py) · [Reconciliation](src/reconciliation.py) · [Regression tests](tests/test_reliability_rules.py)
