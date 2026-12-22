"""Measure re-indexing after editing one source, after ONNX warmup."""
from pathlib import Path
import json
import statistics
import time
import symbols
from bench_symbols import corpus
from tracing import Trace


def measure(sources, query):
    trace = Trace()
    start = time.perf_counter()
    docs = symbols.retrieve(sources, query, trace)
    seconds = time.perf_counter() - start
    return [d.metadata["ref"] for d in docs], seconds, trace.events[-1]["details"]["重新编码文件数"]


if __name__ == "__main__":
    version, sources, cases = corpus("requests")
    path = "requests/sessions.py"
    text = sources[path]
    measure(sources, cases[0][0])
    runs = []
    for i in range(3):
        sources[path] = text + f"\n# revision {i}\n"
        query = cases[i][0]
        cached, partial, changed = measure(sources, query)
        symbols.index.cache_clear()
        symbols.embed_file.cache_clear()
        symbols.split.cache_clear()
        fresh, full, encoded = measure(sources, query)
        assert cached == fresh and changed == 1 and encoded == len(sources)
        runs.append(dict(incremental=partial, full=full, files=encoded, changed=changed, refs=cached))
    print({key: statistics.median(r[key] for r in runs) for key in ("incremental", "full")})
    out = Path(__file__).parent / "results"
    out.mkdir(exist_ok=True)
    (out/"index.json").write_text(json.dumps(runs, indent=2))
