# FaceMatch — Google Drive Image Recognition

Full-stack facial recognition web application built with **FastAPI**, **MongoDB** (with automatic local JSON fallback for zero-setup dev), **OpenCV / dlib (`face_recognition`)**, and **React + Vite + TailwindCSS**.

## Features

- **Google Drive Indexing**: Paste any public Google Drive folder URL to crawl images (up to 1,000 per folder via Drive API v3 or public folder fallback), detect faces, and store 128-d embeddings + face crops.
- **Manual Admin Upload & Live Selfie**: Upload static JPG/PNG/WebP photos or capture a live admin selfie with optional blink-liveness audit verification.
- **Face Embedding Management**: View indexed sources, edit face labels, and delete individual embeddings or entire folders.
- **Anti-Spoofing Liveness Detection**: Public `/scan` flow enforces a 30-second randomized challenge (`blink`, `turn-left`, `turn-right`, `smile`), texture/motion anti-spoofing, 5/min IP rate limiting, and single-use session tokens to prevent replay attacks.
- **Matched Results Only**: Only photos above `FACE_MATCH_THRESHOLD` (default `0.6`) are returned, ranked by match confidence percentage.

## Local Development

### 1. Backend

```bash
cd backend
# Create and activate venv (already created in .venv if set up)
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
# Edit .env as needed (default ADMIN_PASSWORD=admin123)
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` in your browser (`http://localhost:5173/admin` for Admin Dashboard, default password `admin123` in `backend/.env`).

## Running Tests

```bash
cd backend
.venv\Scripts\python.exe -m pytest -v
```

## Docker Compose

```bash
docker compose up --build
```

