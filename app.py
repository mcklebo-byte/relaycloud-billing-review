"""Streamlit front end:  streamlit run app.py"""
import sys, copy, tempfile, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import pandas as pd, streamlit as st
import ingest, review, report

st.set_page_config(page_title="Billing Review Workbench", layout="wide")
ROOT = Path(__file__).parent
base_pol = ingest.load_policy(ROOT / "policy.yaml")

st.title("RelayCloud October 2026 Billing Review")
st.caption("Proposals only. Nothing is posted or issued.")

with st.sidebar:
    st.header("Inputs")
    up = st.file_uploader("Replace source CSVs (optional)", type="csv", accept_multiple_files=True)
    st.caption("Leave empty to use the supplied files in data/csv.")
    st.header("Controller decisions")
    zeph = st.number_input("Zephyr Grove approved concession (USD)", value=100.0, step=10.0, min_value=0.0)
    owner = st.text_input("Verified owner of pa_676b6b455e0887 (Salesforce AccountId)", value="",
                          help="Leave blank until Product Operations verifies ownership. Account names are not evidence.")
    run = st.button("Run / rerun review", type="primary")

if run or "R" not in st.session_state:
    pol = copy.deepcopy(base_pol)
    pol["approved_concessions"] = {"Zephyr Grove, Inc.": zeph} if zeph else {}
    pol["verified_workspace_owners"] = {"pa_676b6b455e0887": owner.strip()} if owner.strip() else {}
    data_dir = ROOT
    if up:
        tmp = Path(tempfile.mkdtemp()); [shutil.copy(f, tmp) for f in ROOT.glob("*.csv")]; data_dir = tmp
        for f in up: (tmp / f.name).write_bytes(f.getvalue())
    with st.spinner("Running pipeline..."):
        R = review.build(data_dir, ROOT, pol)
        path, diff, first = report.write_all(R, pol, ROOT / "output")
    st.session_state.update(R=R, diff=diff, first=first, path=path)

R, diff, first, path = (st.session_state[k] for k in ("R", "diff", "first", "path"))
F = R["findings"]; gates_ok = all(g[3] for g in R["gates"])
c = st.columns(5)
c[0].metric("Data gates", "Passed" if gates_ok else "FAILED")
c[1].metric("Errors", int((F.type == "Error").sum())); c[2].metric("Uncertain", int((F.type == "Uncertain").sum()))
c[3].metric("Valid", int((F.type == "Valid").sum())); c[4].metric("Follow-ups", int((F.type == "Follow-up").sum()))

COL = {"Error": "background-color:#FBE9E9;color:#9B1C1C", "Valid": "background-color:#E6F2EA;color:#14532D",
       "Uncertain": "background-color:#FFF1DC;color:#8A4B00", "Follow-up": "background-color:#E8EEF9;color:#1D3A6B"}
tabs = st.tabs(["Findings", "Journals", "Billing proposals", "Usage", "Platform & revenue", "Exposure", "Terms", "Gates", "Rerun diff"])
with tabs[0]:
    kind = st.multiselect("Type", list(COL), default=list(COL))
    show = F[F.type.isin(kind)].drop(columns=["period"]).astype({"amount": object})
    st.dataframe(show.style.map(lambda v: COL.get(v, ""), subset=["type"]), width="stretch", hide_index=True)
with tabs[1]:
    J = report.journal_rows(R); st.dataframe(J, width="stretch", hide_index=True)
    st.write(f"Debits {J.Debit.sum():,.2f} / Credits {J.Credit.sum():,.2f}")
with tabs[2]: st.dataframe(R["billing_docs"], width="stretch", hide_index=True)
with tabs[3]:
    U = R["usage"][["customer", "units", "allowance", "gross_charge", "approved_concession", "net_consideration", "billed_amount", "billing_var", "posted_accrual", "accrual_var"]]
    st.dataframe(U, width="stretch", hide_index=True)
with tabs[4]:
    st.subheader("Platform invoices vs contract"); st.dataframe(R["platform_billing"], width="stretch", hide_index=True)
    st.subheader("October recognized revenue"); st.dataframe(R["revenue"], width="stretch", hide_index=True)
with tabs[5]: st.dataframe(R["exposure"], width="stretch", hide_index=True)
with tabs[6]: st.dataframe(R["terms"].drop(columns=["allowance_changes"], errors="ignore"), width="stretch", hide_index=True)
with tabs[7]: st.dataframe(pd.DataFrame(R["gates"], columns=["Gate", "Expected", "Actual", "Passed", "Note"]), width="stretch", hide_index=True)
with tabs[8]:
    st.write("First run: baseline saved." if first else f"{len(diff)} change(s) since the previous run.")
    if len(diff): st.dataframe(diff, width="stretch", hide_index=True)
st.download_button("Download workbook", open(path, "rb").read(), file_name=Path(path).name)
