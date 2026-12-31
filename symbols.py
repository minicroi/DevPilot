"""Local Python retrieval. Rank short passages, return bounded source evidence."""
import ast
import math
import re
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from langchain_core.documents import Document

from rag import terms
from semantic import encoder


@dataclass(frozen=True)
class Passage:
    path: str
    symbol: str
    first: int
    last: int
    offset: int
    text: str


def tokenize(text):
    return list(terms(re.sub(r"([a-z])([A-Z])", r"\1 \2", text)))


@lru_cache(maxsize=512)
def split(path, text):
    """Prefer function boundaries. Keep module code and tolerate unfinished drafts."""
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    regions = []

    def visit(body, prefix=""):
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, prefix + node.name + ".")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                regions.append((node.lineno - 1, node.end_lineno, prefix + node.name))

    try:
        visit(ast.parse(text).body)
    except (SyntaxError, ValueError, RecursionError):
        pass
    chunks = []

    def add(start, end, symbol):
        while start < end:
            stop = start + 1
            while stop < end and offsets[stop+1] - offsets[start] <= 850:
                stop += 1
            raw = text[offsets[start]:offsets[stop]]
            if raw.strip():
                chunks.append(Passage(path, symbol, start+1, stop, offsets[start], raw))
            start = stop

    cursor = 0
    for start, end, symbol in regions:
        add(cursor, start, "")
        add(start, end, symbol)
        cursor = end
    add(cursor, len(lines), "")
    return chunks


@lru_cache(maxsize=512)
def embed_file(path, text):
    chunks = split(path, text)
    inputs = [f"{p.symbol}\n{p.text[:1000]}" for p in chunks]
    if not inputs:
        return np.empty((0, 384), dtype=np.float32)
    return np.asarray(encoder().embed_documents(inputs), dtype=np.float32)


@lru_cache(maxsize=1)
def index(items):
    chunks = [piece for path, text in items for piece in split(path, text)]
    vectors = np.vstack([embed_file(path, text) for path, text in items])
    rows = [Counter(tokenize(f"{p.path} {p.symbol} {p.text[:1000]}")) for p in chunks]
    df = Counter(term for row in rows for term in row)
    weights = {term: math.log(1+(len(rows)-freq+.5)/(freq+.5)) for term, freq in df.items()}
    avg = sum(map(lambda row: sum(row.values()), rows)) / max(1, len(rows))
    postings = {}
    for i, row in enumerate(rows):
        norm = 1.2 * (.25 + .75 * sum(row.values()) / (avg or 1))
        for term, count in row.items():
            postings.setdefault(term, []).append((i, weights[term]*count*2.2/(count+norm)))
    return chunks, vectors, postings


def retrieve(sources, query, trace, *, dense=True, hybrid=False):
    items = tuple(sorted((p, text) for p, text in sources.items() if p.lower().endswith(".py")))
    if not items:
        return []
    hits = embed_file.cache_info().misses
    chunks, vectors, postings = index(items)
    if not chunks:
        return []
    channels = {}
    if hybrid or not dense:
        lexical = np.zeros(len(chunks))
        for term in set(tokenize(query)):
            for i, score in postings.get(term, ()):
                lexical[i] += score
        channels["BM25"] = lexical
    if dense:
        channels["BGE"] = vectors @ np.asarray(encoder().embed_query(query), dtype=np.float32)
    ranks = {}
    for name, scores in channels.items():
        for rank, i in enumerate(np.argsort(-scores, kind="stable")[:20], 1):
            if scores[i] > 0:
                ranks.setdefault(int(i), {})[name] = rank
    if len(channels) == 1:
        scores = next(iter(channels.values()))
        fused = {i: float(scores[i]) for i in ranks}
    else:
        fused = {i: sum(1/(60+r) for r in positions.values()) for i, positions in ranks.items()}
    chosen = []
    seen = set()
    for i in sorted(fused, key=fused.get, reverse=True):
        p = chunks[i]
        key = (p.path, p.symbol or p.offset)
        if key in seen:
            continue
        seen.add(key)
        visible = p.text[:850]
        last = p.first + len(visible.splitlines()) - 1
        chosen.append(Document(page_content=visible, metadata={
            "source": p.path, "start_index": p.offset, "symbol": p.symbol,
            "ref": f"{p.path}:L{p.first}-L{last}", "ranks": ranks[i], "score": fused[i]}))
        if len(chosen) == 4:
            break
    trace.add("AST · 函数检索", 片段数=len(chunks), 重新编码文件数=embed_file.cache_info().misses-hits,
              候选数=len(ranks), 通道=list(channels))
    return chosen
