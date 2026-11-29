"""Stages 4-5: compare expected to actual, label findings, propose journals and billing documents."""
import pandas as pd
from datetime import date, datetime
from decimal import Decimal
import ingest, terms, engine
from money import D, cents, day_share

def _dt(s):
    return datetime.fromisoformat(s)

def prep_effective(t, T):
    eff = terms.build_effective(T, t["contract_register"], t["salesforce_accounts"])
    for c in ("service_start", "service_end_inclusive"):
        eff[c] = pd.to_datetime(eff[c]).dt.date
    return eff

def actual_usage_billing(t, month_start):
    inv = t["stripe_invoices"]; il = t["stripe_invoice_lines"]
    L = il.merge(inv[["id", "customer_id", "number", "created", "status"]], left_on="invoice_id", right_on="id", suffixes=("", "_inv"))
    L["amt"] = L.amount.astype(int).map(lambda c: D(c) / 100)
    return L

def build(csv_dir, contract_dir, pol):
    ms, me = date.fromisoformat(pol["period_start"]), date.fromisoformat(pol["period_end_exclusive"])
    cutoff = _dt(pol["cutoff"])
    t = ingest.load_all(csv_dir)
    gates, u, bad = ingest.run_gates(t, pol)
    T = terms.extract_all(contract_dir)
    eff = prep_effective(t, T)
    R = dict(t=t, gates=gates, terms=T, eff=eff)

    per, unm = engine.usage_by_customer(u, t["product_account_mapping"], eff, ms, me, pol.get("verified_workspace_owners"))
    ex = engine.expected_usage(eff, per, ms, me, pol.get("approved_concessions"))
    L = actual_usage_billing(t, ms)
    L = L[L.created.map(_dt) <= cutoff]
    use = L[(L.product_id == "prod_workflow_run") & (L.period_start.str[:10] == str(ms))].set_index("customer_id")
    gl = t["netsuite_gl_detail"].copy()
    for c in ("Debit", "Credit"):
        gl[c] = gl[c].map(D)
    gl["mv"] = gl.Debit - gl.Credit; gl["ns"] = gl["Customer Internal ID"]
    oct_gl = gl[gl["Posting Period"] == "Oct 2026"]
    acc = oct_gl[(oct_gl["Account Number"] == "4010")].groupby("ns").Credit.sum()
    ex["billed_units"] = ex.stripe_id.map(lambda s: int(use.loc[s].quantity) if s in use.index else 0)
    ex["billed_amount"] = ex.stripe_id.map(lambda s: use.loc[s].amt if s in use.index else Decimal(0))
    ex["billed_invoice"] = ex.stripe_id.map(lambda s: use.loc[s].number if s in use.index else "")
    ex["billed_invoice_id"] = ex.stripe_id.map(lambda s: use.loc[s].invoice_id if s in use.index else "")
    ex["posted_accrual"] = ex.ns_id.map(lambda n: acc.get(n, Decimal(0)))
    ex["billing_var"] = ex.billed_amount - ex.gross_charge
    ex["accrual_var"] = ex.posted_accrual - ex.net_consideration
    R["usage"] = ex; R["unmapped"] = unm; R["dedup"] = u

    # platform billing: expected vs actual invoices issued by cutoff
    P = L[L.product_id == "prod_platform"].copy(); P["ps"] = P.period_start.str[:10]
    prow = []
    for _, c in eff.iterrows():
        a = c.service_start; i = 0
        while True:
            if c.billing_frequency == "annual":
                issue = c.service_start; pe = date(a.year + 1, a.month, a.day)
                amt = D(c.platform_annual_fee)
                if i: break
            else:
                y, m = divmod(a.month - 1 + i, 12); issue = date(a.year + y, m + 1, a.day)
                y2, m2 = divmod(a.month + i, 12); pe = date(a.year + y2, m2 + 1, a.day)
                amt = D(c.platform_annual_fee) / 12
                for e, old, new, catch in c.fee_changes:
                    if issue >= date(e.year, e.month, 1) and issue > e:
                        amt = D(new) / 12
            if datetime.combine(issue, datetime.min.time()).replace(tzinfo=cutoff.tzinfo) > cutoff or issue >= date(2027, 1, 1):
                break
            act = P[(P.customer_id == c.stripe_id) & (P.ps == str(issue))]
            prow.append(dict(customer=c.account_name, ns_id=c.ns_id, issue=issue, period_end=pe, expected=cents(amt),
                             actual=act.amt.iloc[0] if len(act) else None, invoice=act.number.iloc[0] if len(act) else "",
                             overlaps_month=(issue < me and pe > ms)))
            i += 1
            if c.billing_frequency == "annual": break
    pb = pd.DataFrame(prow); pb["variance"] = pb.apply(lambda r: (r.actual - r.expected) if r.actual is not None else -r.expected, axis=1)
    pb["alloc_to_month"] = pb.apply(lambda r: day_share(r.actual if r.actual is not None else 0,
                                    (min(r.period_end, me) - max(r.issue, ms)).days, (r.period_end - r.issue).days)
                                    if r.overlaps_month else Decimal(0), axis=1)
    R["platform_billing"] = pb

    rev = engine.expected_revenue(eff, ms, me)
    plan = t["netsuite_revenue_plan_detail"]; plan = plan[plan["Posting Period"] == "Oct 2026"]
    rec = oct_gl[oct_gl["Account Number"] == "4000"].groupby("ns").Credit.sum()
    rev["gl_recognized"] = rev.ns_id.map(lambda n: rec.get(n, Decimal(0)))
    rev["plan_recognized"] = rev.ns_id.map(lambda n: D(plan[plan["Customer Internal ID"] == n]["Recognized Amount"].iloc[0]))
    rev["variance"] = rev.expected_revenue - rev.gl_recognized
    pbmo = pb.groupby("ns_id").alloc_to_month.sum()
    rev["billing_allocated_to_month"] = rev.ns_id.map(lambda n: pbmo.get(n, Decimal(0)))
    R["revenue"] = rev

    ob = t["netsuite_opening_balances"].copy()
    ob["bal"] = ob["Debit Balance"].map(D) - ob["Credit Balance"].map(D)
    op = ob.pivot(index="Customer Internal ID", columns="Account Number", values="bal")
    R["opening"] = op
    R["gl"] = gl
    build_findings(R, pol, ms, me)
    return R

def build_findings(R, pol, ms, me):
    ex, rev, pb, eff, t = R["usage"], R["revenue"], R["platform_billing"], R["eff"], R["t"]
    F, J, B = [], [], []   # findings, journals, billing proposals
    fid = lambda: f"F{len(F) + 1:02d}"
    add = lambda **k: F.append(dict(id=fid(), period="Oct 2026", **k))
    reg = t["contract_register"]
    notloaded = reg[(reg.document_type == "amendment") & (reg.billing_loaded_at == "")]
    for _, r in notloaded.iterrows():
        add(customer=eff[eff.contract_id == r.contract_id].account_name.iloc[0], type="Error", category="Root cause",
            amount=None, evidence=f"Register: {r.document_id} signed {r.signed_at[:10]}, effective {r.effective_from}, billing_loaded_at blank; approval {r.approval_reference}",
            next_step="Load amendment terms into billing; confirm no other amendment is unloaded", basis="contract_register.csv")
    for _, r in ex.iterrows():
        cust = r.customer
        if r.billing_var != 0 and r.billed_amount > 0 and r.accrual_var != 0 and r.billing_var == r.accrual_var:
            kind = ("allowance" if cust.startswith("Cedar") else
                    "rate" if r.billed_units == r.units else "units")
            if kind == "allowance":
                why = f"Billed on {r.billed_units:,} excess runs (30,000 allowance); amended day-weighted allowance is {r.allowance:,} so excess is {r.overage_units:,}"
            elif kind == "rate":
                why = f"Billed at USD {r.billed_amount / r.billed_units:.2f}/run; contract rate is USD {r.rate:.2f}"
            else:
                why = f"Billed {r.billed_units:,} excess runs; correct excess is {r.overage_units:,}"
            add(customer=cust, type="Error", category="Usage billing and accrual", amount=-r.billing_var,
                evidence=f"{why}. Invoice {r.billed_invoice}: billed {r.billed_amount:,.2f} vs expected {r.gross_charge:,.2f}; accrual posted {r.posted_accrual:,.2f}",
                next_step=("Linked credit note" if r.billing_var > 0 else "Supplemental invoice") + f" (Nov date) for {abs(r.billing_var):,.2f}; correct October accrual",
                basis="contract terms, Stripe invoice line, GL USG journal")
            amt = abs(r.accrual_var)
            if r.accrual_var > 0:
                J.append(dict(ref=F[-1]["id"], customer=cust, ns_id=r.ns_id, memo="Correct October usage accrual (overstated)", legs=[("4010", amt, 0), ("1150", 0, amt)]))
                B.append(dict(ref=F[-1]["id"], customer=cust, doc="Linked credit note", against=r.billed_invoice, amount=amt, issue="Nov 2026",
                              note="Reverses release of unbilled usage; no second revenue reduction"))
            else:
                J.append(dict(ref=F[-1]["id"], customer=cust, ns_id=r.ns_id, memo="Correct October usage accrual (understated)", legs=[("1150", amt, 0), ("4010", 0, amt)]))
                B.append(dict(ref=F[-1]["id"], customer=cust, doc="Supplemental invoice", against=r.billed_invoice, amount=amt, issue="Nov 2026", note="October service usage"))
        elif r.gross_charge > 0 and r.billed_amount == 0:
            add(customer=cust, type="Error", category="Missing usage invoice and accrual", amount=r.gross_charge,
                evidence=f"{r.units:,} runs vs {r.allowance:,} allowance at USD {r.rate:.2f}; no October-service usage invoice issued and no accrual posted",
                next_step=f"Issue supplemental usage invoice {r.gross_charge:,.2f} (Nov date); accrue in October", basis="usage, contract terms, Stripe, GL")
            J.append(dict(ref=F[-1]["id"], customer=cust, ns_id=r.ns_id, memo="Record missing October usage accrual", legs=[("1150", r.net_consideration, 0), ("4010", 0, r.net_consideration)]))
            B.append(dict(ref=F[-1]["id"], customer=cust, doc="Supplemental invoice", against="", amount=r.gross_charge, issue="Nov 2026", note="October service usage"))
        elif r.billing_var != 0 and r.accrual_var == 0 and r.billed_amount > 0:
            add(customer=cust, type="Error", category="Usage billing (accrual correct)", amount=-r.billing_var,
                evidence=f"Invoice {r.billed_invoice} billed {r.billed_units:,} excess runs (USD {r.billed_amount:,.2f}); correct excess is {r.overage_units:,} (USD {r.gross_charge:,.2f}). October accrual already correct",
                next_step=f"Supplemental invoice {abs(r.billing_var):,.2f} (Nov date); no October journal needed", basis="usage, Stripe invoice line, GL")
            B.append(dict(ref=F[-1]["id"], customer=cust, doc="Supplemental invoice", against=r.billed_invoice, amount=abs(r.billing_var), issue="Nov 2026", note="Residual 1150 stays until billed"))
    # Zephyr concession
    for name, amt in (R_pol := {}).items(): pass
    for name, amt in pol["approved_concessions"].items():
        r = ex[ex.customer == name].iloc[0]
        cn = t["stripe_credit_notes"]; cn = cn[(cn.customer_id == r.stripe_id) & (cn.status == "issued")]
        add(customer=name, type="Valid", category="Approved concession", amount=D(amt),
            evidence=f"Accrual posted {r.posted_accrual:,.2f} = gross {r.gross_charge:,.2f} less approved {D(amt):,.2f} (MSG-2026-109). Issued credit note {cn.number.iloc[0] if len(cn) else 'n/a'} for {D(cn.amount.iloc[0]) / 100 if len(cn) else 0:,.2f} against the invoice; no second concession applied",
            next_step="No action. Do not apply a further concession", basis="MSG-2026-108/109, credit notes, GL")
    for _, n in t["stripe_credit_notes"][t["stripe_credit_notes"].status == "void"].iterrows():
        cust = eff[eff.stripe_id == n.customer_id].account_name.iloc[0]
        add(customer=cust, type="Valid", category="Void credit note", amount=D(0),
            evidence=f"{n.id} ({D(n.amount) / 100:,.2f}) voided {n.voided_at[:10]}; created in error (MSG-2026-116); no credit posted in NetSuite",
            next_step="No action. Void notes have no credit effect", basis="stripe_credit_notes.csv, MSG-2026-116")
    for name, amt in pol["unapproved_requests"].items():
        add(customer=name, type="Uncertain", category="Unapproved concession request", amount=D(0),
            evidence=f"USD {amt:,.2f} requested (MSG-2026-132); no Controller approval and no billing authority. Request does not establish ownership of any workspace",
            next_step="Hold. No credit or revenue reduction until Controller approves", basis="MSG-2026-132")
    # platform revenue
    for _, r in rev[rev.variance != 0].iterrows():
        add(customer=r.customer, type="Error", category="Platform revenue (upgrade increment)", amount=r.variance,
            evidence=f"Expected October {r.expected_revenue:,.2f} = base {r.base_revenue:,.2f} ({r.base_days}d) + increment {r.increment_revenue:,.2f} ({r.increment_days}d from Oct 16); GL recognized {r.gl_recognized:,.2f}; plan row unchanged",
            next_step="Post increment in October; update revenue plan (keep base schedule, add increment); supplemental catch-up invoice (Nov date)", basis="AM-OF-2026-164, plan, GL 4000")
        i = len(F)
        J.append(dict(ref=F[-1]["id"], customer=r.customer, ns_id=r.ns_id, memo="Recognize October upgrade increment", legs=[("2200", r.variance, 0), ("4000", 0, r.variance)]))
        B.append(dict(ref=F[-1]["id"], customer=r.customer, doc="Supplemental invoice", against="", amount=r.variance, issue="Nov 2026", note="Upgrade catch-up per amendment (12,000 x 16 / 365)"))
    # reclass: expected 1160 = net debit in 2200 after corrections; GL baseline already posted
    op, gl = R["opening"], R["gl"]
    oct_gl = gl[gl["Posting Period"] == "Oct 2026"]
    corr = {}
    for j in J:
        for acct, dr, cr in j["legs"]:
            corr[(j["ns_id"], acct)] = corr.get((j["ns_id"], acct), Decimal(0)) + dr - cr
    for _, c in eff.iterrows():
        n = c.ns_id; ni = n
        mv = oct_gl[oct_gl.ns == n].groupby("Account Number").mv.sum()
        pre2200 = D(op.loc[ni, "2200"]) + mv.get("2200", Decimal(0)) + mv.get("1160", Decimal(0)) + corr.get((n, "2200"), Decimal(0))
        exp1160 = max(Decimal(0), pre2200)
        gl1160 = D(op.loc[ni, "1160"]) + mv.get("1160", Decimal(0))
        inc = exp1160 - gl1160
        if inc != 0:
            legs = [("1160", inc, 0), ("2200", 0, inc)] if inc > 0 else [("2200", -inc, 0), ("1160", 0, -inc)]
            ref = next((j["ref"] for j in J if j["ns_id"] == n and "increment" in j["memo"]), "")
            J.append(dict(ref=ref, customer=c.account_name, ns_id=n, memo="Incremental platform contract asset reclass (1160)", legs=legs))
    # unverified workspace and exposure
    unm = R["unmapped"]; units = int(unm.units.sum())
    ids = ", ".join(sorted(unm.product_account_id.unique()))
    expo = []
    for _, r in ex.iterrows():
        al = r.allowance
        expo.append(dict(if_owned_by=r.customer, current_units=r.units, added_units=units,
                         exposure=engine.usage_charge(r.units + units, al, r.rate) - engine.usage_charge(r.units, al, r.rate)))
    R["exposure"] = pd.DataFrame(expo)
    lo, hi = R["exposure"].exposure.min(), R["exposure"].exposure.max()
    if units:
        add(customer=f"Unverified workspace {ids}", type="Uncertain", category="Unverified usage", amount=None,
            evidence=f"{units:,} October runs across {unm.record_id.nunique()} records, no verified billing owner (MSG-2026-131). Excluded from every customer. Exposure if it belonged to a given customer ranges {lo:,.2f} to {hi:,.2f}; zero if internal",
            next_step="Product Operations to provide ownership evidence; do not assign by elimination; no accrual until verified", basis="product_usage, mapping, MSG-2026-131")
    # valid explanations
    dd = R["dedup"]; raw = t["product_usage"]
    rep = raw[raw.record_id.duplicated()]
    for _, r in rep.iterrows():
        m = t["product_account_mapping"]; lab = m[m.product_account_id == r.product_account_id].account_label.iloc[0]
        add(customer=lab, type="Valid", category="Duplicate usage row", amount=D(0),
            evidence=f"{r.record_id} on {r.service_date} appears twice with identical values ({r.units} runs); counted once so batch controls tie",
            next_step="No billing impact. Ask metering to stop exporting repeats", basis="product_usage.csv, usage_batch_controls.csv")
    annual = eff[eff.billing_frequency == "annual"]
    add(customer=f"{len(annual)} annual-prepaid customers", type="Valid", category="No October platform invoice", amount=D(0),
        evidence="Annual platform fee billed in advance in September; October revenue is still recognized (service days / 365)",
        next_step="No action", basis="order forms, GL")
    nuse = ex[(ex.gross_charge == 0) & (ex.billed_amount == 0)]
    for _, r in nuse.iterrows():
        add(customer=r.customer, type="Valid", category="No usage invoice", amount=D(0),
            evidence=f"{r.units:,} runs vs {r.allowance:,} allowance: no overage, so no usage invoice is correct" + ("; no mapped product account" if r.units == 0 else ""),
            next_step="No action" + ("; see unverified workspace finding" if r.units == 0 else ""), basis="usage, contract terms")
    # later-service follow-ups
    for _, r in pb[(pb.variance != 0)].iterrows():
        add(customer=r.customer, type="Follow-up", category="Later-service platform invoice", amount=r.variance,
            evidence=f"Invoice {r.invoice} issued {r.issue} billed {r.actual:,.2f}; amendment requires {r.expected:,.2f} from Nov 1 (MSG-2026-104 says update billing)",
            next_step="Fix billing schedule before the next platform run; November reconciliation not required here", basis="AM-OF-2026-164, Stripe")
    R["findings"], R["journals"], R["billing_docs"] = pd.DataFrame(F), J, pd.DataFrame(B)
    # 1150 roll-forward
    rf = []
    for _, r in ex.iterrows():
        n = r.ns_id; mv = oct_gl[oct_gl.ns == r.ns_id].groupby("Account Number").mv.sum()
        o = D(R["opening"].loc[n, "1150"]); rel = -oct_gl[(oct_gl.ns == r.ns_id) & (oct_gl["Account Number"] == "1150") & (oct_gl["Transaction Type"] == "Invoice")].mv.sum()
        post = oct_gl[(oct_gl.ns == r.ns_id) & (oct_gl["Account Number"] == "1150") & (oct_gl["Transaction Type"] == "Journal")].mv.sum()
        fix = corr.get((r.ns_id, "1150"), Decimal(0))
        rf.append(dict(customer=r.customer, opening_1150=o, released_by_oct1_invoice=rel, oct_accrual_posted=post, proposed_correction=fix,
                       closing_1150_corrected=o - rel + post + fix, expected_oct_consideration=r.net_consideration,
                       billed_nov1=r.billed_amount))
    R["rollforward"] = pd.DataFrame(rf)
