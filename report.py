"""Reviewer workbook, CSV exports and rerun diff."""
import json, csv
from pathlib import Path
from decimal import Decimal
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from money import D

HDR = PatternFill("solid", fgColor="16202C"); HF = Font(bold=True, color="FFFFFF", name="Arial", size=10)
BASE = Font(name="Arial", size=10)
TYPE_STYLE = {"Error": ("FBE9E9", "9B1C1C"), "Valid": ("E6F2EA", "14532D"), "Uncertain": ("FFF1DC", "8A4B00"), "Follow-up": ("E8EEF9", "1D3A6B")}
MONEY = '#,##0.00;(#,##0.00);"-"'

def f(x):
    if isinstance(x, Decimal): return float(x)
    if x is None or (isinstance(x, float) and x != x): return None
    return x

def sheet(wb, name, df, widths=None, money=(), note=None):
    ws = wb.create_sheet(name); r0 = 1
    if note:
        ws.cell(1, 1, note).font = Font(name="Arial", size=10, italic=True, color="4A5568"); r0 = 3
    for j, c in enumerate(df.columns, 1):
        x = ws.cell(r0, j, c); x.fill = HDR; x.font = HF; x.alignment = Alignment(wrap_text=True, vertical="center")
    for i, row in enumerate(df.itertuples(index=False), r0 + 1):
        for j, v in enumerate(row, 1):
            c = ws.cell(i, j, f(v)); c.font = BASE; c.alignment = Alignment(wrap_text=True, vertical="top")
            if df.columns[j - 1] in money: c.number_format = MONEY
    for j, c in enumerate(df.columns, 1):
        w = (widths or {}).get(c, max(12, min(48, int(df[c].astype(str).str.len().quantile(.9)) + 2 if len(df) else 12)))
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = ws.cell(r0 + 1, 1); ws.auto_filter.ref = f"A{r0}:{get_column_letter(len(df.columns))}{r0 + len(df)}"
    return ws

def journal_rows(R):
    rows = []
    for n, j in enumerate(R["journals"], 1):
        for acct, dr, cr in j["legs"]:
            rows.append(dict(JE=f"JE-{n:02d}", Finding=j["ref"], Customer=j["customer"], **{"NetSuite ID": j["ns_id"]},
                             **{"Posting period": "Oct 2026", "Account": acct, "Debit": dr, "Credit": cr, "Memo": j["memo"]}))
    return pd.DataFrame(rows)

def make_diff(R, out_dir):
    p = Path(out_dir) / "last_run.json"
    cur = {f"{r.customer}|{r.category}": [str(r.amount), r.type] for r in R["findings"].itertuples()}
    jt = {f"{r['ref']}|{r['customer']}|{r['memo']}": str(sum(d for _, d, _ in r["legs"])) for r in R["journals"]}
    snap = dict(findings=cur, journals=jt)
    rows = []
    if p.exists():
        old = json.load(open(p))
        for k in sorted(set(cur) | set(old["findings"])):
            a, b = old["findings"].get(k), cur.get(k)
            if a != b:
                rows.append(("Finding", k, "removed" if b is None else ("added" if a is None else "changed"), str(a), str(b)))
        for k in sorted(set(jt) | set(old["journals"])):
            a, b = old["journals"].get(k), jt.get(k)
            if a != b:
                rows.append(("Journal", k, "removed" if b is None else ("added" if a is None else "changed"), str(a), str(b)))
        first = False
    else:
        first = True
    json.dump(snap, open(p, "w"), indent=1)
    return pd.DataFrame(rows, columns=["Kind", "Item", "Change", "Previous", "Current"]), first

def write_all(R, pol, out_dir):
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    diff, first = make_diff(R, out)
    F = R["findings"].copy(); F["amount"] = F.amount.map(f)
    F = F[["id", "customer", "period", "type", "category", "amount", "evidence", "next_step", "basis"]]
    F.columns = ["ID", "Customer", "Period", "Type", "Category", "Amount (USD)", "Evidence", "Recommended next step", "Source basis"]
    J = journal_rows(R)
    wb = Workbook(); wb.remove(wb.active)
    # Summary (formulas reference other tabs)
    ws = wb.create_sheet("Summary"); ws.sheet_view.showGridLines = False
    ws["A1"] = "RelayCloud October 2026 billing review"; ws["A1"].font = Font(name="Arial", size=16, bold=True)
    ws["A2"] = f"Cutoff {pol['cutoff']} · proposals only, nothing posted · figures in USD"; ws["A2"].font = Font(name="Arial", size=10, italic=True)
    gate_ok = all(g[3] for g in R["gates"])
    items = [("Data gates", "PASSED" if gate_ok else "FAILED - see Gates tab"),
             ("Errors to fix", '=COUNTIF(Findings!D:D,"Error")'), ("Uncertain items", '=COUNTIF(Findings!D:D,"Uncertain")'),
             ("Valid explanations", '=COUNTIF(Findings!D:D,"Valid")'), ("Later-service follow-ups", '=COUNTIF(Findings!D:D,"Follow-up")'),
             ("Proposed journal entries", len(R['journals'])),
             ("Journals balance (Dr - Cr)", f'=ROUND(SUM(Journals!G4:G{3 + len(J)})-SUM(Journals!H4:H{3 + len(J)}),2)'),
             ("Oct revenue impact, usage 4010", f'=SUMIFS(Journals!H4:H{3 + len(J)},Journals!F4:F{3 + len(J)},"4010")-SUMIFS(Journals!G4:G{3 + len(J)},Journals!F4:F{3 + len(J)},"4010")'),
             ("Oct revenue impact, platform 4000", f'=SUMIFS(Journals!H4:H{3 + len(J)},Journals!F4:F{3 + len(J)},"4000")-SUMIFS(Journals!G4:G{3 + len(J)},Journals!F4:F{3 + len(J)},"4000")'),
             ("Unverified usage (runs)", int(R["unmapped"].units.sum())),
             ("Conditional exposure, min", f"=MIN(Exposure!D4:D{3 + len(R['exposure'])})"), ("Conditional exposure, max", f"=MAX(Exposure!D4:D{3 + len(R['exposure'])})")]
    for i, (k, v) in enumerate(items, 4):
        ws.cell(i, 1, k).font = Font(name="Arial", size=11, bold=True); c = ws.cell(i, 2, v); c.font = Font(name="Arial", size=11)
        c.number_format = '#,##0.00;(#,##0.00);"-"' if "impact" in k or "exposure" in k or "balance" in k else "#,##0"
    ws.column_dimensions["A"].width = 38; ws.column_dimensions["B"].width = 28
    ws.cell(17, 1, "Tabs: Findings, Journals, Billing proposals, Usage, Platform billing, Revenue, 1150 roll-forward, Exposure, Terms, Judgment calls, Gates, Rerun diff").font = Font(name="Arial", size=10, italic=True)
    ws2 = sheet(wb, "Findings", F, widths={"Evidence": 70, "Recommended next step": 48, "Customer": 30, "Category": 28, "Source basis": 30}, money=("Amount (USD)",))
    for row in ws2.iter_rows(min_row=2, min_col=4, max_col=4):
        for c in row:
            if c.value in TYPE_STYLE:
                bg, fg = TYPE_STYLE[c.value]; c.fill = PatternFill("solid", fgColor=bg); c.font = Font(name="Arial", size=10, bold=True, color=fg)
    jw = sheet(wb, "Journals", J, money=("Debit", "Credit"), widths={"Memo": 48, "Customer": 30}, note="Proposed October entries (posting period Oct 2026). Not posted. Each links to a finding.")
    n = len(J); jw.cell(n + 5, 6, "Total").font = Font(bold=True, name="Arial")
    for col in (7, 8):
        L = get_column_letter(col); c = jw.cell(n + 5, col, f"=SUM({L}4:{L}{n + 3})"); c.number_format = MONEY; c.font = Font(bold=True, name="Arial")
    B = R["billing_docs"].copy(); B.columns = ["Finding", "Customer", "Document", "Against invoice", "Amount (USD)", "Issue date", "Note"]
    sheet(wb, "Billing proposals", B, money=("Amount (USD)",), widths={"Note": 55, "Customer": 30}, note="Proposed billing documents: Nov 2026 issue dates, October service period retained. Not created.")
    U = R["usage"][["customer", "units", "allowance", "overage_units", "rate", "gross_charge", "approved_concession", "net_consideration", "billed_units", "billed_amount", "billed_invoice", "billing_var", "posted_accrual", "accrual_var"]].copy()
    U.columns = ["Customer", "Verified runs", "Allowance", "Excess runs", "Rate", "Expected invoice", "Approved concession", "Expected accrual (net)", "Billed excess runs", "Billed amount", "Invoice", "Billing variance", "Posted accrual", "Accrual variance"]
    sheet(wb, "Usage", U, money=("Expected invoice", "Approved concession", "Expected accrual (net)", "Billed amount", "Billing variance", "Posted accrual", "Accrual variance"), note="Usage shown separately from platform. Variance = actual - expected. Unverified workspace excluded.")
    P = R["platform_billing"][["customer", "issue", "period_end", "expected", "actual", "invoice", "variance", "alloc_to_month"]].copy()
    P["issue"] = P.issue.astype(str); P["period_end"] = P.period_end.astype(str)
    P.columns = ["Customer", "Service from", "Service to (excl)", "Expected invoice", "Actual invoice", "Invoice", "Variance", "Billing allocated to Oct (day-based)"]
    sheet(wb, "Platform billing", P, money=("Expected invoice", "Actual invoice", "Variance", "Billing allocated to Oct (day-based)"), note="Platform invoices issued by cutoff. Day-based allocation is a billing view, not recognized revenue.")
    V = R["revenue"][["customer", "base_days", "base_revenue", "increment_days", "increment_revenue", "expected_revenue", "gl_recognized", "plan_recognized", "variance", "billing_allocated_to_month"]].copy()
    V.columns = ["Customer", "Base days", "Base revenue", "Increment days", "Increment revenue", "Expected Oct revenue", "GL recognized", "Plan recognized", "Variance", "Billing allocated to Oct"]
    sheet(wb, "Revenue", V, money=("Base revenue", "Increment revenue", "Expected Oct revenue", "GL recognized", "Plan recognized", "Variance", "Billing allocated to Oct"), note="Service days / 365, rounded once per month. Recommended plan update: add increment segment, keep base schedule.")
    sheet(wb, "1150 roll-forward", R["rollforward"], money=tuple(R["rollforward"].columns[1:]), note="Unbilled usage receivable by customer at Oct 31 after proposed corrections (before Nov 1 invoice release).")
    X = R["exposure"].copy(); X.columns = ["If workspace belonged to", "Current verified runs", "Unverified runs added", "Conditional extra charge"]
    sheet(wb, "Exposure", X, money=("Conditional extra charge",), note="Conditional only. No owner is verified, nothing is assigned or accrued. Zero if the workspace is internal.")
    T = R["terms"].copy(); T = T[["document_id", "document_type", "customer_name", "contract_id", "source_file", "source_page", "service_start", "service_end_inclusive", "billing_frequency", "platform_annual_fee", "monthly_allowance", "overage_rate", "effective_from", "evidence"]]
    for c in ("service_start", "service_end_inclusive", "effective_from"): T[c] = T[c].astype(str).replace({"NaT": "", "nan": ""})
    sheet(wb, "Terms", T, widths={"evidence": 80}, note="Extracted from executed PDFs. Check each row against the quoted source line. Amendments change only the named terms.")
    JC = pd.DataFrame([
        ("Zephyr Grove USD 100", "Approved (MSG-2026-109)", "Accrual already net; credit note issued; no second concession"),
        ("Willow Passage USD 250", "Not approved (MSG-2026-132)", "No credit or revenue reduction proposed"),
        ("Workspace pa_676b6b455e0887", "Unverified (MSG-2026-131)", "Not assigned by elimination; shown as conditional exposure"),
        ("Alder USD 50 credit note", "Void (MSG-2026-116)", "No effect"),
        ("Platform invoice vs allocation", "Both accepted by START_HERE", "Revenue recognized by service days; billing allocation shown beside it"),
        ("Meridian catch-up invoice", "Amendment says it may be invoiced separately", "Proposed as supplemental invoice for Controller approval"),
    ], columns=["Item", "Authority", "Treatment"])
    sheet(wb, "Judgment calls", JC, widths={"Item": 34, "Authority": 36, "Treatment": 70})
    G = pd.DataFrame(R["gates"], columns=["Gate", "Expected", "Actual", "Passed", "Note"]); G["Passed"] = G.Passed.map({True: "PASS", False: "FAIL"})
    sheet(wb, "Gates", G)
    D_ = diff if len(diff) else pd.DataFrame([("-", "First run: baseline saved" if first else "No changes since the previous run", "", "", "")], columns=diff.columns)
    sheet(wb, "Rerun diff", D_, widths={"Item": 60, "Previous": 22, "Current": 22})
    path = out / "RelayCloud_Oct2026_Review.xlsx"; wb.save(path)
    F.to_csv(out / "findings.csv", index=False); J.to_csv(out / "journals.csv", index=False)
    B.to_csv(out / "billing_proposals.csv", index=False); R["terms"].drop(columns=["allowance_changes"], errors="ignore").to_csv(out / "terms.csv", index=False)
    return path, diff, first
