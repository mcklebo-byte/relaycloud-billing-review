# RelayCloud October 2026 Billing Review Workbench

Reusable workflow that checks customer contracts and usage against billing and the October books.
Proposals only: nothing is posted and no invoice is created.

## Run
```
pip install -r requirements.txt
python run.py                 # writes output/RelayCloud_Oct2026_Review.xlsx + CSVs
streamlit run app.py          # live reviewer screen with inputs and a Rerun button
python -m pytest -q test_core.py     # 8 tests: rounding, allowance split, catch-up, gates, findings
```
Inputs (all in this one folder): 12 CSV exports, 32 executed order forms/amendments, `policy.yaml` (cutoff, approvals, verified owners).
Change a CSV, the policy, or a Controller decision in the app, rerun, and the **Rerun diff** tab shows what moved.

## Pipeline
1. **Ingest and gates** (`ingest.py`): 11 row counts, 1,925 rows to 1,924 unique usage records, 61 daily batch controls tie after dedupe.
2. **Terms** (`terms.py`): reads each order form/amendment into `output/terms.csv` with source file, page and the quoted line. Amendments change only named terms.
3. **Engines** (`engine.py`): allowance (day-weighted, rounded once), overage, platform revenue (service days / 365, monthly rounding, last month absorbs the remainder). Decimal, half up.
4. **Findings and journals** (`review.py`): expected vs actual for usage, platform invoices, accruals and GL; labels Error / Valid / Uncertain / Follow-up.
5. **Report** (`report.py`): workbook with Summary, Findings, Journals, Billing proposals, Usage, Platform billing, Revenue, 1150 roll-forward, Exposure, Terms, Judgment calls, Gates, Rerun diff.

## October findings (7 errors)
| Customer | Finding | USD |
|---|---|---|
| Cedar Harbor Labs | Amendment not loaded to billing; billed on 30,000 allowance, correct October allowance is 37,742. Invoice and accrual overstated | -3,096.80 |
| Juniper Signal Works | Billed at 0.05/run, contract rate is 0.16. Invoice and accrual understated | +3,135.22 |
| Yarrow Ridge | Overage of 25,619 runs, but no usage invoice and no accrual | +3,074.28 |
| Beacon Marsh | Invoice billed 13,443 excess runs, correct is 14,443. Accrual already right | +100.00 |
| Meridian Process Systems | Upgrade increment (12,000 x 16 / 365) not recognized or billed; plan not updated | +526.03 |
| Cedar Harbor, Meridian | Root cause: amendments have blank `billing_loaded_at` in the register | n/a |

Valid explanations: Zephyr concession already in the accrual with one credit note issued; Alder void credit note has no effect; one repeated usage row counted once; annual customers have no October platform invoice but still earn revenue; Aspen Vale and Willow Passage have no overage so no usage invoice.
Uncertain: unverified workspace `pa_676b6b455e0887` (49,762 runs, not assigned, conditional exposure 390.48 to 19,904.80); Willow Passage USD 250 request has no approval, so no credit is proposed.
Follow-up (later service): Meridian's Nov 1 platform invoice is 4,000.00, amendment requires 5,000.00.

## Proposed October journals (posting period Oct 2026, balanced)
JE-01 Cedar: Dr 4010 / Cr 1150 3,096.80 · JE-02 Juniper Signal: Dr 1150 / Cr 4010 3,135.22 · JE-03 Yarrow: Dr 1150 / Cr 4010 3,074.28 · JE-04 Meridian: Dr 2200 / Cr 4000 526.03 · JE-05 Meridian reclass: Dr 1160 / Cr 2200 526.03.
Net October revenue effect +3,638.73 (usage +3,112.70, platform +526.03). Billing documents use November issue dates (see Billing proposals).

## Judgment calls and limits
- Unverified workspace is never assigned by elimination; set `verified_workspace_owners` in the policy once Product Operations confirms.
- Unapproved concession requests have no accounting effect.
- Platform revenue is recognized by service days; the day-based billing allocation is shown beside it, not substituted for it.
- Terms are extracted by pattern matching, so check the Terms tab quotes against the documents.
- Controller approval is required before any correction is posted or issued.
