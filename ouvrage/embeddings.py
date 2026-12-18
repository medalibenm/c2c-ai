"""Embeddings: Voyage AI (recommended with Claude), any OpenAI-compatible embeddings endpoint,
or a local hashed character n-gram model (no network, good enough for French lexical matching in a demo)."""
import hashlib
import logging
import re

import numpy as np

from . import config
from .textutil import strip_accents

log = logging.getLogger("ouvrage.embeddings")
LOCAL_DIM = 2048


def provider():
    p = config.EMBEDDINGS_PROVIDER
    if p == "auto":
        if config.VOYAGE_API_KEY:
            return "voyage"
        if config.EMBEDDINGS_BASE_URL and config.EMBEDDINGS_API_KEY:
            return "openai_compat"
        return "local"
    return p


def model_id():
    p = provider()
    return {"voyage": f"voyage:{config.VOYAGE_MODEL}", "openai_compat": f"oai:{config.EMBEDDINGS_MODEL}"}.get(p, f"local-hash-{LOCAL_DIM}")


def _local(texts):
    out = np.zeros((len(texts), LOCAL_DIM), dtype=np.float32)
    for i, t in enumerate(texts):
        t = " " + re.sub(r"\s+", " ", strip_accents(t)) + " "
        words = t.split()
        feats = [t[j:j + n] for n in (3, 4, 5) for j in range(max(len(t) - n + 1, 0))] + words + words
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
            out[i, h % LOCAL_DIM] += 1.0 if (h >> 63) == 0 else -1.0
        out[i] = np.sign(out[i]) * np.log1p(np.abs(out[i]))
    n = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.maximum(n, 1e-9)


def embed(texts, kind="document"):
    texts = [t or "" for t in texts]
    if not texts:
        return np.zeros((0, LOCAL_DIM), dtype=np.float32)
    p = provider()
    if p == "voyage":
        import voyageai
        client = voyageai.Client(api_key=config.VOYAGE_API_KEY)
        vecs = []
        for i in range(0, len(texts), 64):
            r = client.embed(texts[i:i + 64], model=config.VOYAGE_MODEL, input_type="query" if kind == "query" else "document")
            vecs += r.embeddings
        v = np.array(vecs, dtype=np.float32)
    elif p == "openai_compat":
        from openai import OpenAI
        client = OpenAI(api_key=config.EMBEDDINGS_API_KEY, base_url=config.EMBEDDINGS_BASE_URL)
        vecs = []
        for i in range(0, len(texts), 64):
            r = client.embeddings.create(model=config.EMBEDDINGS_MODEL, input=texts[i:i + 64])
            vecs += [d.embedding for d in r.data]
        v = np.array(vecs, dtype=np.float32)
    else:
        return _local(texts)
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
