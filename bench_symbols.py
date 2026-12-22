"""Deterministic docstring-to-definition evaluation. No remote model calls."""
import ast
import csv
import hashlib
import json
import re
import statistics
import time
from collections import Counter
from importlib.metadata import distribution
from pathlib import Path

import rag
import semantic
import symbols
from tracing import Trace

PACKAGES = ("requests", "httpx", "urllib3", "anyio", "packaging", "httpcore")
MODES = ("tfidf", "hybrid", "bm25", "symbols")


def corpus(package):
    dist = distribution(package)
    root = Path(dist.locate_file(package))
    sources = {}
    cases = []
    for file in sorted(root.rglob("*.py")):
        path = file.relative_to(root.parent).as_posix()
        text = file.read_text(encoding="utf8")
        lines = text.splitlines(keepends=True)
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
                continue
            doc = ast.get_docstring(node)
            if not doc:
                continue
            expr = node.body[0]
            for i in range(expr.lineno-1, expr.end_lineno):
                lines[i] = "\n"
            if len(node.body) == 1:
                lines[expr.lineno-1] = " " * expr.col_offset + "pass\n"
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and len(node.body)>1:
                query = doc.splitlines()[0].strip()
                if len(query.split()) >= 6 and len(query) <= 180:
                    cases.append((query, path, node.lineno))
        sources[path] = "".join(lines)
        ast.parse(sources[path])
    counts = Counter(q for q, _, _ in cases)
    cases = [case for case in cases if counts[case[0]] == 1]
    cases.sort(key=lambda row: hashlib.sha256(repr(row).encode()).digest())
    return dist.version, sources, cases[:40]


def rank(docs, path, line):
    for position, doc in enumerate(docs, 1):
        first, last = map(int, re.search(r":L(\d+)-L(\d+)$", doc.metadata["ref"]).groups())
        if doc.metadata["source"] == path and first <= line <= last:
            return position
    return 0


def evaluate():
    rows = []
    versions = {}
    for package in PACKAGES:
        version, sources, cases = corpus(package)
        versions[package] = dict(version=version, files=len(sources), questions=len(cases),
                                 digest=hashlib.sha256(json.dumps(sources).encode()).hexdigest())
        for query, path, line in cases:
            trace = Trace()
            tf = rag.lexical(sources, query, trace)
            hybrid = rag.fuse({"tfidf": tf, "semantic": semantic.retrieve(sources, query, trace)})
            sets = (tf, hybrid, symbols.retrieve(sources, query, trace, dense=False),
                    symbols.retrieve(sources, query, trace))
            row = dict(package=package, query=query, target=f"{path}:{line}")
            for mode, docs in zip(MODES, sets):
                row[mode] = rank(docs, path, line)
                row[mode+"_refs"] = " | ".join(d.metadata["ref"] for d in docs)
            rows.append(row)
        print(package, len(cases), flush=True)
    return rows, versions


def metrics(rows):
    result = {}
    for mode in MODES:
        ranks = [row[mode] for row in rows]
        result[mode] = dict(top1=ranks.count(1), top4=sum(bool(r) for r in ranks),
                            mrr4=round(statistics.mean(1/r if r else 0 for r in ranks), 4))
    return result


if __name__ == "__main__":
    dest = Path(__file__).parent / "results" / time.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True)
    rows, versions = evaluate()
    with (dest/"ranks.csv").open("w", encoding="utf8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = dict(packages=versions, total=len(rows), metrics=metrics(rows))
    (dest/"summary.json").write_text(json.dumps(summary, indent=2))
    print(dest, summary["total"], summary["metrics"])
