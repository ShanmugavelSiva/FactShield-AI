# Deployment readiness

Assessed on 27 December 2026, branch `phase-2-hybrid-rag`. Nothing described here has been deployed.

**Phase 2 is not ready for production.** What is missing, and what each point needs:

| Point | Status | Needs |
|---|---|---|
| Live check of the latest fixes | LIVE VALIDATION PENDING | Approved for one run of at most 6 Gemini requests. `GEMINI_API_KEY` must be set in the terminal that starts it |
| PostgreSQL or persistent disk | BLOCKED BY EXTERNAL PROVIDER | A database that you create. The code is tested with a local PostgreSQL 16, never with a hosted one |
| Embedding server | BLOCKED BY EXTERNAL PROVIDER | A server that you choose, or the decision to use keyword search only. The client for it is built and tested with a fake server |
| Session cookie that scripts cannot read | Built and tested on this computer over https. LIVE VALIDATION PENDING | A deployment. No domain is needed, see Vercel without a domain |
| Password recovery | Built and tested with a mail server on this computer. BLOCKED BY EXTERNAL PROVIDER | A mail server and its settings |
| Several server processes | BLOCKED BY USER DECISION | Shared request limits, such as Redis. One process is enforced until then |
| Security headers on Vercel | LIVE VALIDATION PENDING | A deployment. The headers are in `vercel.json` and in the built page |
| Tamil wording | BLOCKED BY HUMAN REVIEW | A fluent reader. The open points are in [TAMIL_REVIEW.md](TAMIL_REVIEW.md) |
| Three publishers in full | Imported on 27 December 2026: NASA, Universe Today, The Conversation. LIVE VALIDATION PENDING | The live run above |

### Steps, in order

1. **Database.** Create a PostgreSQL 14 or newer database at a host of your choice. Set `DATABASE_URL` to its address with
   `?sslmode=require` at the end. Start the server once, open `/health` (200), create a test account, restart the
   server and sign in again. Make a backup and restore it into an empty database once, see Backup and recovery.
   A persistent disk with `FACTSHIELD_RAG_DATA` also works. With `FACTSHIELD_PRODUCTION=true` the older JSON history is kept there too.
2. **Embeddings.** See Embedding server, or leave `FACTSHIELD_OLLAMA_URL` empty for keyword search only.
3. **Settings.** Set the variables marked "production" below and `FACTSHIELD_PRODUCTION=true`. Then run
   `python -m app.settings_check` on the server. It must end without errors.
4. **One address.** The browser keeps the sign-in cookie only if the pages and the API share a site. Without a domain of your own, use the
   proxy described in "Vercel without a domain". With one, `www.example.org` and `api.example.org` also work. Calling an `onrender.com` address directly
   from a `vercel.app` page does not. Sign in once, and look in the browser's developer tools for `__Host-factshield_session` with HttpOnly, Secure and Strict.
5. **Frontend.** Set `VITE_API_BASE_URL` to `/api` (proxy) or to the https address of the backend, and build. On Vercel the build stops if the
   settings cannot work. After the first deployment run `curl -sI https://your-page/` and look for `Content-Security-Policy`, `Strict-Transport-Security`,
   `X-Frame-Options` and `X-Content-Type-Options`. Then use the site once with the browser console open.
6. **Proxies.** Send one request with an invented `X-Forwarded-For` and check that the request limit still counts your real address.
7. **Tamil.** Give [TAMIL_REVIEW.md](TAMIL_REVIEW.md) to a fluent reader.
8. **Password recovery.** Set the `FACTSHIELD_SMTP_…` variables, add your own address to a test account and reset its password once.
   Check that the message is not in the spam folder: the domain needs SPF and DKIM records from the mail provider.

## Vercel without a domain

```text
browser ── https://<project>.vercel.app ──┬── pages, from Vercel
                                          └── /api/… ── api/proxy.js on Vercel ── https ── backend on Render ── PostgreSQL
```

The backend itself cannot run on Vercel. It needs one process that stays alive: background investigations, request limits and publisher pauses
live in it, while Vercel starts and stops copies of a function as it likes. So Vercel serves the pages and a small function, `frontend/api/proxy.js`, that passes
`/api/…` on. To the browser everything is one address, so the cookie stays `HttpOnly; Secure; SameSite=Strict`, no CORS is needed, and nothing was relaxed.

- The function sends only the headers the app uses, and of the cookies only the app's own. It follows no redirect and stops after 110 seconds.
- `FACTSHIELD_PROXY_SECRET` is known to Vercel and the backend. The backend refuses everyone else with 403, except for `/health`. So nobody can go around
  the website and invent a new address for each request to escape the limits.
- `vercel.app` is on the public suffix list, so another `vercel.app` project is another site and gets no cookie.

Tested on this computer in Chrome with the real function, https, production settings and PostgreSQL 16. **Not tested on Vercel or Render.**

### Providers

Prices and limits as their pages stated them on 27 December 2026. Check them again before signing up. Nothing was bought or created.

| For | Choice | Free plan | Why, and what to know |
|---|---|---|---|
| Backend | [Render](https://render.com/docs/free) | 512 MB, 0.1 CPU, 750 hours a month | Sleeps after 15 minutes without a request and needs about a minute to wake. Blocks SMTP. Render itself says not to use it for production. $7 a month stays awake |
| Database | [Neon](https://neon.com/docs/introduction/plans) | 1 GB for each project, 100 CU-hours a month | Region Singapore, near the backend. Goes back up to 6 hours in time. Sleeps after 5 minutes, and the app opens the connection again. Later pay per use: $0.35 per GB and month, $0.106 per CU-hour |
| E-mail | [Brevo](https://developers.brevo.com/reference/sendtransacemail) | 300 messages a day | Sends over https, which Render allows. Accepts one confirmed sender address without a domain, and then sends from `@brevosend.com` instead, so messages may land in spam |
| Embeddings | None at first: keyword search. Later [Cloudflare Workers AI](https://developers.cloudflare.com/workers-ai/models/qwen3-embedding-0.6b/) | 10,000 neurons a day, about 9 million tokens | It hosts the same Qwen3 0.6B model and states that it keeps no inputs. Never tried with this app |

Not chosen: Supabase (500 MB, no backups on the free plan, pauses after a week), Aiven (limits of the free plan not checked), Render PostgreSQL (deleted after 30 days);
Resend (needs a domain), MailerSend (asks for card details), SendGrid (one sender works, free plan not checked); Fly.io (needs a card), Railway (free plan has $5 of use a month and may sleep), Hugging Face (Docker needs a paid plan).

### Setup

The service `factshield-ai-s5pk` on Render serves the current website with the old code. **Leave it alone** and create a second one.

1. **Neon.** Create a project, region AWS Singapore, PostgreSQL 16 or newer. Copy the *direct* address, not the pooled one: the app keeps one connection. It must end with `?sslmode=require`.
2. **Brevo.** Create an account, confirm your sender address under Senders, and create an API key.
3. **Render.** The branch must be on GitHub. New, Blueprint, choose the repository, the branch and the file `frontend/backend/render.yaml`. Enter the values it asks for:
   `DATABASE_URL`, `GEMINI_API_KEY`, `FACTSHIELD_BREVO_API_KEY`, `FACTSHIELD_MAIL_FROM`, and for both `FACTSHIELD_ALLOWED_ORIGINS` and `FACTSHIELD_PAGE_URL` the
   address of the Preview, such as `https://<project>-git-<branch>-<account>.vercel.app`. The admin key and the proxy secret are created by Render. Leave `FACTSHIELD_OLLAMA_URL` out.
4. **Vercel**, project settings, Environment Variables, for *Preview* only: `VITE_API_BASE_URL` = `/api`, `FACTSHIELD_BACKEND_URL` = the new Render address,
   `FACTSHIELD_PROXY_SECRET` = the value from Render, marked as sensitive.
5. **Deploy a Preview** from the folder `frontend`: `npx vercel login`, `npx vercel link`, `npx vercel`. `.vercelignore` keeps the backend and its data out of the upload.
   Never use `--prod` here. Deployments of this branch through Git stay off in `vercel.json`.
6. **Check** `https://<preview>/api/health` (200 and `postgresql`), `https://<render>/features` (403), sign in, reload, reset the password, run one Quick check.
   A new project asks for a Vercel login on Previews. That is fine for testing.

After the backend has slept, the first request can take a minute. The page then says that it took too long, and a second try works.

For Cloudflare later: `FACTSHIELD_OLLAMA_URL=https://api.cloudflare.com/client/v4/accounts/<account id>/ai`, `FACTSHIELD_EMBEDDING_API=openai`,
`FACTSHIELD_EMBEDDING_MODEL=@cf/qwen/qwen3-embedding-0.6b`, `FACTSHIELD_EMBEDDING_DIMENSIONS=1024`, and an API token in `FACTSHIELD_OLLAMA_TOKEN`. Until then every report says that only keywords were searched.

## Settings

Backend:

| Variable | Default | Production |
|---|---|---|
| `FACTSHIELD_PRODUCTION` | off | `true`. The server then refuses to start with unsafe settings, see below |
| `GEMINI_API_KEY` | none | Required for verdicts, questions, comparisons and summaries |
| `GEMINI_MODEL`, `GEMINI_FACTCHECK_MODEL` | `gemini-3.5-flash-lite` | Optional |
| `FACTSHIELD_GEMINI_TIMEOUT` | `25` | Optional, seconds for each whole Gemini request, from 10 to 300. A proxy set with `HTTPS_PROXY` is not used for Gemini |
| `DATABASE_URL` | none, local files | `postgresql://…` for user data, see Database |
| `FACTSHIELD_MODEL_VERSION` | `production` | Optional, selects the style classifier |
| `FACTSHIELD_RAG_ENABLED` | off | Leave off until the list above is done |
| `FACTSHIELD_RADAR_ENABLED` | off | Optional, recent fact-check headlines on the home page. Needs the flag above |
| `FACTSHIELD_RAG_DATA` | `app/data/rag` | A folder on a persistent disk. With `DATABASE_URL` it holds only a cache |
| `FACTSHIELD_OLLAMA_URL` | `http://127.0.0.1:11434` | Address of the embedding server, if any |
| `FACTSHIELD_OLLAMA_TOKEN` | none | Sent as a bearer token to an embedding server on another computer, only over https |
| `FACTSHIELD_EMBEDDING_MODEL` | `qwen3-embedding:0.6b` | Optional |
| `FACTSHIELD_EMBEDDING_API` | `ollama` | `openai` for a server that answers `POST /v1/embeddings` |
| `FACTSHIELD_EMBEDDING_DIMENSIONS` | none, taken from the first answer | Optional, for example `1024`. Vectors of another size are refused |
| `FACTSHIELD_BREVO_API_KEY` | none | E-mail over https with Brevo. Not together with `FACTSHIELD_SMTP_HOST` |
| `FACTSHIELD_SMTP_HOST`, `FACTSHIELD_SMTP_PORT` | none, `587` | Mail server for forgotten passwords. 465 uses TLS from the start, every other port must offer STARTTLS |
| `FACTSHIELD_SMTP_USER`, `FACTSHIELD_SMTP_PASSWORD` | none | Its login |
| `FACTSHIELD_MAIL_FROM` | none | The address that messages come from |
| `FACTSHIELD_PAGE_URL` | none | Address of the website, for the links in messages |
| `FACTSHIELD_RERANKER_DIR` | none, no reranking | Optional, see Reranking |
| `FACTSHIELD_ADMIN_KEY` | none, admin pages closed, old history visible to everyone | A random value of at least 16 characters |
| `FACTSHIELD_ALLOWED_ORIGINS` | every page, but accounts only from `localhost` | The frontend address, comma-separated if there are several. Only these pages can use accounts |
| `FACTSHIELD_PROXY_HOPS` | `0` | Number of proxies in front of the server. Not used with the secret below |
| `FACTSHIELD_PROXY_SECRET` | none | At least 32 random characters, the same as in the Vercel project. The backend then answers only the website's proxy |

`venv/bin/python -m app.settings_check` lists which settings exist, never their values. With `--production` it checks them for a
public server. With `FACTSHIELD_PRODUCTION=true` the same errors stop the start: page addresses missing, `*` or without https; an admin
key below 16 characters; neither a database nor a writable data folder; incomplete mail settings; an embedding server without https; more than one process.
Missing keys and similar points are warnings. Nothing is contacted, so passing it does not show that a service works.
Without the variable nothing changes, so an existing server is protected only after you set it.

Behind a proxy, `FACTSHIELD_PROXY_HOPS=0` makes all visitors look like one, so they share one request
limit. A number that is too high lets visitors invent an address. Check it on the real host.

Frontend: `VITE_API_BASE_URL`, the backend address or `/api`, is read when the frontend is built. With `/api` also `FACTSHIELD_BACKEND_URL` and `FACTSHIELD_PROXY_SECRET`,
which only the build check and the proxy read. They are never part of the pages.

Commands for a host:

| | Command |
|---|---|
| Backend build, in `frontend/backend` | `pip install -r requirements.txt -r requirements-postgres.txt` |
| Backend start | `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`. With Phase 2 on, the server refuses to start with more, also if the host sets `WEB_CONCURRENCY` |
| Health check | `GET /health`: 200, or 503 if the database cannot be reached |
| Frontend build, in `frontend` | `npm ci && npm run build`, then serve `dist` with every path answered by `index.html` |

## Database

Without `DATABASE_URL`, user data is in local files: `cases.db`, `accounts.db` and the JSON history. With it,
accounts, sessions, recovery addresses, investigations, conversations, comparisons, shared links and the history are in
PostgreSQL, and those files are not used.

- Tables are created at the first start. Later changes are added to `MIGRATIONS` in `app/database.py` and
  applied once, also if two servers start together.
- If the database cannot be reached at the start, the server does not start. If it is lost later, requests
  get status 503 and the connection is opened again. A failed write is reported, never repeated in secret.
- Article text and vectors stay in local files, because they can be fetched again. If they are lost, saved
  reports, quotes and conversations remain, but follow-up questions can use only the quotes that were saved.
- To move local data, stop the server and run this with `DATABASE_URL` set. The local files are only read,
  and the database must be empty:

```bash
venv/bin/python -m app.import_data           # shows what would be copied
venv/bin/python -m app.import_data --copy
```

- Running background jobs are not copied. Wait until they have ended.

### Backup and recovery

Nothing here makes backups by itself. Both ways below were tested by restoring a copy and comparing it.

```bash
# PostgreSQL. Many hosts also make their own backups: check how long they are kept.
pg_dump --format=custom --file=factshield.dump "$DATABASE_URL"
pg_restore --no-owner --dbname="$NEW_EMPTY_DATABASE_URL" factshield.dump

# Local files. This is safe while the server runs. The JSON history can simply be copied.
sqlite3 app/data/rag/cases.db ".backup 'cases-backup.db'"
sqlite3 app/data/rag/accounts.db ".backup 'accounts-backup.db'"
```

To recover, restore into a new empty database, point `DATABASE_URL` to it, start the server and check
`/health`. Keep the old database until the new one has been checked. A backup contains what visitors
submitted, so protect it like the database.

## Background investigations

The page starts an investigation with `POST /evidence/v2/jobs`, gets a reply at once and then asks
`GET /evidence/v2/jobs/{id}` every two seconds. The older `POST /evidence/v2/investigate` still works, but keeps
one request open until the end.

- Jobs are rows in the same database as the investigations. A result and the end of its job are saved together.
- A worker reports every 15 seconds. If a server stops, its job is started again after at most a minute, by the
  next server. This happens only once: after a second interruption the job is reported as failed.
- A Gemini request is recorded in the database before it is sent, and its answer when it arrives. A job that is
  started again uses the saved answers and does not send those requests again. If the server stopped while Gemini
  was being asked, or if the search now finds other articles, the job is reported as failed and the visitor can
  start it again. Failed Gemini requests are never repeated. The news searches are repeated.
- This cannot be exactly once: a request recorded just before a crash may never have been sent. It counts as sent.
- `POST /evidence/v2/investigate`, questions and comparisons keep no such record. They are never repeated by the
  server, but a visitor who sends one again after a crash uses a new request.
- Two investigations run at the same time, 3 may be open for each visitor and 30 in total.
- The submitted text and the saved answers are deleted from the job when it ends, and the job itself after a day.
- With local files on a host without a disk, jobs are lost at a restart like everything else.
- A host that puts an idle server to sleep also stops its jobs. They go on when it wakes up.
- Comparisons still run inside one request: two articles and one Gemini request.

## Measurements

Apple Silicon Mac, Python 3.13, 26 December 2026. A small cloud server will be slower.

| | Result |
|---|---|
| Backend memory, idle, Phase 2 off / on | 252 MB / 254 MB |
| Peak memory after indexing 25 passages, built-in index / ChromaDB | 229 MB / 290 MB |
| Built-in index with 20,000 synthetic passages | 0.4 ms to search 6 articles, 46 ms to search everything |
| Ollama with Qwen3 0.6B | About 1.2 GB, separate from the backend |
| Indexing 25 passages | 8 to 9 s (about 0.35 s each); earlier run about 20 s |
| Opening a saved index and searching it | 0.03 s |
| Search | 38 ms median, 55 ms maximum |
| Optional cross-encoder | 0.7 s for each claim, about 175 MB more memory once prepared, see Reranking |
| Six investigations at once, with faked news and Gemini | Two served, four refused with status 503, 216 MB of memory |
| Live search and reading one article | About 8 to 9 s per claim, without Gemini |
| Saving / opening / listing 150 investigations, SQLite | 0.3 / 0.01 / 0.1 ms median |
| The same with PostgreSQL on the same computer | 0.2 / 0.05 / 0.2 ms median. A hosted one adds its network delay |
| 200 small requests, 20 at a time | 3 ms median, 19 ms at the 95th percentile |
| Frontend | 302 kB main file (101 kB compressed); charts load separately, 406 kB |

Not measured: memory with several live investigations at once, and anything on Render. At most two investigations run at the same time.

## Hosting

| Need | Situation |
|---|---|
| Memory | 512 MB should hold the backend with keyword search. It cannot hold Ollama with Qwen3 |
| Embeddings | **Blocked: needs a server that you choose.** See Embedding server. Without it search is keyword-only: a claim is then matched poorly with articles in another language |
| Storage | User data needs `DATABASE_URL` or a persistent disk, otherwise it is lost at every restart. `evidence.db` and the vectors are a cache |
| Several servers or processes | Not supported and refused at the start, also with PostgreSQL: request limits, publisher pauses and a copy of the older history are kept in each process |
| Vector database | Not needed. The built-in index was fast with 20,000 synthetic passages. Search quality was measured on 25 passages only |
| Request time | Investigations run in the background, so short limits do not matter for them. A comparison can take about a minute |
| Publisher access | Cloud addresses are blocked more often than home connections. This has not been tested |

Deploy the backend and the frontend together: the new frontend sends a workspace key, and the old one
cannot open the admin pages any more.

## Embedding server

The search needs Ollama with `qwen3-embedding:0.6b` at an address the backend can reach. To use one:

1. Rent a server with at least 2 GB of memory. The price depends on the host, so compare before choosing.
2. Run Ollama there with the same model. Ollama has no login of its own, so put a proxy in front of it that
   requires https and a bearer token.
3. Set `FACTSHIELD_OLLAMA_URL` to its https address and `FACTSHIELD_OLLAMA_TOKEN` to the token.

The token is refused over plain http, except on the same computer. Answers from another model or with vectors
of another size are refused, and each model has its own index. A request that ends with 502, 503, 504 or a lost connection is sent once
more, a timeout is not. Redirects are not followed. While the server is down, the search goes on with keywords and the report says so.
Passages that were missed are embedded later. With `FACTSHIELD_EMBEDDING_API=openai` the same Qwen3 model can run on a server
with that interface, such as vLLM. Neither way was tried with a real remote server. Reports about
public articles and the visitors' claims are sent to this server, so its operator can read them.

## Reranking

An optional cross-encoder orders passages more accurately. It is off by default. To try it:

```bash
venv/bin/python -m pip install -r requirements-rerank.txt
mkdir -p ~/factshield-reranker && cd ~/factshield-reranker
base=https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/resolve/main
curl -L -o model.onnx $base/onnx/model_qint8_arm64.onnx   # on Intel or AMD: model_quint8_avx2.onnx
curl -L -o tokenizer.json $base/tokenizer.json
cd - && venv/bin/python -m app.rag.lean_reranker ~/factshield-reranker   # once, needs little memory afterwards
export FACTSHIELD_RERANKER_DIR=~/factshield-reranker
```

That downloads 136 MB. The last command but one writes four `lean-*` files (123 MB). The server needs only those, so
the two downloaded files can stay on the computer where they were prepared.

| Whole backend, peak memory | Built-in index | ChromaDB |
|---|---|---|
| Without reranking | 274 MB | 312 MB |
| Prepared files | 449 MB | 490 MB |
| Files as downloaded | not measured | 1,007 MB |

The scores are the same: 180 of 180 question and passage pairs were identical. The model's word table (96 MB) is read
from the disk row by row, and the tokenizer library (385 MB) is replaced by a short search in Python.

Measured on an Apple Silicon Mac with one search at a time. The margin below 512 MB is small, so watch the memory
of a real server before relying on it. A slow processor needs much longer than the 0.7 s for each claim measured here. Only the
arm64 file was tested. If the model cannot be loaded, the search goes on without it.

## Data

- `cases.db` (investigations, questions, shared links) and `accounts.db` (accounts, sessions, recovery addresses) are new.
  Their tables are created at first use. No existing database is changed. To go back, switch the flag off; the files can stay.
- The JSON history is saved by swapping in a complete new file. A damaged file is kept as `*.damaged-*.json`.
- Investigations are kept for 90 days and 200 per workspace, shared links for 30 days, article text for 30 days.
- New history and verification records have an extra `owner` field. Older code ignores it.

## Security

Each browser creates a random 256-bit key, and the server stores only its hash. Another workspace's records
behave as if they did not exist. Without an account, losing the browser data loses access, and anyone who
has the key has access.

An account is optional. It takes over the workspace, and the old key then stops working. Passwords are stored
as salted scrypt hashes and sessions as SHA-256 hashes. Sessions last 30 days and end when the password
changes. Password attempts are limited to 20 an hour for each account.

**The session is in a cookie that scripts cannot read:** `__Host-factshield_session` with `HttpOnly; Secure; SameSite=Strict`. Only a
browser on the same computer gets it without Secure. The cookie alone opens nothing. A request must also carry the header
`X-Workspace-Key: session`, which another site cannot add without permission, and an `Origin` that is in `FACTSHIELD_ALLOWED_ORIGINS`.
A session ends after 30 days and is not extended. Browsers that signed in with an earlier version must sign in once more; the
accounts stay as they are. If the server cannot be reached while signing out, the page signs out and tells the server on the next visit.

**A forgotten password** can be reset if the mail settings exist and the visitor confirmed an address on the account page. Links
hold 256 random bits, are stored only as a hash, work once, and end after 30 minutes (24 hours for confirming an address), after any
password change and after a change of the address. The token stands after `#`, so it reaches no server log. A reset ends every
session. The reply to `/auth/forgot` is the same for every name, and 3 requests an hour are allowed for each. Without an address nobody can
reset the password, and the page says so.

In place and tested: private and reserved addresses refused at every redirect, robots.txt respected,
page and request size limits, request limits per client and in total, closed admin pages without a key,
session cookie, hashed and expiring share links for investigations and comparisons, a Content-Security-Policy, article text treated as data in prompts, and no claims in the logs.

The policy is written into the page when the frontend is built and names the backend from `VITE_API_BASE_URL`, so
**a wrong or missing address blocks every request**. Check it after the first deployment. `vercel.json` adds the headers
that cannot be in a page, such as Strict-Transport-Security for one year. Styles inside the page must stay allowed, because two libraries need them.

On 26 December 2026 `npm audit` reported no known vulnerability, including the test and build tools, and neither did
`pip-audit` for the packages of `requirements.txt`. Building needs Node 20.19, 22.12, 24 or newer.

Still open:

- **Old history.** Records made before workspaces existed, or by a client without a key, are visible to
  everyone until `FACTSHIELD_ADMIN_KEY` is set. After that only the admin sees them or can delete them.
- **Prompt injection** in an article cannot invent a quote or a link, but it could influence which
  sentences Gemini picks or how it labels them. Submissions and headlines are quoted in every prompt, so they
  cannot add a section or a result of their own. The checks with headlines only (`/fact-check`, `/verify`
  without full articles and `/evidence/investigate`) follow the same rules: Gemini only names quotes, and code looks them up, decides and writes the explanation. Dates from a feed are read as dates and written anew, so they cannot carry any other text. A sentence that shares no word with the claim, or that gives
  the reader an order, decides nothing in an investigation. None of this makes the model itself immune.
- **Request limits** restart with the server and do not stop an attack from many addresses.

## Articles for the three-publisher check

The app counts three confirming publishers only if each article was read in full. Three articles about the launch of Artemis II were imported on
27 December 2026. Their pages allow it, robots.txt too, and no text repeats another. Photo captions were left out:

| Publisher | Date | Licence | Owner, as the site says |
|---|---|---|---|
| [NASA](https://www.nasa.gov/news-release/nasas-golden-age-historic-2026-from-moon-to-mars/) | 22 December 2026 | US government work | US government agency |
| [Universe Today](https://www.universetoday.com/articles/the-artemis-generation-begins-artemis-ii-launches-for-the-moon) | 2 April 2026 | CC BY 4.0 | Fraser Cain |
| [The Conversation](https://theconversation.com/the-unseen-challenges-of-life-on-the-moon-273370) | 1 April 2026 | CC BY-ND | Not-for-profit group |

They are three separate publishers, but not three separate witnesses: NASA launched the mission, and the others rely on it. The texts are only on this computer.

To save other articles yourself, if you may use them:

1. Open each article in a browser. Save the page as `.html`, or copy the whole text into a UTF-8 `.txt` file.
2. Next to the files write a list, `list.json`:

```json
{"articles": [{
  "url": "https://www.example.org/news/bridge", "publisher": "Example News", "title": "Bridge opens",
  "publication_date": "2026-12-01", "file": "example.html", "complete": true
}]}
```

3. Set `complete` to `true` only after comparing the file with the page. Leave out a date that you do not know.
4. Check, then save:

```bash
venv/bin/python evaluation/import_articles.py path/to/list.json          # writes nothing
venv/bin/python evaluation/import_articles.py path/to/list.json --save
```

It opens no address and asks no AI. It keeps publisher, address, date, full text and a SHA-256 hash, refuses a page that belongs to
another site, and does not count headlines, unconfirmed files, copies, editions or a second page of one site. `--save` writes a new folder in
`app/data/rag/article_imports`, which Git ignores, and never changes saved articles or evaluations. For a text file the publisher and the address
are only what you wrote. READY means that three separate publishers are there. Whether they support a claim is not
known until a live run, which needs its own approval and a scenario for these articles in `live_validate.py`.

## Run it locally

Backend, from `frontend/backend`:

```bash
venv/bin/python -m pip install -r requirements.txt        # requirements-rag.txt adds ChromaDB, optional
cp -n .env.example .env && chmod 600 .env       # then fill it in with an editor. Git ignores .env
venv/bin/python -m uvicorn app.main:app --env-file .env --port 8000 --workers 1
```

The backend reads `.env` only with `--env-file`. A variable that is already set in the terminal wins over the file. After a change, restart the server.
Accounts, investigations, comparisons and questions exist only with `FACTSHIELD_RAG_ENABLED=true`; `/features` shows what is on. To check the file without showing any value:

```bash
venv/bin/python -m dotenv -f .env run --no-override -- venv/bin/python -m app.settings_check
```

With `DATABASE_URL` in the file, install `requirements-postgres.txt`. For Neon use the direct address, without `-pooler`. Tests need `requirements-dev.txt`. If your environment has another
name, such as `.venv313`, use that instead of `venv`.

For semantic search also start Ollama and run `ollama pull qwen3-embedding:0.6b`.

Frontend, from `frontend`: `npm install`, then `npm run dev`, then open http://localhost:5173.

Tests: `venv/bin/python -m unittest tests/test_*.py` from `frontend/backend`, and `npx vitest run`
from `frontend`. They need no key and no network, and ignore `DATABASE_URL`. The PostgreSQL tests are skipped unless
`requirements-postgres.txt` is installed and `FACTSHIELD_TEST_DATABASE_URL` names a server for tests. They
create their own databases there and delete them again. Some preprocessing tests also need
the candidate model weights and `Fake.csv`, which are kept out of Git, so those tests fail in a fresh copy.
