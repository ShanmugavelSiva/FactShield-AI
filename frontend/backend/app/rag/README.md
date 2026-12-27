# Phase 2: evidence from full articles

Off by default. Set `FACTSHIELD_RAG_ENABLED=true` before starting the backend to switch it on.

| Milestone | Status |
|---|---|
| M0 Feasibility | Done |
| M1 Article ingestion | Done, checked live |
| M2 Passages | Done |
| M3 Hybrid search (BM25, Qwen3, RRF) | Done, checked with real embeddings. Uses a built-in vector index, or ChromaDB if installed |
| M4 Cross-encoder reranking | Done and measured, optional, **off by default.** Not measured on a real server. A light passage selection is used instead |
| M5 Evidence-grounded assessment | **PARTIAL.** The live run of 27 December 2026 gave one wrong verdict. That is fixed and tested offline, live test pending. Full articles of three publishers were imported on that day and are part of the prepared live test |
| M6 Follow-up questions, comparison, timeline, reports, sharing | Follow-up: one live question answered correctly. Comparison: live summaries said more than their quotes. That is fixed and tested offline, live test pending |
| M7 Frontend integration, optional accounts, daily challenge | Done, checked in a browser with faked outside services |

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

### Independence and dates

- A source that largely repeats another source's text or headline is marked as a copy and is not counted
  as a second publisher.
- If only one publisher addresses a claim, the report says so.
- Editions of one publisher, such as BBC and BBC News தமிழ், count once.
- If a claim names a year that the quotes do not mention, the report asks the reader to check the date.
- A report published before the time named in the claim is background only, whatever the AI says.
- A sentence that shares no word with the claim, or that orders the reader to give a verdict, is only background.
- **Another language:** the code cannot compare a claim with a sentence in another language, so such a sentence never
  settles a claim. It is shown with its exact words and link, marked as being in another language. That is not a
  statement that it is irrelevant. If it seems to contradict sentences that can be compared, SUPPORTED or REFUTED becomes
  UNVERIFIED. The language is guessed from the letters and common words, so two other languages in Latin letters
  are not told apart. No translation is made.
- SUPPORTED becomes UNVERIFIED if the quotes lack a figure of the claim. Dates and names such as T20 are left out.
- `relevance.py`: a sentence supports a claim only if it shares enough words with it. A duration belongs to one event, so
  "reaches the Moon in 40 days" does not support "enters the orbit in 40 days". Another duration or date is no support either.
- Plans and estimates are recognized in English and Tamil. They cannot show that something happened.
- Tamil number words, Tamil digits, short month names (ஆக.) and denials such as மாட்டார், அல்ல and கிடையாது are read like their usual forms.
- The same rules now apply to the checks with headlines only: `/evidence/investigate`, `/fact-check` and `/verify`.
- Every passage that Gemini read but did not use is checked again. If one seems to give another number, duration, date, stage or place
  for the same event, or denies it, SUPPORTED or REFUTED becomes UNVERIFIED and the sentence is shown as background.
  Code does not call it a contradiction. This compares words and figures, so a contradiction in quite different words can be missed.
- Every part of "A happened and B happened" needs its own evidence.
- `publisher_check` counts separate publishers whose full article is behind the verdict. Headlines, copies, editions and
  a second page of one site do not count. Below three, the report says so. The verdict itself does not need three.
- A claim that cannot be matched with the submitted text is not checked, and the report lists it.

Code cannot see shared owners, and the report says so, or a story that two newsrooms rewrote from the same agency report. The
publisher count is therefore an upper limit, not proof of independent confirmation.

## Follow-up questions and comparisons

`wording.py` checks the summaries of a comparison: names, numbers and dates that the cited sentences lack, denials, and strong
words such as "only", "first", "all", "never", "because", "leads", "owns" and "increased", and a plan told as something that happened. A summary that says too much is
replaced by a note, and its sentences stay. This finds known kinds of overstatement and does not prove a meaning, so the
quotes are always shown next to it. A summary in another language than its sentences cannot be checked, and a note says so.

Here Gemini does write sentences. Each one must cite listed evidence. Code removes a sentence if it
cites nothing valid, or contains a number, a quotation, a link or a well-known news organization that the cited evidence does not. A number
from the submitted claim or from the question does not count as evidence. Code
cannot prove that a sentence has the right meaning, so the interface shows the exact quotes with it.

If Gemini cannot answer a question, the page offers the related article passages instead. They are found
by the same search and shown without any interpretation.

## M4: what is used instead of a cross-encoder

`ranking.py` keeps the order from rank fusion, drops near-copies and takes at most three passages per
publisher. It does not judge meaning. Measured on 25 questions over 25 passages, top 6 passages:

| | Relevant passage first | Recall | Publishers |
|---|---|---|---|
| Rank fusion only | 19 of 25 | 0.97 | 1.92 |
| With light selection | 19 of 25 | 0.96 | 2.12 |

So it adds some source variety and costs a little recall. It does not make the ranking more accurate.

### The optional cross-encoder

`reranker.py` can run a small multilingual cross-encoder (119 MB) on the processor. Measured on 33 questions,
13 of them Tamil, over 119 passages from real articles, top 6 passages:

| | Relevant passage first | Relevant passage in top 6 | Recall |
|---|---|---|---|
| Light selection | 22 of 33 | 32 of 33 | 0.87 |
| Cross-encoder, then light selection | 27 of 33 | 33 of 33 | 0.92 |

As downloaded it raises the peak memory of this measurement from about 120 to 790 MB. `lean_reranker.py` prepares the
same model so that it needs 340 MB here and gives identical scores. The whole backend then stays below 512 MB. It is off
unless `FACTSHIELD_RERANKER_DIR` is set. Other fusion weights and 23 light formulas were tried and were not better on unseen
questions. The questions and labels were written by Claude, so treat small differences with care.

Preparation and memory are described in [DEPLOYMENT.md](../../DEPLOYMENT.md).

## Tamil

Tested by code: Tamil claims, quotes, conflicts, questions and reports keep their exact letters from the page to
the downloaded file. Keyword search matches words with different endings. With the real Qwen3 model, English questions
found the right Tamil passage and the other way round. Two Tamil claims were judged correctly by the real Gemini.

The Tamil texts and the open questions about them are in [TAMIL_REVIEW.md](../../TAMIL_REVIEW.md).

Not checked: whether a fluent reader finds the suggested questions and Gemini's Tamil answers natural.
Nobody has proofread them. The interface itself is in English.

## Evaluation

`evaluation/live_check.py` checks three known claims on the real internet, with at most 6 Gemini
requests and 20 other requests. It stops at the first 429 or 503 from any server. The argument `second`
selects another set: two Tamil claims and one invented local claim.
Tests never use the network or Gemini.

`evaluation/live_validate.py` checks a claim on which two saved articles disagree, one follow-up question, one comparison,
and a claim that three publishers report, through the real routes. Without arguments it only shows its plan. With
`--run-live` it uses 6 Gemini requests, never more, and no web requests, and ends at the first failed request.
`--check FOLDER` judges a finished run again and sends nothing. It fails if any level fails: requests answered, form of the
answer, exact quotes, and whether the articles really support the result. The three-publisher scenario uses
three full articles that were imported on 27 December 2026, if they are on this computer. No live run has used them yet.

`evaluation/import_articles.py` reads articles that a person saved by hand, without opening any address. It is described
in [DEPLOYMENT.md](../../DEPLOYMENT.md#articles-for-the-three-publisher-check).

### Live validation, 27 December 2026

All 6 requests were answered and all 34 quotes are exact, but only the follow-up question passes the corrected check.

| Scenario | Result | Reason |
|---|---|---|
| Conflict | FAIL | "40 days to lunar orbit" was SUPPORTED. Gemini left out the report that the craft arrived on 5 August |
| Follow-up question | PASS | Right date from the right sentence |
| Comparison | FAIL | Four of six summaries said more than their sentences, and a valid point was removed |
| Three publishers | FAIL | One full article and two headlines |

With the saved answers, the present code gives UNVERIFIED for the 40 days and shows the 5 August sentence. This is a replay,
not a new live test.

### M5 live results, 26 December 2026

| Claim | Phase 1 | Live | Evidence |
|---|---|---|---|
| E1 Artemis II | SUPPORTED | SUPPORTED | 2 sentences, NASA |
| E2 Fed raised rates in December 2026 | UNVERIFIED | SUPPORTED | "On December 9 …" in an article of 24 December 2026 |
| E4 5G causes COVID-19 | REFUTED | REFUTED | 3 sentences, UNICEF |
| T1 Chandrayaan-3 landing (Tamil) | SUPPORTED | SUPPORTED | 1 sentence, Hindu Tamil Thisai |
| T5 Chandrayaan-3 with astronauts (Tamil) | REFUTED | REFUTED | 2 sentences, BBC News தமிழ் |
| E9 invented local detail | UNVERIFIED | UNVERIFIED | no search result, so Gemini did not judge it |

All 9 quotes match the source text exactly, and all 11 Gemini requests were answered. For E2 the article text
settles what the Phase 1 headlines could not, so the live verdict is the better one.

What these runs do not show: every verdict rests on one publisher, no sources conflicted, and UNVERIFIED was
reached only because nothing was found. The article behind T5 was written before the landing and describes the
plan. In T5 one of two claims was dropped without notice, which has been fixed since.

The saved data cannot close that gap. It holds eight full articles, each with an unchanged text and no copies among
them, but no subject has more than two publishers: Chandrayaan-3 has BBC News Tamil and Hindu Tamil Thisai. For the
T20 final only the BBC article could be read. Three full articles about Artemis II were imported later, on 27 December 2026.

Settings, memory and hosting are described in [DEPLOYMENT.md](../../DEPLOYMENT.md).
