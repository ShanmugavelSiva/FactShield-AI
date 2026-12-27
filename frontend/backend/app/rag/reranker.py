"""Optional cross-encoder: reads the question and a passage together and scores the pair.

Off unless FACTSHIELD_RERANKER_DIR names a folder with model.onnx and tokenizer.json. As downloaded it
needs about 700 MB of memory. After the preparation in lean_reranker.py it needs about 200 MB. A high score means "about this question".
It is not a sign that a passage is true.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Protocol

from app.rag.embeddings import ProviderUnavailable
from app.rag.lean_reranker import MODEL, LeanReranker

MAX_TOKENS = 512


class Reranker(Protocol):
    def score(self, query: str, passages: list[str]) -> list[float]: ...


class OnnxReranker:
    """Loads the model at the first use. One pass at a time, on one processor core."""

    def __init__(self, folder: Path):
        self._folder, self._lock = folder, threading.Lock()
        self._loaded: tuple | None = None

    @classmethod
    def from_environment(cls) -> "Reranker | None":
        folder = os.getenv("FACTSHIELD_RERANKER_DIR", "").strip()
        if not folder:
            return None
        return LeanReranker(Path(folder)) if (Path(folder) / MODEL).is_file() else cls(Path(folder))

    def _load(self) -> tuple:
        if self._loaded is None:
            try:
                import onnxruntime
                from tokenizers import Tokenizer, Truncation
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = 1
                options.enable_cpu_mem_arena = False
                session = onnxruntime.InferenceSession(
                    str(self._folder / "model.onnx"), options, providers=["CPUExecutionProvider"]
                )
                tokenizer = Tokenizer.from_file(str(self._folder / "tokenizer.json")).compile()
            except Exception as error:  # missing package or file, or a damaged model
                raise ProviderUnavailable(f"Reranker could not be loaded: {type(error).__name__}") from error
            self._loaded = session, {item.name for item in session.get_inputs()}, tokenizer, Truncation(MAX_TOKENS)
        return self._loaded

    def score(self, query: str, passages: list[str]) -> list[float]:
        import numpy
        with self._lock:
            session, inputs, tokenizer, truncation = self._load()
            scores = []
            try:
                for passage in passages:
                    encoded = tokenizer.encode((query, passage), padding=None, truncation=truncation)
                    values = {
                        "input_ids": encoded.ids, "attention_mask": encoded.attention_mask, "token_type_ids": encoded.type_ids,
                    }
                    feed = {name: numpy.array([ids], dtype=numpy.int64) for name, ids in values.items() if name in inputs}
                    scores.append(float(session.run(None, feed)[0].ravel()[0]))
            except Exception as error:
                raise ProviderUnavailable(f"Reranker failed: {type(error).__name__}") from error
        return scores
