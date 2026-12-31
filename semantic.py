"""LangChain Embeddings adapter and local vector index."""
from functools import lru_cache

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer
from langchain_core.embeddings import Embeddings
from langchain_core.vectorstores import InMemoryVectorStore

from download_model import ROOT
from rag import split_files


class BGE(Embeddings):
    def __init__(self):
        if not all((ROOT / f).is_file() for f in ("model_quantized.onnx", "tokenizer.json")):
            raise RuntimeError("请先运行 python3 download_model.py 安装 BGE-small-en-v1.5")
        self.tokenizer = Tokenizer.from_file(str(ROOT / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("[PAD]") or 0)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        self.session = ort.InferenceSession(str(ROOT / "model_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])

    def embed_documents(self, texts):
        # Weight window CLS vectors by non-padding length before L2 normalization.
        vectors = []
        for offset in range(0, len(texts), 8):
            batch = self.tokenizer.encode_batch(texts[offset:offset+8])
            windows = [(i,w) for i,item in enumerate(batch) for w in [item]+item.overflowing]
            sums = np.zeros((len(batch),384),dtype=np.float32)
            for j in range(0,len(windows),8):
                group = windows[j:j+8]
                mask = np.array([w.attention_mask for _,w in group],dtype=np.int64)
                inputs = dict(input_ids=np.array([w.ids for _,w in group],dtype=np.int64),
                              attention_mask=mask,token_type_ids=np.zeros_like(mask))
                hidden = self.session.run(None,{x.name:inputs[x.name] for x in self.session.get_inputs()})[0]
                for (i, _), vec, length in zip(group, hidden[:, 0, :], mask.sum(axis=1)):
                    sums[i] += vec * length
            norms = np.linalg.norm(sums,axis=1,keepdims=True)
            vectors.extend((sums/np.maximum(norms,1e-12)).tolist())
        return vectors

    def embed_query(self, text):
        return self.embed_documents(["Represent this sentence for searching relevant passages: " + text])[0]


@lru_cache(maxsize=1)
def encoder():
    return BGE()


@lru_cache(maxsize=1)
def vector_index(items):
    docs = list(split_files(items))
    store = InMemoryVectorStore(encoder())
    if docs:
        store.add_documents(docs)
    return store,len(docs)


def retrieve(sources, question, trace):
    before = vector_index.cache_info().hits
    store,count = vector_index(tuple(sources.items()))
    trace.add("LangChain · BGE 本地向量库",片段数=count,维度=384,
              复用索引=vector_index.cache_info().hits>before)
    matches = store.similarity_search_with_score(question,k=4) if count else []
    return [doc.model_copy(update={"metadata":dict(doc.metadata,score=round(float(score),5))})
            for doc,score in matches]
