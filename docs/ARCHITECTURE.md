# Architecture

The same-origin frontend uses browser JavaScript, CSS, bundled PDF.js and a Lucide icon sprite. FastAPI serves static assets and the versioned REST API. This build uses a buildless frontend and a native SQLite profile so a personal computer can run it with one Python command. The alternative Compose profile connects the same API to PostgreSQL, Redis and Celery.

## Processing flow

1. Users sign up or sign in to receive a session cookie. Each account has a persistent workspace directory and immutable document versions.
2. Chat produces typed steps through the offline grammar or optional Gemini adapter. Manual dialogs build the same step objects. Both paths validate through the operation registry.
3. A job captures source version IDs and an idempotency key. The worker runs each step in a fresh bounded child process and writes temporary outputs. Each successful step supplies the next input.
4. Output PDFs reopen and render for validation. Strict edits also compare extracted spans and rendered pixels outside the proposed edit. File exports use format-specific checks covered by fixture tests.
5. Review exposes output for comparison and download. Approval checks that the source versions are still current, stores all intermediate PDF versions and atomically changes the current pointer. Restore changes only that pointer. Cancellation or rejection removes candidate files. Non-PDF exports remain accessible through Activity.
6. A sweeper removes expired login sessions and unlinked spaces, and marks interrupted jobs as failed for retry.

## Source map

| Path | Responsibility |
| --- | --- |
| backend/main.py | Sessions, auth, HTTP contracts, ownership and lifecycle |
| backend/auth.py | Password hashing, validation and session token helpers |
| backend/catalog.py | Whitelist, fields, defaults and typed validation |
| backend/planner.py | Offline grammar, optional Gemini adapter and citation validation |
| backend/jobs.py, queue_app.py | Queue claiming, cancellation and transactional approval |
| backend/storage.py | Schema version 1, SQL adapter, file paths and bounded subprocesses |
| backend/engine.py, formatlock.py, create.py | PDF operations, edit checks, authored PDFs and protected downloads |
| frontend/ | Sign in/sign up, dashboard, tools, chat, results, PDF preview and browser-only merge |
| tests/ | Synthetic PDF fixtures and regression checks |

Tables cover spaces, users, sessions, documents, immutable versions, jobs, messages, saved workflows and schema versions. The schema initializes idempotently at startup. Native mode runs one API process and a serial worker. Each PDF-processing child handles one request. Job events are available over SSE, and the dashboard polls job state.
