# Phase 2: evidence from full articles

Off by default. Set `FACTSHIELD_RAG_ENABLED=true` before starting the backend to switch it on.

| Milestone | Status |
|---|---|
| M0 Feasibility | Done |
| M1 Article ingestion | Done, checked live |
| M2 Passages | Done |
| M3 Hybrid search (BM25, Qwen3, ChromaDB, RRF) | Done, checked with real embeddings |
| M4 Cross-encoder reranking | **DEFERRED, not implemented.** A light passage selection is used instead |
| M5 Evidence-grounded assessment | Implemented. Retrieval checked live, Gemini step tested with mocks only |
| M6 Follow-up questions, comparison, timeline, reports, sharing | Implemented, tested with mocks only |
| M7 Frontend integration | Done, checked in a browser with faked outside services |

## How a verdict is made

1. Gemini splits the submission into claims (Phase 1 code).
2. Google News finds articles, and the ingestor reads those that allow it.
3. Hybrid search picks passages for each claim, and `ranking.py` removes near-copies.
4. Every sentence gets an id: `S2-5` is sentence 5 of source 2, and `S2-0` is its headline.
5. Gemini returns ids, stances and a verdict. It returns no quotes, URLs or explanations.
6. Code looks up each id, copies the exact sentence and applies the Phase 1 verdict rules.

If Gemini is unavailable, claims have no verdict (`null`) instead of an invented one. A submitted
article, or a copy of it, never counts as evidence for itself. The machine learning classifier is
shown as a separate style signal and never affects a verdict.

## Follow-up questions and comparisons

Here Gemini does write sentences. Each one must cite listed evidence. Code removes a sentence if it
cites nothing valid, or contains a number or a quotation that the cited evidence does not. Code
cannot prove that a sentence has the right meaning, so the interface shows the exact quotes with it.

## M4: what is used instead of a cross-encoder

`ranking.py` keeps the order from rank fusion, drops near-copies and takes at most three passages per
publisher. It does not judge meaning. Measured on 25 questions over 25 passages, top 6 passages:

| | Relevant passage first | Recall | Publishers |
|---|---|---|---|
| Rank fusion only | 19 of 25 | 0.97 | 1.92 |
| With light selection | 19 of 25 | 0.96 | 2.12 |

So it adds some source variety and costs a little recall. It does not make the ranking more accurate.

A cross-encoder stays deferred because it is another model of several hundred megabytes, and a
relevant passage was already in the top 6 for every question. Reconsider it if a larger evaluation
shows relevant passages missing, and the host has roughly 2 GB of memory (to be measured) or a hosted
reranking service is approved. It would replace the call to `select_passages`.

## Evaluation

`evaluation/live_check.py` checks three known claims on the real internet, with at most 6 Gemini
requests and 20 other requests. Tests never use the network or Gemini.

Settings, memory and hosting are described in [DEPLOYMENT.md](../../DEPLOYMENT.md).
