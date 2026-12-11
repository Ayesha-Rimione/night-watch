# NIGHT WATCH — Real-Time Banking Fraud-Rule Engine

**Intelligent Banking Fraud Detection & Transaction Protection**

A real-time, stateful banking fraud-detection service built for the **RUET CSE Fest 2K27 – BYTE CITY AI Hackathon (BYTE CITY AI)**.

## 🚀 Live Deployment

| Component | URL |
|---|---|
| **Frontend Dashboard** | https://night-watch-1-n340.onrender.com/ |
| **Backend API** | https://night-watch-ftft.onrender.com/ |
| **API Documentation (Swagger)** | https://night-watch-ftft.onrender.com/docs |
| **Health Check** | https://night-watch-ftft.onrender.com/health |
| **OpenAPI Schema** | https://night-watch-ftft.onrender.com/openapi.json |

### Live Application

Visit the [NIGHT WATCH Dashboard](https://night-watch-1-n340.onrender.com/) to explore the frontend.

The frontend communicates with the deployed FastAPI backend to submit transaction events and receive fraud-detection decisions.

## Architecture

- **Stack:** Python 3.12, FastAPI, Pydantic v2, Uvicorn.
- **Frontend:** React, Vite, Tailwind CSS.
- **Backend:** REST API with `GET /health` and `POST /decide`.
- **Rule Engine:** Deterministic fraud-rule compilation and evaluation.
- **In-memory state:** Session balances, holds, freezes, confirmed fraud payees, event history, out-of-order buffers, and response caches.
- **Concurrency:** Per-session `asyncio.Lock` for isolated session processing.

### System Architecture

```text
        NIGHT WATCH FRONTEND
          React + Vite
                |
                | HTTPS API Requests
                v
        FASTAPI BACKEND
                |
        Request Validation
                |
        Session Management
                |
        Feature Calculation
                |
        Fraud Rule Engine
                |
        Decision Combination
                |
        Transaction Ledger
                |
                v
       APPROVE / HOLD / DECLINE
```

### Transaction Decisions

- **APPROVE:** Accept the transaction.
- **HOLD:** Reserve the transaction for further review.
- **DECLINE:** Reject the transaction.

## Important Deployment Notes

All session state is stored in memory and isolated by `session_id`.

- Run exactly **ONE Uvicorn worker** (`--workers 1`).
- Never use `--reload` in production.
- Restarting the backend loses active in-memory session state.
- Multiple backend instances must not be used with the current in-memory architecture.
- The Render free service may sleep or restart, so it is not guaranteed to remain continuously available during evaluation.

## Local Setup

### Requirements

- Python 3.12
- Node.js and npm (for frontend development)

### Backend

Install dependencies:

```bash
pip install -r requirements.txt
```

Run the backend:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Backend: `http://localhost:8000`

Swagger documentation: `http://localhost:8000/docs`

### Frontend

Navigate to the frontend directory:

```bash
cd frontend
npm install
```

Create a `.env` file:

```env
VITE_API_URL=http://localhost:8000
```

Start the development server:

```bash
npm run dev
```

## Docker

Build the Docker image:

```bash
docker build -t night-watch .
```

Run the container:

```bash
docker run --rm -p 8000:8000 -e PORT=8000 night-watch
```

## Verification

Run the test suite:

```bash
pytest -v
```

Run the Night 0 verification:

```bash
python scripts/run_night0.py
```

## Deployment

The project is deployed using Render:

- Frontend: Render Static Site.
- Backend: Render Web Service.
- Communication: HTTPS REST API.
- Backend health monitoring: `/health`.

## Project Information

**Project:** NIGHT WATCH  
**Category:** Banking Fraud Detection & Transaction Protection  
**Event:** RUET CSE Fest 2K27 – BYTE CITY AI Hackathon  
**Backend Technology:** Python, FastAPI  
**Frontend Technology:** React, Vite, Tailwind CSS

**NIGHT WATCH — Smarter Decisions. Safer Transactions.**
