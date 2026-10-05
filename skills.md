# Production-Ready Claude Code Skills & Standards

This document establishes the execution standards, system patterns, and quality gates for AI-driven development using **Claude Code**.

---

## 1. Core Engineering Practices

### 1.1 Test-Driven Development (TDD)
* **Red-Green-Refactor Protocol**: Write failing unit or integration tests *before* implementing functionality.
* **Coverage Requirements**: Ensure minimum 80%+ line coverage on critical business logic.
* **Isolated Testing**: Mock external dependencies (APIs, databases, hardware systems) during fast unit tests.

### 1.2 Defensive Programming
* **Input Validation**: Enforce strict parameter validation at all API boundaries and service entry points.
* **Fail-Safe Defaults**: Always design fallback paths when external or network calls fail.
* **Type Safety**: Enforce static typing across all projects (`TypeScript` strictly configured, `Python` type hints with `mypy`/`pyright`).

---

## 2. Code Quality & Formatting

* **Automated Formatting**: Run linters/formatters (`ruff`, `eslint`, `prettier`, `black`) on every iteration before committing.
* **Clean Code**: Keep functions small, modular, and single-purpose (< 30-40 lines per function where feasible).
* **Self-Documenting Code**: Avoid redundant comments that restate the code. Write comments only to explain *why* complex decisions were made.

---

## 3. Architecture & System Design

### 3.1 Production Resilience
* **Asynchronous Execution**: Prefer non-blocking I/O and async handlers for long-running network or AI calls (e.g., SSE streaming, WebSockets, background worker queues).
* **Resource Capping**: Define explicit memory limits, CPU bounds, and timeout thresholds across containerized environments (Docker/Kubernetes).
* **Graceful Degradation**: Isolate system failures using circuit breakers or retries with exponential backoff.

### 3.2 Security First
* **Zero Secrets in Code**: Never hardcode API keys, passwords, or tokens. Use environment variables (`.env`) and secret managers.
* **Least Privilege**: Configure file permissions, database access, and network interfaces with minimal required scopes.
* **Local Binding Defaults**: Bind dev services to local loopbacks (`127.0.0.1`) rather than public interfaces (`0.0.0.0`) by default.

---

## 4. Git & Workflow Automation

### 4.1 Atomic Commits
* Commit frequently with concise, descriptive titles using conventional commit formats:
  * `feat: add user authentication endpoint`
  * `fix: correct token expiration calculation`
  * `test: add unit tests for RAG splitter`

### 4.2 PR & Code Review Quality
* Include clear PR descriptions highlighting:
  1. What was changed.
  2. Why it was changed.
  3. How it was tested (command output or test execution logs).

---

## 5. Production AI Guardrails

* **Deterministic Parsers**: Combine LLM outputs with deterministic verification layers (regex, schema validators like Pydantic) to catch hallucinations.
* **Streaming Protocol Safety**: Cleanly process streaming tokens and handle incomplete or malformed chunk boundaries.
* **Observability & Logging**: Log input prompts (redacting PII/secrets), token usage metrics, latency, and model output metadata.

---

## 6. Personal Preferences & Customization

*(Add or modify your specific project rules, preferred frameworks, and language styles below)*

- **Preferred Stack**: `Python (Django/FastAPI)`, `React / TypeScript`, `Docker / Nginx`, `MySQL / Redis`
- **Linter Tools**: `ruff`, `eslint`
- **Testing Frameworks**: `pytest`, `vitest`