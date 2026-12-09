# Submission Email Draft

**Subject:** AI Engineer Assignment Submission — AI-Powered Document Intelligence System

Hi [Hiring Team / Reviewer Name],

Please find my completed submission for the **AI-Powered Document Intelligence System** engineering assignment:

- **GitHub Repository:** `<INSERT_GITHUB_REPO_URL>`
- **Live Demo (Vercel + Neon PostgreSQL 16 `pgvector`):** `https://ai-document-intelligence-eight.vercel.app` (includes **Sign Up** for an isolated personal workspace, plus **Sign In**)
- **Video Walkthrough (6–8 min):** `<INSERT_VIDEO_LINK>`

### Project Summary
I built an end-to-end, full-stack document intelligence platform using **FastAPI, SQLAlchemy 2 + Alembic, PostgreSQL 16 + `pgvector`, Celery + Redis, PyMuPDF, OpenCV + Tesseract OCR, Gemini structured JSON extraction, local `all-MiniLM-L6-v2` embeddings, and React + TypeScript**. It ingests digital PDFs, scanned PDFs/images (PNG/JPG/multi-frame TIFF), and spreadsheets (XLSX/XLS/CSV) via magic-byte routing, extracts structured invoices with an anti-hallucination evidence guard, validates financial math in exact `Decimal`, supports versioned manual corrections and hybrid RRF search, and includes self-service signup with per-user document isolation.

### Headline Measured Metrics (from `evaluation/results.json` — 150-Document Benchmark, `gemini-3.5-flash-lite`)
- **Document Success Rate:** `91.33%` (`137/150` expected outcomes passed; `0` unexpected failures)
- **Per-Field Extraction Accuracy:** `96.31%` exact / `96.63%` tolerance across `1,248` field slots (`100%` on `subtotal`, `tax`, `currency`)
- **Absent-Field Hallucination Rate:** `0.0%` (`0/6` intentionally absent fields)
- **Line-Item Extraction F1:** `1.000` (`774` TP, `0` FP, `0` FN)
- **Processing Latency:** `7.99s` mean / `6.20s` p50 / `24.43s` p95 per document
- **1,000-Page Stress PDF:** `3.485s` elapsed with `1.98 MiB` peak Python heap (`0.04 MiB` on local streaming extraction; completed live on Vercel in `157.49s`)
- **Security & Audits:** `0` vulnerabilities in `pip-audit` and `npm audit --audit-level=high`; `0` secrets committed in git history

### AI-Assisted Development Disclosure
This project was built with AI coding assistance (Google Antigravity / Gemini), with all architecture decisions, code reviews, live end-to-end QA testing, database migrations, and security verifications performed and audited against real runs. Full transparency logs, runtime prompts, and limitations are documented in `AI_USAGE.md`, `PROMPTS.md`, and `SUBMISSION_CHECKLIST.md`.

Thank you for your time and review — I look forward to discussing the architecture and trade-offs.

Best regards,
**Kazi Md Foisal**
