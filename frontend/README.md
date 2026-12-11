# NIGHT WATCH Dashboard

Standalone React + Vite frontend for the Night Watch API. The backend remains a separate service.

## Run locally

```bash
npm install
npm run dev
```

Set `VITE_API_BASE_URL` in a local `.env` file to override the deployed API URL. The default is `https://night-watch-ftft.onrender.com`.

## Production build

```bash
npm run build
npm run preview
```

Deploy the `dist/` output to Vercel or another static host. Configure `VITE_API_BASE_URL` as a build-time environment variable if the API URL changes.

The dashboard calls `GET /health` and `POST /decide` directly from the browser. The backend must allow the deployed frontend origin through CORS. Browser CORS restrictions are not bypassed by this frontend. The backend currently provides no aggregate history endpoint, so dashboard analytics are limited to API responses received in the current browser session; clearly marked demo figures are illustrative only.