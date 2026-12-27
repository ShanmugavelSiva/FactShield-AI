# FactShield AI: frontend

React 18, Vite and Tailwind CSS. The font is part of the build, so pages load nothing from other sites.

```bash
npm install
npm run dev        # http://localhost:5173, expects the backend at VITE_API_BASE_URL (see .env.example)
npx vitest run     # tests, without a backend or a network
npm run build      # writes dist
```

On Vercel set `VITE_API_BASE_URL` to `/api`: `api/proxy.js` then passes requests on to the backend, so no domain is needed. The settings are in `backend/DEPLOYMENT.md`, under Vercel without a domain.
The https address of a backend on the same domain works too. Open the local page and a local backend under the
same name, both `localhost` or both `127.0.0.1`: otherwise the browser does not keep the sign-in cookie.

The backend is in `backend`. Its settings, database, hosting and local setup are described in
[backend/DEPLOYMENT.md](backend/DEPLOYMENT.md), and how evidence is found and judged in
[backend/app/rag/README.md](backend/app/rag/README.md).
