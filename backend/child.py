"""Short-lived subprocess entry point for PDF operations."""
import json
import os
import sys


def main():
    if os.name == "posix":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (75, 80))
        resource.setrlimit(resource.RLIMIT_FSIZE, (60 * 1024**2, 60 * 1024**2))
        if sys.platform.startswith("linux"):
            resource.setrlimit(resource.RLIMIT_AS, (1500 * 1024**2, 1500 * 1024**2))

    from . import create, engine

    req = json.load(sys.stdin)
    handlers = {
        "compose": create.compose,
        "protect": create.protect,
        "import": engine.import_file,
        "step": engine.perform,
        "page": engine.page_data,
        "search": engine.search,
    }
    func = handlers[req["action"]]
    try:
        result = func(**req["params"])
        print(json.dumps({"result": result}))
    except (ValueError, TimeoutError) as exc:
        print(json.dumps({"error": str(exc)[:1000]}))
    except Exception:
        print(json.dumps({"error": "Could not process this file."}))


if __name__ == "__main__":
    main()
