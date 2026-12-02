# DrivePDF

DrivePDF is a self-hosted web application for editing, organizing, converting, and searching PDF documents through manual tools or chat commands.

## Problem it solves

Many PDF tasks require desktop software or uploading private files to external cloud services. DrivePDF runs locally on your own machine with user accounts, immutable document versions, background job review, and browser-side previews so you can inspect every change before saving it.

## Key features

- **User accounts and persistence**: Email/password signup and login with salted `scrypt` password hashes, HttpOnly session cookies, and isolated per-account storage.
- **Chat commands and manual tools**: Use the built-in command parser or 30 manual tools. Website chat and document search work without an API key. API clients can opt into the Gemini adapter per request.
- **Non-destructive version history**: Preview and compare candidate results side by side, approve to save a new version, or restore earlier versions at any time.
- **Document editing and inspection**: Strictly verified in-place Base-14 text replacement (plus smart fit), page reordering, merging, splitting by page or byte limit, cropping, resizing, watermarking, page numbering, highlighting, and metadata removal.
- **Conversions and forms**: Import JPEG/PNG/WebP images to A4 PDFs, export text/images/Word (`docx`)/table CSVs, inspect/fill/flatten text form fields, run optional English OCR via Tesseract, and download AES-256 password-protected copies.
- **Browser-only merge**: Combine selected local PDFs directly inside the browser tab via `pdf-lib` without uploading them.

## Technology stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, Pydantic, PyMuPDF (`pymupdf`), Pillow, `python-docx`
- **Database & queue**: SQLite (native mode) or PostgreSQL + Redis + Celery (Docker Compose mode)
- **Frontend**: Vanilla ES modules, HTML5, CSS3, bundled Mozilla PDF.js (`5.6.205`), `pdf-lib` (`1.17.1`), Lucide icon sprite (`1.8.0`)

## Installation

### Native (Python 3.10+, 3.12 recommended)

From the project root:

```sh
python3 start.py
```

On Windows PowerShell:

```powershell
py -3.12 start.py
```

`start.py` creates `.venv`, installs dependencies from `requirements.txt`, starts the server on `http://127.0.0.1:3000`, and opens your browser. Use `--port` or `--no-browser` to customize startup:

```sh
python3 start.py --port 3001 --no-browser
```

### Docker Compose (optional PostgreSQL + Redis + Celery)

```sh
docker compose up --build -d
docker compose logs -f api worker
```

Stop services with `docker compose down`.

## Environment configuration

Copy `.env.example` to `.env` when customizing optional settings:

| Variable | Description | Default |
| --- | --- | --- |
| `DRIVEPDF_DATA` | Directory for SQLite metadata and stored files | `~/.drivepdf` |
| `WORKSPACE_MINUTES` | Cleanup interval for orphaned non-user spaces | `60` |
| `GEMINI_API_KEY` | Optional API key for Gemini command planning and Q&A | Unset (offline mode) |
| `GEMINI_MODEL` | Gemini model ID when `GEMINI_API_KEY` is set | `gemini-2.5-flash` |
| `DRIVEPDF_PORT` | Host port used by Docker Compose | `3000` |

To reuse an existing PDFPilot account and files after renaming the app, set `DRIVEPDF_DATA` in your local `.env` to the absolute path of your previous data directory (normally `~/.pdfpilot`, under your home folder). Sign in again after restarting.

For English OCR support, install `tesseract` with the `eng` language pack on your `PATH`.

## Usage

1. Start the server and open `http://127.0.0.1:3000`.
2. Create an account or sign in.
3. Upload PDFs or images (drag-and-drop, paste, or **Add files**), or click **Create PDF** to generate a report, letter, or study notes document.
4. Pick a tool from **Overview** / **All tools**, configure its options, and run it directly — or enter a request such as `Merge PDFs then add page numbers` or `Compress below 200 KB`.
5. Inspect or compare the result, download it directly, or click **Save changes** to save a new version while keeping your original in history.

## Testing

Run unit tests for the PDF engine and command planner:

```sh
.venv/bin/python -m unittest tests.test_engine -v
```

API integration tests ([tests/test_api.py](tests/test_api.py)) and end-to-end Playwright checks ([tests/browser_smoke.py](tests/browser_smoke.py)) require the optional test packages:

```sh
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m unittest discover -s tests -v
```

For browser smoke tests, start the server in one terminal and run:

```sh
.venv/bin/python -m playwright install chromium
.venv/bin/python tests/browser_smoke.py --url http://127.0.0.1:3000
```

## Documentation

- [Architecture overview](docs/ARCHITECTURE.md)
- [Local API reference](docs/API.md)
- [Security and privacy](docs/SECURITY.md)

## Third-party notices

DrivePDF bundles Mozilla PDF.js (Apache-2.0, see `frontend/vendor/pdfjs/LICENSE`), `pdf-lib` (MIT, see `frontend/vendor/pdf-lib/LICENSE.md`), and Lucide icons (ISC, see `frontend/assets/LICENSE-lucide`). Server-side PDF processing uses PyMuPDF/MuPDF (AGPL/commercial licensing; review [PyMuPDF licensing](https://pymupdf.io/licensing) before redistribution).

## GitHub and hosting

From the extracted folder containing this README, run the following in a terminal with Git and GitHub CLI installed. Sign in to the GitHub account that should own the repository. The example creates a private repository.

```sh
gh auth login
git init -b main
git add .
git status --short
git commit -m "Add DrivePDF document workspace"
gh repo create drivepdf --private --source=. --remote=origin --push
```

In [Render](https://dashboard.render.com/), choose **New → Blueprint**, connect the DrivePDF repository, review the free web service and deploy. The included Dockerfile installs Tesseract, serves the frontend and API on Render's assigned port and runs the local job worker. Render's hostname is accepted automatically. Test signup, upload, editing, and download at the URL Render assigns.

**Free demo storage is temporary.** Render can erase accounts, SQLite metadata and uploaded PDFs whenever a free service restarts, redeploys or spins down. Use synthetic files for the demo. For retained accounts and files, attach a persistent disk to a paid single-instance service and set DRIVEPDF_DATA to a writable directory on the mount. Evaluate the privacy and processing limits in docs/SECURITY.md before accepting private documents.

[Render free service limits](https://render.com/docs/free) · [Persistent disks](https://render.com/docs/disks)
