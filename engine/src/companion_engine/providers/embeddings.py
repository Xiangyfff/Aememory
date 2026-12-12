from pathlib import Path
from threading import Lock

import numpy as np

MODEL = "BAAI/bge-small-zh-v1.5"
INDEX_VERSION = f"{MODEL}:1"
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
class Embedder:
    def __init__(self, cache: Path):
        self.cache = cache
        self.model = None
        self.lock = Lock()
        self.unavailable = False

    def load(self, download=False):
        from fastembed import TextEmbedding

        return TextEmbedding(MODEL, cache_dir=str(self.cache), threads=2, local_files_only=not download)

    def prepare(self):
        with self.lock:
            self.model = self.load(download=True)
            self.unavailable = False

    def vector(self, text, query=False):
        with self.lock:
            if self.unavailable:
                return None
            try:
                if self.model is None:
                    self.model = self.load()
                prompt = QUERY_PREFIX + text if query else text
                vector = np.asarray(next(iter(self.model.embed([prompt]))), dtype="<f4").copy()
                norm = float(np.linalg.norm(vector))
                return vector / norm if norm else None
            except (ImportError, OSError, RuntimeError, ValueError, StopIteration):
                self.unavailable = True
                return None
