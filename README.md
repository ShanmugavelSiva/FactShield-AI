# FactShield AI

An evidence-first news investigation platform for English and Tamil. It splits a text into claims, finds
news reports about each one, and shows the exact sentences that support or contradict it.

## Folders

| Folder | Contents |
|---|---|
| `frontend/` | The website: React, Vite, Tailwind CSS |
| `frontend/backend/` | The API: FastAPI, evidence search, style classifier |
| `ml_model/` | Training code for the style classifier. Kept out of Git, so a fresh copy does not have it |
| `backend/`, `database/` | An earlier version with MongoDB. Not used |

## Read more

- [Run it locally, settings and hosting](frontend/backend/DEPLOYMENT.md)
- [How the evidence pipeline works](frontend/backend/app/rag/README.md)
- [API overview](frontend/backend/API.md)

The files in `docs/` describe the earlier MongoDB version.

## Limits

Verdicts are AI-assisted and preliminary. Quotes are copied from the sources by code, but choosing and
interpreting them is automated. A source in another language than the claim is shown but settles nothing. The style classifier only looks at writing style. It does not know
whether something is true, and it never affects a verdict.

## License

MIT, for portfolio and educational use.
