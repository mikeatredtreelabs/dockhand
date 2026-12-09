# web

The frontend: the 3PL operations console and the brand portal (`app/portal/`), and
later the marketing website. Next.js + React with TypeScript, styled with Tailwind CSS
(decisions 0019 and 0020); charts with Recharts (decision 0021). See `docs/product/operations-console.md`.

```bash
npm install        # exact versions from package-lock.json
npm run dev        # http://localhost:3000; needs the API on port 8000
npm run typecheck
npm run build
```

Requests to `/api/...` are passed through to FastAPI (`next.config.ts`, `API_URL`,
default `http://127.0.0.1:8000`), so the browser talks to one site only.
