"""Tiny persistent vector store: one directory per index (namespace), chunks.jsonl + vectors.npy.
Tenant isolation is physical: a company index lives in its own directory and search only ever
opens one index. Swap for Postgres + pgvector (one schema per tenant) in production."""
import json
import re
import threading
from pathlib import Path

import numpy as np

from . import config, embeddings

_lock = threading.Lock()
SAFE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def index_dir(namespace):
    kind, _, name = namespace.partition(":")
    if kind == "tenant":
        if not SAFE.match(name or ""):
            raise ValueError("invalid tenant id (a-z, 0-9, _ -)")
        return config.DATA_DIR / "indexes" / "tenants" / name
    if kind in ("reference", "legal", "clauses"):
        return config.DATA_DIR / "indexes" / kind
    raise ValueError(f"unknown index {namespace}")


class Index:
    def __init__(self, namespace):
        self.namespace = namespace
        self.dir = index_dir(namespace)
        self.chunks, self.vecs = [], None
        self._load()

    def _load(self):
        cj, vp, meta = self.dir / "chunks.jsonl", self.dir / "vectors.npy", self.dir / "meta.json"
        if cj.exists() and vp.exists():
            m = json.loads(meta.read_text()) if meta.exists() else {}
            if m.get("model") != embeddings.model_id():
                # embedding model changed: re-embed
                self.chunks = [json.loads(l) for l in cj.read_text(encoding="utf-8").splitlines() if l.strip()]
                self.vecs = embeddings.embed([c["text"] for c in self.chunks]) if self.chunks else None
                self._save()
            else:
                self.chunks = [json.loads(l) for l in cj.read_text(encoding="utf-8").splitlines() if l.strip()]
                self.vecs = np.load(vp)

    def _save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "chunks.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in self.chunks), encoding="utf-8")
        np.save(self.dir / "vectors.npy", self.vecs if self.vecs is not None else np.zeros((0, 1), dtype=np.float32))
        (self.dir / "meta.json").write_text(json.dumps({"model": embeddings.model_id(), "count": len(self.chunks)}))

    def add(self, chunks):
        if not chunks:
            return 0
        v = embeddings.embed([c["text"] for c in chunks])
        with _lock:
            self.chunks += chunks
            self.vecs = v if self.vecs is None or len(self.vecs) == 0 else np.vstack([self.vecs, v])
            self._save()
        return len(chunks)

    def update_meta(self, pred, **changes):
        n = 0
        with _lock:
            for c in self.chunks:
                if pred(c):
                    c.update(changes)
                    n += 1
            self._save()
        return n

    def delete(self, pred):
        with _lock:
            keep = [i for i, c in enumerate(self.chunks) if not pred(c)]
            removed = len(self.chunks) - len(keep)
            self.chunks = [self.chunks[i] for i in keep]
            self.vecs = self.vecs[keep] if self.vecs is not None and len(keep) else None
            self._save()
        return removed

    def search(self, query, k=5, filters=None):
        if not self.chunks or self.vecs is None or len(self.vecs) == 0:
            return []
        q = embeddings.embed([query], kind="query")[0]
        scores = self.vecs @ q
        order = np.argsort(-scores)
        out = []
        for i in order:
            c = self.chunks[int(i)]
            if filters and any((c.get(k_) not in v) if isinstance(v, (list, tuple, set)) else c.get(k_) != v
                               for k_, v in filters.items()):
                continue
            out.append({**c, "score": float(scores[int(i)])})
            if len(out) >= k:
                break
        return out
