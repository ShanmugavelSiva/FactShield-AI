# Phase 2: evidence from full articles

Off by default. Set `FACTSHIELD_RAG_ENABLED=true` before starting the backend to switch it on.

| Milestone | Status |
|---|---|
| M0 Feasibility | Done |
| M1 Article ingestion | Done |
| M2 Passages | Done |
| M3 Hybrid search (BM25, Qwen3, ChromaDB, RRF) | Done |
| M4 Reranking | **DEFERRED, not implemented** |
| M5 Evidence-grounded assessment | Done, tested with mocks only |
| M6 Follow-up questions | Not started |
| M7 Frontend, evaluation, deployment preparation | Not started |

## Why M4 is deferred

- **Memory:** a cross-encoder is another model of several hundred megabytes. Render's free plan has
  512 MB for the whole service. The backend with Phase 2 on already used about 267 MB, and Qwen3
  needs about 1.2 GB of its own in Ollama.
- **Little to gain yet:** in the M3 evaluation (25 questions, 25 passages) a relevant passage was in the
  top 5 for every question. The assessment step receives the top 6, so their order matters less.

Reconsider it if a larger evaluation shows relevant passages missing from the top 6, and either the
hosting plan has enough memory (roughly 2 GB, to be measured) or a hosted reranking service is approved. It would go between
`HybridRetriever.search` and `number_sentences`.

## How a verdict is made

1. Gemini splits the submission into claims (Phase 1 code).
2. Google News finds articles, and the ingestor reads those that allow it.
3. Hybrid search picks passages for each claim.
4. Every sentence gets an id: `S2-5` is the fifth retrieved sentence of source 2, and `S2-0` is its headline.
5. Gemini returns ids, stances and a verdict. It returns no quotes, URLs or explanations.
6. Code looks up each id, copies the exact sentence and applies the Phase 1 verdict rules.

If Gemini is unavailable, claims have no verdict (`null`) instead of an invented one. The machine
learning classifier is not used here.

## Settings

| Variable | Default |
|---|---|
| `FACTSHIELD_RAG_ENABLED` | off |
| `FACTSHIELD_RAG_DATA` | `app/data/rag` |
| `FACTSHIELD_OLLAMA_URL` | `http://127.0.0.1:11434` |
| `FACTSHIELD_EMBEDDING_MODEL` | `qwen3-embedding:0.6b` |

Semantic search also needs `pip install -r requirements-rag.txt`. Without it, search uses BM25 only.

Do not switch this on for a public server until the API has authentication and rate limiting.
