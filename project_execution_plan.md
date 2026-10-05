# Local Development Environment & Execution Plan: Finance Agent

## Overview
This document outlines the setup instructions and phase-by-phase implementation plan for building and running the **Finance Agent** local development environment on Windows using WSL2, Docker Desktop, Ollama, Django, React, and MySQL.

---

## Phase 2: Local Development Environment Setup (Windows)

### Step 1: Enable WSL2
1. Open PowerShell as Administrator (*right-click Start → Terminal (Admin)*).
2. Install WSL:
   ```powershell
   wsl --install
   ```
   *Expect: Installs WSL + Ubuntu and prompts for a reboot. Perform reboot.*
3. After restart, complete the Ubuntu setup by providing a UNIX username and password.
4. If WSL was already installed, update and set default version to 2:
   ```powershell
   wsl --update
   wsl --set-default-version 2
   ```

### Step 2: Install Docker Desktop
1. Download from [docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop) (Windows, AMD64).
2. Run installer and leave **"Use WSL 2 instead of Hyper-V"** checked. Reboot if prompted.
3. Launch Docker Desktop and wait for initialization to complete.
4. **Settings Configuration**:
   - **Settings → General**: Confirm *Use the WSL 2 based engine* is enabled.
   - **Settings → Resources → WSL Integration**: Enable integration for Ubuntu.
5. **Verification**:
   ```powershell
   docker version
   docker compose version
   docker run --rm hello-world
   ```

### Step 3: Install Ollama for Windows
1. Download and install from [ollama.com/download/windows](https://ollama.com/download/windows).
2. Pull the DeepSeek model:
   ```powershell
   ollama pull deepseek-r1:1.5b
   ```
3. Test model execution:
   ```powershell
   ollama run deepseek-r1:1.5b "say hello in five words"
   ```
   *(Note: Output may be wrapped in `<think>` tags, which will be filtered out by the backend parser during SSE streaming).*
4. Type `/bye` to exit.

### Step 4: Install Git & GitHub CLI
1. Install tools via WinGet:
   ```powershell
   winget install --id Git.Git -e
   winget install --id GitHub.cli -e
   ```
2. Reopen PowerShell and configure global parameters:
   ```powershell
   git --version
   git config --global user.name "Pratik"
   git config --global user.email "your@email.com"
   gh auth login
   ```
   *Follow browser login prompts for GitHub authentication.*

### Step 5: Repository Setup
1. Create project directories on Windows filesystem:
   ```powershell
   mkdir $env:USERPROFILE\projects\finance-agent
   cd $env:USERPROFILE\projects\finance-agent
   mkdir backend, frontend
   ```

2. **Create `.gitignore`**:
   ```text
   .env
   *.env
   !.env.example
   __pycache__/
   *.py[cod]
   *.sqlite3
   .venv/
   venv/
   node_modules/
   frontend/dist/
   frontend/build/
   staticfiles/
   media/
   uploads/
   *.log
   .DS_Store
   .vscode/
   .idea/
   ```

3. **Create `.env.example`**:
   ```ini
   # Django
   DJANGO_SECRET_KEY=change-me
   DJANGO_DEBUG=True
   DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1

   # MySQL
   MYSQL_DATABASE=finance
   MYSQL_USER=finance
   MYSQL_PASSWORD=change-me
   MYSQL_ROOT_PASSWORD=change-me
   MYSQL_HOST=db
   MYSQL_PORT=3306

   # Ollama
   OLLAMA_HOST=http://ollama:11434
   OLLAMA_MODEL=deepseek-r1:1.5b
   OLLAMA_NUM_PARALLEL=1

   # Redis
   REDIS_URL=redis://redis:6379/0

   # Market Data
   FINNHUB_API_KEY=
   FRED_API_KEY=
   ```

4. **Initialize `.env`**:
   ```powershell
   Copy-Item .env.example .env
   ```

5. **Initialize Git & Push**:
   ```powershell
   git init -b main
   git add .
   git commit -m "Initial repo structure"
   gh repo create finance-agent --private --source=. --push
   ```

6. **Verify Security (Ensure secrets are untracked)**:
   ```powershell
   git ls-files | Select-String "env"
   ```
   *Expect: Only `.env.example` should be listed.*

### Step 6: Editor Setup
Open VS Code in the project root:
```powershell
code .
```
Install recommended extensions:
- Python
- Docker
- Dev Containers
- ES7+ React/Redux/React-Native snippets
- Tailscale (optional)

---

## Phase 2 Verification Checklist

| Component | Command | Expected Output / Criteria |
| :--- | :--- | :--- |
| **WSL2** | `wsl -l -v` | `Ubuntu`, `VERSION 2` |
| **Docker** | `docker run --rm hello-world` | `Hello from Docker!` |
| **Compose** | `docker compose version` | `v2.x` |
| **Ollama** | `ollama list` | `deepseek-r1:1.5b` |
| **GitHub** | `gh repo view --web` | Opens private GitHub repository |
| **Secrets**| `git ls-files \| Select-String "env"` | ONLY `.env.example` |

---

## Phase 3: Docker & Architecture Stack (Scaffolded)

### Architecture Highlights
- **Backend Stack**: Django running on Uvicorn workers (`gunicorn -k uvicorn.workers.UvicornWorker`) for async SSE streaming support.
- **AI Integration**: Custom `<think>` tag parser in `assistant/think.py` to handle DeepSeek-R1 streaming output clean-up over Server-Sent Events (SSE).
- **Resource Constraints**: Total RAM capped at ~8.5 GB (Ollama: 5GB, MySQL: 1GB, Backend: 1GB, Celery Worker: 768MB, Redis: 384MB, Celery Beat/Frontend: 256MB each).
- **Security Binding**: Default fail-safe setting `BIND_IP=127.0.0.1` ensures Nginx only exposes local host ports unless explicitly overridden.

### Quickstart Execution Steps
1. Navigate to directory and initialize environment parameters:
   ```powershell
   cd $env:USERPROFILE\projects\finance-agent
   Copy-Item .env.example .env -Force
   ```
2. Generate Django Secret Key:
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(50))"
   ```
3. Boot full container stack:
   ```powershell
   docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
   ```
4. Pull model inside Ollama container:
   ```powershell
   docker compose exec ollama ollama pull deepseek-r1:1.5b
   ```
5. Verify health check and test assistant streaming endpoint:
   ```powershell
   curl http://127.0.0.1:8000/api/model/
   curl -N -X POST http://127.0.0.1:8000/api/chat/ -H "Content-Type: application/json" -d '{"message":"say hi in five words"}'
   ```

---

## Phase 4: Core Apps (Complete, verified 2026-09-29)
- [x] `accounts`, `budget`, and `market` Django apps (models, migrations, DRF viewsets, owner-scoped querysets).
- [x] CSV transaction import (`POST /api/budget/transactions/import_csv/` and `manage.py import_transactions <account_id> <csv>`) with rule-based auto-categorization and re-import dedup via `import_hash`.
- [x] Regex intent router (`assistant/intent.py`) + grounded context builder (`assistant/context.py`) wired into `/api/chat/`.

**Host port notes:** a native Windows MySQL (3306) and native Ollama (11434) conflict with the dev compose port mappings, so the containers publish on `MYSQL_HOST_PORT=3307` and `OLLAMA_HOST_PORT=11435` (set in `.env`). Inside the Docker network services still use `db:3306` / `ollama:11434`.

## Phase 5: Market Data + Tailored Assistant (Complete, verified 2026-09-29)
- [x] Market data via **yfinance** (no API key): quotes from `fast_info`; news from `Ticker.get_news()` with fallback to `yf.Search` (Yahoo's ticker-news endpoint was returning 500s).
- [x] News → one-sentence headline: article body is fetched and summarized by `deepseek-r1:1.5b` (`market/services/summarize.py`), stored in `NewsItem.summary`. ~20-30s per item on CPU, so it runs in Celery, never in a request.
- [x] Celery beat: `refresh-watchlist-market-data` (every `MARKET_REFRESH_SECONDS`, default 900s) and `summarize-pending-news` (600s). Manual: `manage.py refresh_market_data AAPL NVDA [--no-summarize]`.
- [x] `POST /api/market/watchlist/ {"ticker": "msft"}` validates + creates the Symbol and queues a refresh.
- [x] Assistant: `financial_advice` and `market` intents, cashtag/known-ticker detection; context combines balances, cash flow, spending, budgets with watchlist/mentioned-ticker quotes + headlines so answers are tailored.

## Phase 6: Tests, Frontend and Smarter Import (Complete, 2026-10-04)
- [x] Automated backend test suite (CSV import, categorization, intent routing, `ThinkTagFilter`) and GitHub Actions CI for backend and frontend.
- [x] React/Vite frontend in `frontend/` (assistant chat, finance, spending, goals, market pages) with session login: `/api/auth/session/` sets the CSRF cookie, `/api/auth/login/` and `/api/auth/logout/`.
- [x] Format-agnostic CSV import (`budget/services/csv_detect.py`): any delimiter, header, date/decimal style, signed amount, debit/credit pair or DR/CR indicator. The importer learns each file's sign convention, so card statements that write charges as positive (with or without a Type column) come out as money-out negative.
- [x] Layered auto-categorization: your rules, then merchant history (rapidfuzz), then a keyword catalog, then a per-user scikit-learn model.
- [x] App renamed to Selfonomics; the assistant answers from all of the user's transactions (`assistant/finance_data.py`, pandas).

## Next Steps
- Re-run categorization over transactions imported before auto-categorization existed (they have no `category_source`).
