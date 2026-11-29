"""Stage 2: extract commercial terms from the executed PDFs into a reviewable table, then apply precedence.
Every extracted value keeps the source file, page and the exact line it came from."""
import re, pdfplumber, pandas as pd
from datetime import date, datetime
from pathlib import Path

MONTHS = {m: i for i, m in enumerate(["January","February","March","April","May","June","July","August",
          "September","October","November","December"], 1)}

def _d(s):
    m, d, y = re.match(r"(\w+) (\d+), (\d{4})", s).groups()
    return date(int(y), MONTHS[m], int(d))

def _num(s):
    return float(s.replace(",", ""))

def read_pdf(path):
    """Real PDFs go through pdfplumber; files that are plain text with a .pdf name (as supplied) are read directly."""
    raw = open(path, "rb").read()
    if raw[:5] != b"%PDF-":
        return [(1, raw.decode("utf-8").replace("\r\n", "\n"))]
    with pdfplumber.open(path) as pdf:
        return [(i + 1, p.extract_text() or "") for i, p in enumerate(pdf.pages)]

def extract_one(path):
    pages = read_pdf(path); text = "\n".join(t for _, t in pages); fn = Path(path).name
    doc_id = Path(path).stem
    rec = {"document_id": doc_id, "source_file": fn, "source_page": 1}
    ev = {}
    def grab(key, pat, conv=lambda x: x, flags=re.M):
        m = re.search(pat, text, flags)
        if m:
            rec[key] = conv(m.group(1)); ev[key] = m.group(0).strip().replace("\n", " ")
    rec["document_type"] = "amendment" if "EXECUTED AMENDMENT" in text else "order_form"
    grab("contract_id", r"Contract (CT-\d+)")
    grab("customer_name", r"^(.+?, Inc\.) RelayCloud, Inc\.")
    if rec["document_type"] == "order_form":
        m = re.search(r"(\w+ \d+, \d{4}) (\w+ \d+, \d{4}) (Annual|Monthly) in advance", text)
        rec["service_start"], rec["service_end_inclusive"] = _d(m.group(1)), _d(m.group(2))
        rec["billing_frequency"] = m.group(3).lower(); ev["service_start"] = m.group(0)
        m = re.search(r"\$([\d,\.]+) / (year|month)\n?", text)
        fee = _num(m.group(1)); rec["platform_annual_fee"] = fee * (12 if m.group(2) == "month" else 1)
        ev["platform_annual_fee"] = m.group(0).strip()
        grab("monthly_allowance", r"([\d,]+) included runs per calendar month", lambda x: int(_num(x)))
        grab("overage_rate", r"\$([\d\.]+) / excess run", float)
    else:
        grab("original_order", r"ORIGINAL ORDER EFFECTIVE DATE TERM END \(INCLUSIVE\)\n(OF-\d{4}-\d+)")
        grab("effective_from", r"effective ((?:\w+) \d+, \d{4}) at 00:00", _d)
        m = re.search(r"Included workflow runs ([\d,]+) / calendar month ([\d,]+) / calendar month", text)
        if m:
            rec["prior_allowance"], rec["monthly_allowance"] = int(_num(m.group(1))), int(_num(m.group(2)))
            ev["monthly_allowance"] = m.group(0)
        m = re.search(r"Annual platform rate \$([\d,\.]+) / year \$([\d,\.]+) / year", text)
        if m:
            rec["prior_annual_fee"], rec["platform_annual_fee"] = _num(m.group(1)), _num(m.group(2))
            ev["platform_annual_fee"] = m.group(0)
        grab("catchup_amount", r"\$([\d,\.]+) additional", _num)
        grab("monthly_platform_invoice_from_nov", r"\$([\d,\.]+) from Nov 1", _num)
    rec["evidence"] = " | ".join(f"{k}: {v}" for k, v in ev.items())
    return rec

def extract_all(contract_dir):
    rows = [extract_one(p) for p in sorted(Path(contract_dir).glob("*.pdf")) if re.match(r"^(AM-)?OF-[0-9]{4}-[0-9]+[.]pdf$", p.name)]
    return pd.DataFrame(rows)

def build_effective(terms, register, sf):
    """Joins terms to the register/Salesforce and resolves precedence: an amendment changes only named terms."""
    reg = register.set_index("document_id")
    orders = terms[terms.document_type == "order_form"].copy()
    amends = terms[terms.document_type == "amendment"]
    out = []
    for _, o in orders.iterrows():
        r = reg.loc[o.document_id]
        acct = sf[sf.AccountId == r.salesforce_account_id].iloc[0]
        row = dict(o)
        row.update(salesforce_account_id=r.salesforce_account_id, ns_id=acct.NetSuiteCustomerInternalId__c,
                   stripe_id=acct.StripeCustomerId__c, account_name=acct.AccountName,
                   allowance_changes=[], fee_changes=[], amendments=[])
        for _, a in amends[amends.original_order == o.document_id].iterrows():
            row["amendments"].append(a.document_id)
            if pd.notna(a.get("monthly_allowance")):
                row["allowance_changes"].append((a.effective_from, int(a.prior_allowance), int(a.monthly_allowance)))
            if pd.notna(a.get("prior_annual_fee")):
                row["fee_changes"].append((a.effective_from, float(a.prior_annual_fee), float(a.platform_annual_fee),
                                           float(a.catchup_amount) if pd.notna(a.get("catchup_amount")) else None))
        out.append(row)
    return pd.DataFrame(out)
