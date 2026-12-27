# API overview

With the server running, `/docs` shows every field. This page lists what the routes are for.

**Identity.** The browser sends its workspace key in `X-Workspace-Key`. After signing in it sends the word `session` there,
and the session itself is in an HttpOnly cookie that only the pages in `FACTSHIELD_ALLOWED_ORIGINS` can use. Records of another
workspace answer 404. Admin routes need the admin key in `X-Admin-Key` and are closed if the server has none.

**Status codes.** 401 no or unknown key, 403 admin only, 404 not found, 413 request too large, 422 wrong input, 429 too many
requests (with `Retry-After`), 503 an outside service or the database cannot be reached.

| Route | Purpose |
|---|---|
| `GET /health`, `GET /features` | State of the server, and what is switched on |
| `POST /auth/register`, `/auth/login`, `/auth/logout`, `/auth/password`, `/auth/delete`; `GET /auth/session` | Optional accounts. The session is set as a cookie and is not in any reply |
| `GET`, `POST /auth/email`, `POST /auth/email/confirm`, `/auth/email/remove` | Address for a forgotten password. It counts only after its link was opened |
| `POST /auth/forgot`, `/auth/reset` | Ask for a link (202 for every name), and set a new password with it. 503 without a mail server |
| `GET`, `PUT /auth/me` | Older profile route, not connected to accounts |
| `POST /predict`, `/predict/url` | Writing style only. Never a verdict |
| `POST /summarize` | Summary by Gemini |
| `POST /evidence/investigate`, `/fact-check` | Older checks with headlines only |
| `POST /verify` | Check one claim: `{"claim": "…"}`, at most 2000 characters. See below |
| `GET /verify/history` | Earlier checks. Entries from before 27 December 2026 say "Needs Review", because nothing was checked then |
| `GET /history`, `GET`/`DELETE /history/{id}`, `GET /dashboard/stats`, `/dashboard/charts` | Older history |
| `GET /admin/stats`, `/admin/users`, `/admin/activity` | Admin |

The routes below exist only with `FACTSHIELD_RAG_ENABLED=true` and start with `/evidence/v2`.

| Route | Purpose |
|---|---|
| `POST /jobs`, `GET /jobs/{id}` | Start an investigation in the background and ask for its result |
| `POST /investigate` | The same in one long request |
| `GET /investigations`, `GET`/`DELETE /investigations/{id}`, `GET …/report` | Saved investigations and their Markdown report |
| `GET …/evidence?query=`, `GET`/`POST …/messages` | Passages for a question, and follow-up questions |
| `POST /comparisons`, `GET /comparisons/{id}`, `GET …/report` | Compare two articles |
| `POST`/`DELETE …/share`, `GET /shared/{token}`, `GET /shared/comparisons/{token}` | Links that expire after 30 days |
| `POST /articles`, `GET /articles/{id}`, `POST /search`, `GET /radar` | Read one article, search passages, recent fact-checks |

## POST /verify

It uses full articles if `FACTSHIELD_RAG_ENABLED` is on, and headlines with snippets if not; `evidence_scope` says which. The reply holds
`result` (SUPPORTED, REFUTED, MISLEADING or UNVERIFIED) with an `explanation`, and for each part of the claim its own `result`,
`limitations`, `conflicting_evidence` and `evidence`. Each piece of evidence has the exact `quote`, its `stance`, `publisher`, `title`,
`url` and `publication_date` (null if unknown). Code writes the explanation and looks up every quote. A result other than UNVERIFIED without such a
quote is not possible. If Gemini or the server cannot answer, the reply is 502 or 503 and not UNVERIFIED, and nothing is recorded.
If only the news search is down, the result is UNVERIFIED and `search_status` says SEARCH_UNAVAILABLE. A claim is never sent to Gemini twice.

## Fields that are easy to misread

- `verdict` is `null` if nothing could be judged, for example if Gemini was unavailable. That is not UNVERIFIED.
- `evidence[].stance` is `context` for a sentence that settles nothing. This includes every sentence in another language than the claim.
- `publisher_check.full_articles` names the separate publishers whose full article is behind the verdict. `headline_only` names
  sources that are not counted. `passed` is true from `required` (3) publishers on. `ownership` is always `NOT_VERIFIED`: two names or two sites can
  belong to one company, and nothing here checks that. Reports saved by an older version lack the field.
- `publication_date` is `null` if the page and the feed state none. `date_from` says which of them it comes from.
