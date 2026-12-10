# Night Watch — Real-Time Banking Fraud-Rule Engine

Real-time, stateful HTTP service (`GET /health`, `POST /decide`) for the RUET CSE Fest 2K27 BYTE CITY AI Hackathon (**Night Watch**).

## Architecture
- **Stack**: Python 3.12, FastAPI, Pydantic v2, Uvicorn (single worker).
- **In-memory state**: All session state (balances, holds, freezes, confirmed fraud payees, event history, out-of-order buffer, response cache) is isolated per `session_id` in memory with a per-session `asyncio.Lock`.
- **Important**: Because state is in-memory, **run exactly ONE Uvicorn worker (`--workers 1`)** and **never use `--reload` in production**. Restarting the server loses active in-memory session state.

## Local Run
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

## Docker
```bash
docker build -t night-watch .
docker run --rm -p 8000:8000 -e PORT=8000 night-watch
```

## Persistent HTTPS Deployment Checklist
Deploy to a persistent container host with public HTTPS (e.g. Railway, Fly.io, Render paid/always-on instance, or a VPS behind Caddy/Nginx):
1. **Persistent process & no auto-sleep**: Ensure the service never sleeps during the 48-hour evaluation window (10 Dec 10:00 PM – 12 Dec 10:00 PM BST).
2. **Single worker**: Keep `--workers 1` (`Dockerfile` enforces this).
3. **Port binding**: Bind `0.0.0.0:${PORT:-8000}`.
4. **Memory**: At least 512 MB RAM recommended for concurrent sessions.
5. **No auto-redeploy**: Disable automatic redeploys / GitHub push triggers once submissions lock at 10:00 PM.

## Verification
```bash
pytest -v
python scripts/run_night0.py
```
