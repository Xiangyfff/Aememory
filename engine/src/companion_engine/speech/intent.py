"""可选的本地意图分类器。原型来自适配器，只读归一化向量，不保存问句。"""
import numpy as np
from threading import Lock


class IntentIndex:
    def __init__(self, embedder, examples: dict[str, tuple[str, ...]]):
        self.embedder = embedder
        self.examples = examples
        self.matrix = None
        self.lock = Lock()

    def warm(self):
        with self.lock:
            if self.matrix is not None:
                return
            rows = []
            for samples in self.examples.values():
                for example in samples:
                    vector = self.embedder.vector(example)
                    if vector is None:
                        return
                    rows.append(vector)
            self.matrix = np.stack(rows)

    def classify(self, masked: str) -> str | None:
        if self.matrix is None or not self.lock.acquire(blocking=False):
            return None
        try:
            vector = self.embedder.vector(masked)
            if vector is None:
                return None
            scores = self.matrix @ vector
            start = 0
            best = []
            for label, examples in self.examples.items():
                end = start + len(examples)
                best.append((float(scores[start:end].max()), label))
                start = end
            best.sort(reverse=True)
            if best[0][0] >= .78 and best[0][0] - best[1][0] >= .05:
                return best[0][1]
            return None
        finally:
            self.lock.release()
