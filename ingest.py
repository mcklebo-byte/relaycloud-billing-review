"""Stage 1: load every source file and run the data gates."""
import pandas as pd, yaml
from pathlib import Path

FILES = ["contract_register","netsuite_gl_detail","netsuite_opening_balances","netsuite_revenue_plan_detail",
         "product_account_mapping","salesforce_accounts","stripe_credit_note_lines","stripe_credit_notes",
         "stripe_invoice_lines","stripe_invoices","usage_batch_controls","product_usage"]

def load_policy(path):
    return yaml.safe_load(open(path))

def load_all(csv_dir):
    return {n: pd.read_csv(Path(csv_dir) / f"{n}.csv", dtype=str, keep_default_na=False) for n in FILES}

def dedupe_usage(u):
    """record_id is the dedupe key; exact repeats are not new activity. Keeps active records only."""
    u = u.copy()
    u["units"] = u["units"].astype(int)
    raw = len(u)
    u = u.drop_duplicates(subset=["record_id"], keep="first")
    dropped = raw - len(u)
    active = u[u["record_status"] == "active"]
    return active, raw, dropped

def run_gates(t, pol):
    """Returns a list of gate results: (name, expected, actual, passed, note)."""
    g = []
    for f, n in pol["expected_row_counts"].items():
        a = len(t[f[:-4]])
        g.append((f"Row count {f}", n, a, a == n, ""))
    u, raw, dropped = dedupe_usage(t["product_usage"])
    g.append(("Usage rows exported", 1925, raw, raw == 1925, "physical rows"))
    g.append(("Unique usage records", pol["expected_unique_usage_records"], len(u),
              len(u) == pol["expected_unique_usage_records"], f"{dropped} exact repeat(s) removed"))
    ctl = t["usage_batch_controls"].copy()
    ctl["n"] = ctl["distinct_active_record_count"].astype(int); ctl["s"] = ctl["active_units_total"].astype(int)
    act = u.groupby("service_date").agg(n=("record_id", "nunique"), s=("units", "sum")).reset_index()
    j = ctl.merge(act, on="service_date", how="outer", suffixes=("_ctl", "_src")).fillna(0)
    bad = j[(j.n_ctl != j.n_src) | (j.s_ctl != j.s_src)]
    g.append(("Daily batch controls tie after dedupe", 61, len(j) - len(bad), len(bad) == 0,
              "all 61 dates tie" if len(bad) == 0 else "mismatch dates: " + ", ".join(bad.service_date)))
    return g, u, bad
