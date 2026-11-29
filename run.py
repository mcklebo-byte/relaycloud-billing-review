"""One-command run:  python run.py  [--data data/csv] [--contracts data/contracts] [--policy config/policy.yaml] [--out output]"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import ingest, review, report

def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--data", default="."); a.add_argument("--contracts", default=".")
    a.add_argument("--policy", default="policy.yaml"); a.add_argument("--out", default="output")
    a = a.parse_args(argv)
    pol = ingest.load_policy(a.policy)
    R = review.build(a.data, a.contracts, pol)
    failed = [g for g in R["gates"] if not g[3]]
    path, diff, first = report.write_all(R, pol, a.out)
    F = R["findings"]
    print(f"Data gates: {'PASSED' if not failed else 'FAILED'} ({len(R['gates']) - len(failed)}/{len(R['gates'])})")
    for g in failed: print("  FAIL", g)
    print("Findings:", F.type.value_counts().to_dict())
    print(f"Proposed journals: {len(R['journals'])} | billing documents: {len(R['billing_docs'])}")
    print("Rerun diff:", "baseline saved" if first else f"{len(diff)} change(s)")
    print("Workbook:", path)
    return R

if __name__ == "__main__":
    main()
