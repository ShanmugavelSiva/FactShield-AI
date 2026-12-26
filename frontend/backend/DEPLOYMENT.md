# Deployment readiness

Assessed on 26 December 2026, branch `phase-2-hybrid-rag`. Nothing described here has been deployed.

**Phase 2 is not ready for production.** Before switching it on:

1. Run `evaluation/live_check.py` with a Gemini key. The Gemini step of Phase 2 has only been tested with mocks.
2. Give the backend a persistent disk or a database. Otherwise saved investigations and shared links
   disappear at every restart.
3. Decide where embeddings run, or accept keyword search only.
4. Set the variables marked "production" below.
5. Update the frontend packages listed under Security.

## Settings

Backend:

| Variable | Default | Production |
|---|---|---|
| `GEMINI_API_KEY` | none | Required for verdicts, questions, comparisons and summaries |
| `GEMINI_MODEL`, `GEMINI_FACTCHECK_MODEL` | `gemini-3.5-flash-lite` | Optional |
| `FACTSHIELD_MODEL_VERSION` | `production` | Optional, selects the style classifier |
| `FACTSHIELD_RAG_ENABLED` | off | Leave off until the list above is done |
| `FACTSHIELD_RADAR_ENABLED` | off | Optional, recent fact-check headlines on the home page. Needs the flag above |
| `FACTSHIELD_RAG_DATA` | `app/data/rag` | A folder on a persistent disk |
| `FACTSHIELD_OLLAMA_URL` | `http://127.0.0.1:11434` | Address of the embedding server, if any |
| `FACTSHIELD_EMBEDDING_MODEL` | `qwen3-embedding:0.6b` | Optional |
| `FACTSHIELD_ADMIN_KEY` | none, admin pages closed | A random value of at least 16 characters |
| `FACTSHIELD_ALLOWED_ORIGINS` | `*` | The frontend address, comma-separated if there are several |
| `FACTSHIELD_PROXY_HOPS` | `0` | Number of proxies in front of the server |

Behind a proxy, `FACTSHIELD_PROXY_HOPS=0` makes all visitors look like one, so they share one request
limit. A number that is too high lets visitors invent an address. Check it on the real host.

Frontend: `VITE_API_BASE_URL`, the backend address, is read when the frontend is built.

## Measurements

Apple Silicon Mac, Python 3.13, 26 December 2026. A small cloud server will be slower.

| | Result |
|---|---|
| Backend memory, idle, Phase 2 off / on | 252 MB / 254 MB |
| Peak memory after indexing 25 passages with ChromaDB | 290 MB |
| Ollama with Qwen3 0.6B | About 1.2 GB, separate from the backend |
| Indexing 25 passages | 8 s (0.32 s each); earlier run about 20 s |
| Opening a saved index and searching it | 0.03 s |
| Search | 38 ms median, 52 ms maximum |
| Live search and reading one article | About 8 to 9 s per claim, without Gemini |
| 200 small requests, 20 at a time | 3 ms median, 19 ms at the 95th percentile |
| Frontend | 262 kB main file (88 kB compressed); charts load separately, 404 kB |

Not measured: Gemini response time in Phase 2, memory with several live investigations at once, and
anything on Render. At most two investigations run at the same time.

## Hosting

| Need | Situation |
|---|---|
| Memory | 512 MB should hold the backend with keyword search. It cannot hold Ollama with Qwen3 |
| Embeddings | Need a second server with roughly 2 GB, or a hosted service (new code and approval). Without them search is keyword-only: a claim is then matched poorly with articles in another language |
| Storage | `evidence.db`, `cases.db` and the ChromaDB folder need a persistent disk. Without one they are lost at every restart. The older `app/data/*.json` history has the same problem |
| Several servers | Not supported. SQLite, request limits and publisher pauses are per process. This needs a managed database and a shared limit store |
| Vector database | Not needed for small use. Only 25 passages were tested, so larger sizes need a measurement |
| Request time | One request does the whole investigation: up to 45 s for articles plus search and Gemini. Hosts with short limits will cut it off. Background jobs are not implemented |
| Publisher access | Cloud addresses are blocked more often than home connections. This has not been tested |

Deploy the backend and the frontend together: the new frontend sends a workspace key, and the old one
cannot open the admin pages any more.

## Data

- `cases.db` is new: investigations, questions and shared links. Its tables are created at first use.
  No existing database is changed, so there is no migration. To go back, switch the flag off; the file can stay.
- Investigations are kept for 90 days and 200 per workspace, shared links for 30 days, article text for 30 days.
- New history and verification records have an extra `owner` field. Older code ignores it.

## Security

There are no accounts. Each browser creates a random 256-bit key, and the server stores only its hash.
Another workspace's records behave as if they did not exist. Losing the browser data loses access, and
anyone who has the key has access.

In place and tested: private and reserved addresses refused at every redirect, robots.txt respected,
page and request size limits, request limits per client and in total, closed admin pages without a key,
hashed and expiring share links, article text treated as data in prompts, and no claims in the logs.

Still open:

- **Frontend packages.** `npm audit --omit=dev` reports 4 vulnerable packages (3 high, 1 moderate): axios,
  follow-redirects, react-router and react-router-dom. `npm audit fix` updates the first two. React
  Router needs a major upgrade. With the development tools included there are 19 (4 critical). Python packages have not been audited.
- **Old history.** Records made before workspaces existed, or by a client without a key, are visible
  to everyone and anyone can delete them. Remove them before a public launch if they are private.
- **Prompt injection** in an article cannot invent a quote or a link, but it could influence which
  sentences Gemini picks or how it labels them.
- **Request limits** restart with the server and do not stop an attack from many addresses.

## Run it locally

Backend, from `frontend/backend`:

```bash
venv/bin/pip install -r requirements.txt        # requirements-rag.txt adds semantic search
export GEMINI_API_KEY=...                       # never commit it
export FACTSHIELD_RAG_ENABLED=true
venv/bin/python -m uvicorn app.main:app --reload --port 8000
```

For semantic search also start Ollama and run `ollama pull qwen3-embedding:0.6b`.

Frontend, from `frontend`: `npm install`, then `npm run dev`, then open http://localhost:5173.

Tests: `venv/bin/python -m unittest tests/test_*.py` from `frontend/backend`, and `npx vitest run`
from `frontend`. They need no key and no network. Some preprocessing tests also need
the candidate model weights and `Fake.csv`, which are kept out of Git, so those tests fail in a fresh copy.
