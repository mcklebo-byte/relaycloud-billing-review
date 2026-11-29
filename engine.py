"""Stage 3: calculation engines. Pure functions, exact Decimal math, half-up rounding."""
import calendar
import pandas as pd
from datetime import date, timedelta
from decimal import Decimal
from money import D, cents, whole, day_share

def month_bounds(y, m):
    return date(y, m, 1), (date(y + (m == 12), m % 12 + 1, 1))

def days_between(a, b):
    return (b - a).days

# ---------- allowance ----------
def allowance_for_month(c, ms, me):
    """Allowance for calendar month [ms, me). Weights each applicable allowance by calendar days, rounds once.
    First partial month: allowance x active days / days in month (the same weighting with zero allowance before start)."""
    start = c["service_start"]
    base = int(c["monthly_allowance"])
    segs = []  # (from, allowance)
    prior = base
    for eff, old, new in sorted(c["allowance_changes"]):
        prior = old
    # base allowance before first change = prior value of first change, else base
    first_old = sorted(c["allowance_changes"])[0][1] if c["allowance_changes"] else base
    segs.append((start, first_old))
    for eff, old, new in sorted(c["allowance_changes"]):
        segs.append((eff, new))
    n = days_between(ms, me)
    total = Decimal(0); active = 0
    for d in range(n):
        day = ms + timedelta(days=d)
        if day < start:
            continue
        a = [al for f, al in segs if f <= day][-1]
        total += D(a); active += 1
    return whole(total / D(n)), active, n

def usage_by_customer(u, mapping, eff, month_start, month_end, owners=None):
    owners = owners or {}
    m = mapping.copy()
    m["sf"] = m.apply(lambda r: owners.get(r.product_account_id) or r.salesforce_account_id, axis=1)
    x = u[(u.service_date >= str(month_start)) & (u.service_date < str(month_end))].merge(
        m[["product_account_id", "sf", "account_label"]], on="product_account_id", how="left")
    mapped = x[x.sf != ""]; unm = x[x.sf == ""]
    per = mapped.groupby("sf").agg(units=("units", "sum"), records=("record_id", "nunique"),
                                    accounts=("product_account_id", "nunique")).reset_index()
    return per, unm

def usage_charge(units, allowance, rate):
    return cents(max(0, units - allowance) * D(rate))

def expected_usage(eff, per, month_start, month_end, concessions=None):
    concessions = concessions or {}
    rows = []
    for _, c in eff.iterrows():
        r = per[per.sf == c.salesforce_account_id]
        units = int(r.units.iloc[0]) if len(r) else 0
        al, active, n = allowance_for_month(c, month_start, month_end)
        over = max(0, units - al)
        gross = usage_charge(units, al, c.overage_rate)
        conc = D(concessions.get(c.account_name, 0))
        rows.append(dict(customer=c.account_name, ns_id=c.ns_id, sf=c.salesforce_account_id, stripe_id=c.stripe_id,
                         units=units, allowance=al, overage_units=over, rate=c.overage_rate,
                         gross_charge=gross, approved_concession=conc, net_consideration=gross - conc))
    return pd.DataFrame(rows)

# ---------- platform revenue ----------
def term_days(start, end_incl):
    return days_between(start, end_incl + timedelta(days=1))

def monthly_components(annual, start, end_incl, year_days=365):
    """Service-day / 365 per calendar month, each rounded once; final-period rounding goes to the last month."""
    out = []; d = start; end_excl = end_incl + timedelta(days=1)
    while d < end_excl:
        ms, me = month_bounds(d.year, d.month)
        seg_end = min(me, end_excl)
        out.append((ms, day_share(annual, days_between(d, seg_end), year_days), days_between(d, seg_end)))
        d = seg_end
    total = cents(D(annual) * D(term_days(start, end_incl)) / D(year_days))
    diff = total - sum(a for _, a, _ in out)
    out[-1] = (out[-1][0], out[-1][1] + diff, out[-1][2])
    return out

def expected_revenue(eff, month_start, month_end):
    rows = []
    for _, c in eff.iterrows():
        comps = {m: (a, d) for m, a, d in monthly_components(c.platform_annual_fee, c.service_start, c.service_end_inclusive)}
        base_amt, base_days = comps[month_start]
        inc_amt, inc_days = Decimal(0), 0
        for eff_d, old, new, catch in c["fee_changes"]:
            incr = new - old
            ic = monthly_components(incr, eff_d, c.service_end_inclusive)
            for m, a, d in ic:
                if m == month_start:
                    inc_amt, inc_days = a, d
        rows.append(dict(customer=c.account_name, ns_id=c.ns_id, base_days=base_days, base_revenue=base_amt,
                         increment_days=inc_days, increment_revenue=inc_amt, expected_revenue=base_amt + inc_amt))
    return pd.DataFrame(rows)
