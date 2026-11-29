import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from datetime import date
from decimal import Decimal
import pandas as pd
from money import cents, whole, day_share
import engine, ingest, review

ROOT = Path(__file__).parent
POL = ingest.load_policy(ROOT / "policy.yaml")

def test_half_up_rounding():
    assert cents("0.005") == Decimal("0.01") and cents("2.675") == Decimal("2.68") and whole("2.5") == 3

def test_meridian_catchup_and_remaining():
    assert day_share(12000, 16) == Decimal("526.03")
    comps = engine.monthly_components(12000, date(2026, 10, 16), date(2027, 8, 31))
    assert sum(a for _, a, _ in comps) == Decimal("10520.55")

def test_cedar_weighted_allowance():
    c = dict(service_start=date(2026, 9, 1), monthly_allowance=45000, allowance_changes=[(date(2026, 10, 16), 30000, 45000)])
    assert engine.allowance_for_month(c, date(2026, 10, 1), date(2026, 11, 1))[0] == 37742
    assert engine.allowance_for_month(c, date(2026, 11, 1), date(2026, 12, 1))[0] == 45000

def test_partial_first_month_allowance():
    c = dict(service_start=date(2026, 9, 15), monthly_allowance=40000, allowance_changes=[])
    assert engine.allowance_for_month(c, date(2026, 9, 1), date(2026, 10, 1))[0] == 21333

def test_usage_charge_never_negative():
    assert engine.usage_charge(25000, 30000, "0.05") == Decimal("0.00")
    assert engine.usage_charge(30001, 30000, "0.05") == Decimal("0.05")

def test_gates_and_dedupe():
    t = ingest.load_all(ROOT); gates, u, bad = ingest.run_gates(t, POL)
    assert all(g[3] for g in gates) and len(u) == 1924 and len(bad) == 0

def test_findings_and_journals():
    R = review.build(ROOT, ROOT, POL)
    amt = {(r.customer, r.category): r.amount for r in R["findings"].itertuples()}
    assert amt[("Cedar Harbor Labs, Inc.", "Usage billing and accrual")] == Decimal("-3096.80")
    assert amt[("Yarrow Ridge, Inc.", "Missing usage invoice and accrual")] == Decimal("3074.28")
    assert not any("Alder" in c and t == "Error" for (c, _), t in zip(amt, R["findings"].type))   # void note has no effect
    for j in R["journals"]:
        assert sum(d for _, d, _ in j["legs"]) == sum(c for _, _, c in j["legs"])

def test_verified_owner_changes_result():
    import copy
    pol = copy.deepcopy(POL); t = ingest.load_all(ROOT)
    sf = t["salesforce_accounts"].set_index("AccountName").AccountId["Willow Passage, Inc."]
    pol["verified_workspace_owners"] = {"pa_676b6b455e0887": sf}
    R = review.build(ROOT, ROOT, pol)
    w = R["usage"].set_index("customer").loc["Willow Passage, Inc."]
    assert w.units == 49762 and w.gross_charge == Decimal("390.48")
