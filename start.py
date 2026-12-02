"""Local launcher that provisions a project virtual environment and starts DrivePDF."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.request
import venv

ROOT = Path(__file__).resolve().parent
ALLOWED_ENV_KEYS = {"GEMINI_API_KEY", "GEMINI_MODEL", "DRIVEPDF_DATA", "PDFPILOT_DATA", "WORKSPACE_MINUTES"}


def open_when_ready(url: str) -> None:
    import webbrowser

    for _ in range(45):
        try:
            with urllib.request.urlopen(f"{url}/api/v1/health", timeout=1) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            time.sleep(0.4)


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf8").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        clean_key = key.strip()
        if clean_key in ALLOWED_ENV_KEYS:
            os.environ.setdefault(clean_key, value.strip().strip('"').strip("'"))


def ensure_venv_and_reexec(port: int, no_browser: bool) -> int:
    venv_dir = ROOT / ".venv"
    python_exe = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python_exe.exists():
        venv.create(venv_dir, with_pip=True)
    stamp = venv_dir / ".drivepdf-deps"
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf8")
    if not stamp.exists() or stamp.read_text(encoding="utf8") != requirements:
        subprocess.run([str(python_exe), "-m", "pip", "install", "-r", "requirements.txt"], check=True)
        stamp.write_text(requirements, encoding="utf8")

    command = [str(python_exe), str(Path(__file__).resolve()), "--current-python", "--port", str(port)]
    if no_browser:
        command.append("--no-browser")
    return subprocess.call(command)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the DrivePDF local server.")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--current-python", action="store_true", help="Use already installed dependencies.")
    args = parser.parse_args()

    if sys.version_info < (3, 10):
        sys.exit("DrivePDF requires Python 3.10 or newer.")

    os.chdir(ROOT)
    load_dotenv(ROOT / ".env")

    if not args.current_python:
        raise SystemExit(ensure_venv_and_reexec(args.port, args.no_browser))

    import uvicorn

    url = f"http://127.0.0.1:{args.port}"
    print(f"DrivePDF: {url}", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    uvicorn.run("backend.main:app", host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
