# SwiftShip — Revenue Intelligence & Logistics Assurance

## [Live Demo](https://swiftship-revenue-assurance.streamlit.app/)

[Customer handover](CUSTOMER_HANDOVER.md) · [Verified financial evidence](VERIFIED_EVIDENCE.md) · [Local setup](#run-from-a-fresh-checkout) · [Workflow demo](#operator-workflows)

SwiftShip Logistics needs to find billing errors and late shipments across three systems that report the same orders differently. This five-page Streamlit application compares ERP promises and contract rates with carrier scans and invoice charges. Operations can trace each finding back to the source, and Finance can prioritize disputes by dollar impact.

> **Shared database and temporary storage** — All visitors can see decisions and corrections saved to the main database. Streamlit Community Cloud may delete the local SQLite file, including those changes and their history. Use synthetic data and an operator alias. For private practice, choose **Data health & quarantine → Simulate dirty feed**.

## Financial findings

The supplied synthetic batch contains 60 orders. At the fixed reporting time of 30 December 2026, 12:00 UTC, 59 findings produce one positive exposure per affected order.

| Measure | Fresh database | Interpretation |
| --- | ---: | --- |
| Total attributed exposure | **$4,662** | 35 orders after excluding $800 of overlapping estimates |
| Billing discrepancies | $3,212 | 22 orders flagged for excess rates, multiple charges or billed cancellations |
| Estimated SLA exposure | $1,450 | 13 breaches retain an estimate after overlap |
| SLA breach rate | 33.3% | 11 late deliveries and 8 overdue shipments among 57 eligible orders |
| Stalled shipments | 8 | All eight overlap a higher-priority finding |

The [three highest-value fixes](CUSTOMER_HANDOVER.md#top-3-fixes-by-amount-at-risk) address $1,450 in estimated delivery penalties, $1,319 in rate differences and $1,217 in additional charges. Five unmatched invoices totaling **$750** are on hold for ERP verification and excluded from exposure.

The three largest individual cases total **$999**. Investigate a possible duplicate posting and rate variance on ORD-0004, cancellation terms on ORD-0051 and the second charge on ORD-0002. The ledger shows potential disputes and modeled penalties. It contains no confirmed credit postings or evidence of realized monthly savings.

## Technology and data flow

Python 3.12 runs the pipeline. SQLite stores the evidence and audit history. Pandas prepares the report, Plotly renders the charts, Streamlit serves the application and pytest runs the regression suite. The four direct packages are pinned in [requirements.txt](requirements.txt). SQLite ships with Python. No API key, external account or paid service is needed to use the application.

1. [Ingestion](src/ingestion.py) reads [ERP orders](data/orders.csv), [carrier events](data/tracking_events.json) and [invoices](data/invoices.csv). It normalizes dates and USD amounts, removes repeats, retains unmatched records and quarantines malformed inputs with their original payload and reason.
2. [SQLite](src/database.py) initializes automatically. [Reconciliation](src/reconciliation.py) matches orders, sorts scans by event time and applies fixed rules for SLA breaches, overcharges, stalls and orphan or conflicting evidence. Financial rules use integer cents.
3. [Reporting](src/report.py) supplies the five views registered in [app.py](app.py). [Diagnosis](src/diagnosis.py) uses recorded facts to produce explanations and carrier and customer drafts for human review.
4. [Decisions](src/workflow.py) and [corrections](src/replay.py) write audit entries in SQLite. The [simulator](src/simulation.py) uses the same ingestion logic with separate temporary files.

## Run from a fresh checkout

Use **Python 3.12** with pip and virtual environment support. Start in the folder that contains `app.py`. On Ubuntu, install the matching `python3.12-venv` package if Python reports that `ensurepip` is missing. The initial dependency installation requires a package source. The application uses the included files and requires no service credentials.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Linux or macOS**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

**Install, check and start** in the activated environment.

```sh
python -m pip install -r requirements.txt
python -m pip check
python -m pytest -q
python -m streamlit run app.py
```

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python` in each command. If the Windows launcher is unavailable, use a Python 3.12 interpreter to create the environment. The tests use temporary SQLite databases.

Open the local URL printed by Streamlit, usually `http://localhost:8501`. If another app occupies the port, add `--server.port 8502` to the run command. Use the upper-left arrow to reopen the sidebar if your browser has it collapsed. Stop the server with Ctrl+C.

The first dashboard session builds `swiftship.db` in the writable project root. The three feeds are already in [data/](data/). Running [the generator](src/seed_data.py) replaces them and is unnecessary for setup. For a clean comparison, start from a fresh copy of the source files in a separate directory. The app imports existing data idempotently and upgrades the previous quarantine schema in a transaction, retaining the old rows in `quarantine_legacy`.

## Verify the demo

**All 106 tests passed on Windows.** Run `python -m pytest -q` from the repository root to repeat the [test suite](tests/). It covers Streamlit page interactions, database initialization and upgrades, financial reconciliation, email grounding, workflow history, duplicate replay, simulation isolation, time zone conversion and unreadable feeds.

The figures below describe a fresh database. Corrections made by other visitors can change the live demo.

1. **Executive overview** should show $4,662 across 35 orders, $3,212 confirmed billing differences, $1,450 estimated SLA exposure and 19/57 breaches (33.3%). The queue prioritizes ORD-0004, ORD-0051 and ORD-0002.
2. **Exception investigator** opens from **Investigate**. Try ORD-0004. Compare its $192 contract with two $274 invoices, review the $356 dispute and expand both email drafts. Filters combine carrier, tier, exception and severity with literal order search. **Export CSV** includes every filtered result across pages.
3. **Shipment timeline** opens from **View timeline** for the selected order. ORD-0004 arrived six hours early. To see an overdue customer email, return to **Exception investigator**, click **Reset**, search for **ORD-0042** and select **Overdue delivery**. Expand **Customer shipment update** to see the last confirmed scan and when to expect a revised delivery time.
4. **Revenue recovery** ranks preventive actions under **Top fixes by exposure**. For ORD-0004, the first invoice contributes an $82 rate difference and the second contributes $274 in additional charges. The five unmatched invoices appear separately as $750 unverified, on hold. No credit or recovery ledger is present.
5. **Data health & quarantine** shows 374 input records, 355 accepted including ten orphans, 17 exact repeats and two quarantined payloads. Look up UNKNOWN-001 in the investigator to compare the unmatched tracking and invoice records.

## Operator workflows

The three implemented stretch features are exception decisions with an audit log, isolated dirty-feed simulation and quarantine correction with validated replay. To try a correction without changing the shared database, start with **Simulate dirty feed**.

### Review an exception

1. Open **Exception investigator**, choose ORD-0004 and review its invoices and contract.
2. Under **Exception workflow**, enter an operator alias. **Approve Dispute** records an internal decision on a billing discrepancy. **Escalate** flags a case for review. **Mark Resolved** closes the current review. Approval is unavailable for non-billing findings.
3. Open **Audit log** to see each operator, UTC time, action and previous and new status. Return to the same exception to check persistence.

Decisions persist in SQLite `workflow_log`. The latest transition for that case and evidence determines its status. Duplicate clicks, invalid transitions and stale submissions cannot add a second decision. Resolution is final for the reviewed evidence. An amended invoice ledger requires fresh billing review, and prior decisions remain visible. Status changes never send email, post a credit, remove financial findings or reduce exposure.

### Simulate a dirty feed safely

1. In **Data health & quarantine**, click **Simulate dirty feed**. Each click produces fresh IDs and runs the same CSV and JSON ingestion code in a private temporary directory and SQLite database.
2. Inspect the last batch. Eight rows yield two accepted unmatched records, two exact repeats and four rejections. Both ERP rows use the renamed column `delivery_due`. A bad timestamp and a malformed amount account for the other two failures.
3. Expand **Correct a simulated record**. Select `SIM-0001-A` in the first batch, enter a demo alias and click **Map delivery_due to promised_date**. Check that the date matches the original record. Select **Validate correction**, then **Replay correction**. The waiting event and invoice now match that ERP order. The main dashboard totals stay unchanged.
4. **Reset simulation** discards only this session’s simulated records and correction history. Use the main **Correct and replay** section only for changes intended to persist in the dashboard database.

### Correct a quarantined record

1. In **Data health & quarantine → Correct and replay**, select the rejection, read the reason and expand **Original rejected payload**. Use the correct source value from verified evidence. The seed files do not identify the intended amount or timestamp for their malformed rows.
2. Enter a demo alias and edit one JSON object, keeping known record and order IDs. **Validate correction** tests the normal ingestion path inside a rolled-back database savepoint. The attempt is logged. Changing the proposal or operator requires validation again.
3. **Replay correction** revalidates the input and saves the accepted record and its history in one transaction. The original rejection remains under **Original rejected payload**, with every submitted edit under **Correction history**. Invalid edits show the failure and leave the item pending. A valid row without an ERP match follows normal orphan handling.
4. Revisit the investigator or timeline to check the new evidence. Main-database corrections can change exposure and the SLA rate. Replay succeeds at most once per rejection. Refreshing the dashboard or importing the original feeds again cannot add the same correction twice.

The editor accepts one JSON object up to 16,384 characters. It rejects future scans and invoices beyond the reporting cutoff, duplicate field names, conflicting IDs and amounts that could overflow totals or lose cent precision in the display. The dashboard counts pending rejections separately from replayed records. The `quarantine` table retains the original data and `replay_log` records submitted corrections, results, operators and UTC times. Source files are never edited by these controls. An accepted correction has no in-app undo. Use the simulation for practice.

**Demo limits.** Operator names are self-reported. Everyone using one dashboard database shares its decisions and corrections. Before using real customer data, provide authentication, authorization, persistent storage and backups. Keep synthetic data only on a public demo.

## Ingestion and evidence

- [Ingestion](src/ingestion.py) reads UTF-8 CSV orders and invoices, plus a JSON array of carrier events. Timestamps use YYYY-MM-DD with a space or T, DD/MM/YYYY or MM-DD-YYYY, followed by HH:MM:SS. Times without a zone are treated as **UTC**. A trailing `Z` means UTC, and numeric offsets are converted to UTC. For example, `2026-12-10T04:30:00+05:30` becomes `2026-12-09 23:00:00` UTC. The fixed reporting time is 2026-12-30 12:00 UTC.
- If a feed is missing or unreadable, the other feeds still load. **Data health & quarantine** records one failure for that file, including the filename and reason. Invalid UTF-8 is preserved as hexadecimal bytes. Restore the file and rerun ingestion before acting on incomplete results.
- USD values accept unsigned whole numbers or one or two decimal digits, optional leading dollar signs and correctly grouped thousands, such as `80`, `80.5`, `$80.50` and `$1,234.56`. Quote CSV fields containing commas. The invoice currency must be USD. The parser validates separators, range and precision before converting to integer cents. It rejects negative values, non-finite values, unsupported currencies and fractions of a cent.
- The first valid ID within each source owns the record. Repeated ERP values are compared after normalization. Events and invoices use the decoded payload. Conflicting reuse goes to quarantine. Unmatched events and invoices retain their original fields until an ERP order arrives. They can then be matched without resending the child feed.
- Rejected rows retain their source, identifier when available, exact failure reason and original decoded values. A canonical JSON fingerprint preserves different bad payloads under the same ID and reason. A syntactically unreadable JSON document is preserved as one failed input when record boundaries are unreliable. Investigate feed failures before acting on delivery estimates.
- The [SQLite schema](src/database.py) uses primary keys, foreign keys and indexed lookups. Ingestion serializes writers. The dashboard reads one snapshot per refresh. Counts describe the supplied snapshot. A changed or partial feed may differ from the cumulative contents of a reused database.

## Reconciliation policy

| Rule | Decision |
| --- | --- |
| Billing | A single charge must exceed contract by **more than $1.00**. Attribute the full excess. For multiple distinct invoice IDs, flag any positive excess of their sum over one contract. Validate whether charges represent separate services before requesting credit. |
| Cancellation | Dispute the full positive amount billed for a cancelled order. Zero-dollar invoices create no dispute. Exclude cancelled orders from SLA and stall metrics. |
| SLA | A delivery after its promise or an undelivered eligible order past the deadline is a breach. Use $150 per Enterprise breach and $50 per Standard breach as demo estimates. Divide breached orders by eligible orders. |
| Stalled | Select the latest event by timestamp, breaking ties by ID. PickedUp, InTransit, Delayed and OutForDelivery qualify only after **more than 48 hours** without an update. Estimate $25 per case. |
| Conflicting status | A pre-delivery state at or after a delivery scan makes the history disputed. For example, an InTransit scan dated after Delivered triggers review even if another Delivered scan follows. Withhold delay estimates and customer updates. Exclude the shipment from the SLA denominator until verified. Independently supported billing remains eligible. The seed has only orphans in this category. The [conflict test](tests/test_reconciliation.py) exercises the contradictory sequence. |
| Attribution | Assign one positive amount per order in priority order of billing, SLA, then stall. Keep overlapping findings visible at zero attributed dollars. Unmatched sources and conflict flags have zero assigned impact. Use the ERP carrier or Unknown when blank. |
| Severity | Critical begins at $300, High at $100, Moderate above $0. Zero-dollar conflicts and orphans receive Review. Other zero-dollar rows are Informational. |

The [configuration](src/config.py) defines rates, tolerances, active scans and attribution priority. [Reconciliation](src/reconciliation.py) calculates impact. [Diagnosis](src/diagnosis.py) separates recorded evidence, likely causes and actions. Templates generate drafts for human review. The app has no send action.

## Deployment on Streamlit Community Cloud

The [live application](https://swiftship-revenue-assurance.streamlit.app/) runs on [Streamlit Community Cloud](https://share.streamlit.io/). To reproduce the deployment, use the following [deployment settings](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy).

| Setting | Value |
| --- | --- |
| Repository | [harshkeshri24/AntBox-Assignment](https://github.com/harshkeshri24/AntBox-Assignment) |
| Branch | `main` |
| Main file path | `app.py` at the repository root |
| Advanced settings → Python version | `3.12` |
| Secrets | Leave empty |
| Dependencies | Root `requirements.txt`, automatically detected |
| Streamlit theme | Root [`.streamlit/config.toml`](.streamlit/config.toml) |
| [Sharing](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app) | This app is public and searchable |

The first session creates SQLite and imports the bundled files. No seed command, database upload or additional startup script is required. To check public access, open the repository and demo in a signed-out browser, try the filters and inspect the evidence for ORD-0004 and UNKNOWN-001.

**SQLite persistence.** [Community Cloud does not guarantee local file persistence](https://docs.streamlit.io/develop/concepts/connections/connecting-to-data). If the local database disappears, the next session rebuilds the synthetic baseline from Git. Decisions, replayed corrections and their history cannot be reconstructed from those files. A durable service would need persistent storage, backups and access controls.
