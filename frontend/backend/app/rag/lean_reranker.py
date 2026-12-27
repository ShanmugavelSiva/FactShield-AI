"""The cross-encoder in about a fifth of the memory. Same model, same scores.

Four fifths of the model file is one table with a row for each of 250,000 word pieces, and a passage
needs only a few hundred of them. `prepare` moves that table out of the model, so that single rows
can be read from the disk. The tokenizer library, which needs more memory than the model, is replaced
by the short search below. Prepare the files once, on any computer:

    python -m app.rag.lean_reranker FOLDER      (FOLDER has model.onnx and tokenizer.json)
"""

from __future__ import annotations

import json
import os
import sys
import threading
import unicodedata
from array import array
from pathlib import Path
from typing import Iterator

from app.rag.embeddings import ProviderUnavailable

MODEL, ROWS, PIECES, SCORES = "lean-model.onnx", "lean-rows.bin", "lean-pieces.txt", "lean-scores.bin"
MAX_TOKENS = 512
_START, _END, _UNKNOWN = 0, 2, 3
_SPACE = "▁"  # marks the start of a word
# As in the model's own tokenizer: joiners inside Tamil names separate words, control characters vanish.
_INVISIBLE = {code: None for code in (*range(9), 11, *range(14, 32), 127)} | dict.fromkeys((*range(0x200B, 0x2010), 0xFEFF, 0xFFFD, 0x2581), " ")


class Pieces:
    """Splits text into the word pieces of the model: for each word, the split with the best total score."""

    def __init__(self, folder: Path):
        names = (folder / PIECES).read_text(encoding="utf-8").split("\n")
        self._ids = {name: number for number, name in enumerate(names) if name}
        self._scores = array("f")
        with (folder / SCORES).open("rb") as file:
            self._scores.fromfile(file, len(names))
        self._longest = max(map(len, names))
        self._worst = min(self._scores) - 10

    def encode(self, text: str) -> list[int]:
        text = unicodedata.normalize("NFKC", text.translate(_INVISIBLE))
        known: dict[str, list[int]] = {}
        result: list[int] = []
        for word in text.split():
            if word not in known:
                known[word] = self._split(_SPACE + word)
            result += known[word]
        return result

    def _split(self, word: str) -> list[int]:
        best = [(0.0, 0, 0)] + [(float("-inf"), 0, 0)] * len(word)  # score, start and id of the last piece
        for start in range(len(word)):
            score = best[start][0]
            for end in range(start + 1, min(len(word), start + self._longest) + 1):
                number = self._ids.get(word[start:end])
                if number is not None and score + self._scores[number] > best[end][0]:
                    best[end] = score + self._scores[number], start, number
            if best[start + 1][0] < score + self._worst:
                best[start + 1] = score + self._worst, start, _UNKNOWN
        ids: list[int] = []
        end = len(word)
        while end:
            _, start, number = best[end]
            if not (number == _UNKNOWN and ids and ids[-1] == _UNKNOWN):  # unknown letters in a row are one piece
                ids.append(number)
            end = start
        return ids[::-1]


class LeanReranker:
    """Loads the prepared files at the first use. One pass at a time, on one processor core."""

    def __init__(self, folder: Path):
        self._folder, self._lock = folder, threading.Lock()
        self._loaded: tuple | None = None

    def _load(self) -> tuple:
        if self._loaded is None:
            try:
                import onnxruntime
                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = 1
                options.enable_cpu_mem_arena = False
                session = onnxruntime.InferenceSession(str(self._folder / MODEL), options, providers=["CPUExecutionProvider"])
                rows = next(item for item in session.get_inputs() if item.name not in {"input_ids", "attention_mask"})
                kind = {"tensor(uint8)": "uint8", "tensor(int8)": "int8"}[rows.type]
                self._loaded = session, rows.name, kind, rows.shape[-1], (self._folder / ROWS).open("rb", buffering=0), Pieces(self._folder)
            except Exception as error:  # missing package or file, or a damaged one
                raise ProviderUnavailable(f"Reranker could not be loaded: {type(error).__name__}") from error
        return self._loaded

    def score(self, query: str, passages: list[str]) -> list[float]:
        import numpy
        with self._lock:
            session, name, kind, width, table, pieces = self._load()
            try:
                question = pieces.encode(query)[:MAX_TOKENS // 2]
                scores = []
                for passage in passages:
                    room = MAX_TOKENS - len(question) - 4
                    ids = [_START, *question, _END, _END, *pieces.encode(passage)[:room], _END]
                    found = {number: os.pread(table.fileno(), width, number * width) for number in set(ids)}
                    rows = numpy.frombuffer(b"".join(found[number] for number in ids), kind).reshape(1, len(ids), width)
                    feed = {"input_ids": numpy.array([ids], numpy.int64), "attention_mask": numpy.ones((1, len(ids)), numpy.int64), name: rows}
                    scores.append(float(session.run(None, feed)[0].ravel()[0]))
            except Exception as error:
                raise ProviderUnavailable(f"Reranker failed: {type(error).__name__}") from error
        return scores


# Preparing the files. The model is a protobuf message: a list of numbered fields, some of which are messages.


def _number(data, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        value |= (byte & 127) << shift
        at, shift = at + 1, shift + 7
        if byte < 128:
            return value, at


def _fields(data) -> Iterator[tuple[int, object, object]]:
    """(field number, content, the field as it is in the file)"""
    at = 0
    while at < len(data):
        start = at
        key, at = _number(data, at)
        kind = key & 7
        if kind == 0:
            value, at = _number(data, at)
        else:
            size, at = _number(data, at) if kind == 2 else ({1: 8, 5: 4}[kind], at)
            value, at = data[at:at + size], at + size
        yield key >> 3, value, data[start:at]


def _varint(value: int) -> bytes:
    result = bytearray()
    while value > 127:
        result.append(value & 127 | 128)
        value >>= 7
    return bytes([*result, value])


def _field(number: int, value: bytes | int) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _text(data, number: int) -> list[str]:
    return [bytes(value).decode() for field, value, _ in _fields(data) if field == number]


def prepare(folder: Path) -> None:
    model = memoryview((folder / "model.onnx").read_bytes())
    graph = next(value for field, value, _ in _fields(model) if field == 7)
    tables = {_text(value, 8)[0]: value for field, value, _ in _fields(graph) if field == 5}
    name, table = max(tables.items(), key=lambda item: len(item[1]))
    count, width = [value for field, value, _ in _fields(table) if field == 1]
    kind = next(value for field, value, _ in _fields(table) if field == 2)
    rows = next(value for field, value, _ in _fields(table) if field == 9)
    users = [value for field, value, _ in _fields(graph) if field == 1 and name in _text(value, 1)]
    if kind not in {2, 3} or len(rows) != count * width or len(users) != 1 or _text(users[0], 4) != ["Gather"] or _text(users[0], 1)[1] != "input_ids":
        raise SystemExit("This model file has another structure and cannot be prepared.")
    output = _text(users[0], 2)[0]
    # The rows become an input of the model, instead of the result of looking them up.
    sizes = b"".join(_field(1, _field(2, size.encode()) if isinstance(size, str) else _field(1, size)) for size in ("batch", "length", width))
    new_input = _field(11, _field(1, output.encode()) + _field(2, _field(1, _field(1, kind) + _field(2, sizes))))
    kept = b"".join(
        bytes(raw) for field, value, raw in _fields(graph)
        if not (field == 5 and _text(value, 8) == [name]) and not (field == 1 and output in _text(value, 2))
    ) + new_input
    (folder / ROWS).write_bytes(rows)
    (folder / MODEL).write_bytes(b"".join(_field(7, kept) if field == 7 else bytes(raw) for field, _, raw in _fields(model)))
    vocabulary = json.loads((folder / "tokenizer.json").read_text(encoding="utf-8"))["model"]["vocab"]
    # The first four are commands, not text. A submission that contains "<s>" must not become one.
    (folder / PIECES).write_text("\n".join(piece if number > 3 and "\n" not in piece else "" for number, (piece, _) in enumerate(vocabulary)), encoding="utf-8")
    with (folder / SCORES).open("wb") as file:
        array("f", [score for _, score in vocabulary]).tofile(file)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
    print("Ready. Set FACTSHIELD_RERANKER_DIR to this folder.")
