"""Offline paired retrieval regression and historical repair acceptance audit."""
import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "results"


def read_cases(folder):
    summary = json.loads((folder/"summary.json").read_text())
    cases = {}
    with (folder/"ranks.csv").open(encoding="utf8",newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["package"], row["query"], row["target"]
            if key in cases:
                raise ValueError("重复题目")
            cases[key] = {m:int(row[m]) for m in summary["metrics"]}
            if not all(0 <= n <= 4 for n in cases[key].values()):
                raise ValueError("排名超出范围")
    if not cases or len(cases) != summary["total"]:
        raise ValueError("题量与摘要不一致")
    return summary["packages"], cases


def compare(before, after):
    sources, old = read_cases(before)
    current, new = read_cases(after)
    if sources != current or old.keys() != new.keys():
        raise ValueError("语料或题集不一致，无法逐题比较")
    metrics, cases = {}, []
    for method in next(iter(old.values())):
        ranks = [row[method] for row in new.values()]
        metrics[method] = dict(hit4=sum(bool(r) for r in ranks),
                               mrr4=round(sum(1/r for r in ranks if r)/len(ranks),4))
        for key, row in old.items():
            a, b = row[method], new[key][method]
            if a != b:
                cases.append(dict(method=method, target=key[2],query=key[1],before=a,after=b,
                                  regression=(b or 5) > (a or 5)))
    return dict(total=len(new), metrics=metrics, changes=cases,
                regressions=sum(c["regression"] for c in cases),
                unresolved=[k[2] for k,r in new.items() if not r["symbols"]])


def audit(path):
    rows = json.loads(path.read_text())
    bad = [r["task"] for r in rows if not (r["success"] and r["validation"]=="pass"
           and r["additional"]>0 and not r["errors"] and r["tests"][:1]==["fail"]
           and r["tests"][-1:]==["pass"] and "edit" in r["tools"])]
    return dict(total=len(rows), failed=bad, calls=sum(r["calls"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("current",type=Path)
    parser.add_argument("--base",type=Path,required=True)
    parser.add_argument("--repairs",type=Path,default=ROOT.parent/"docs/results/p0-live12.json")
    args = parser.parse_args()
    retrieval = compare(args.base, args.current)
    repairs = audit(args.repairs)
    print(json.dumps(dict(retrieval=retrieval, archived_repairs=repairs),ensure_ascii=False,indent=2))
    if retrieval["regressions"] or repairs["failed"] or not repairs["total"]:
        raise SystemExit(1)
