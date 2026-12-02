"""Background job execution and transactional version approval."""
import json
from .catalog import TOOLS
from .storage import db, new_file, now, run_child, space_dir, uid

MAX_WORKSPACE_BYTES = 200 * 1024**2


def execute(job_id):
    """Run all steps of a queued job sequentially and stage outputs for review."""
    with db() as conn:
        updated = conn.sql(
            "UPDATE jobs SET status='processing', touched=? WHERE id=? AND status='queued'",
            (now(), job_id),
        ).rowcount
        if not updated:
            return
        row = conn.one("SELECT * FROM jobs WHERE id=?", (job_id,))

    payload = json.loads(row["payload"])
    ws = row["ws"]
    generated = []

    def is_cancelled():
        with db() as conn:
            current = conn.one("SELECT status FROM jobs WHERE id=?", (job_id,))
            return not current or current["status"] != "processing"

    try:
        paths = [space_dir(ws) / src["file"] for src in payload["sources"]]
        for index, step in enumerate(payload["steps"]):
            if is_cancelled():
                raise ValueError("Job cancelled.")
            with db() as conn:
                conn.sql(
                    "UPDATE jobs SET step=?, touched=? WHERE id=? AND status='processing'",
                    (index, now(), job_id),
                )
            out = new_file(ws)
            generated.append({"file": out.name})
            result = run_child("step", sources=paths, step=step, out=out, cancel=is_cancelled)
            result.update(file=out.name, size=out.stat().st_size, label=TOOLS[step["op"]]["title"])
            if sum(p.stat().st_size for p in space_dir(ws).iterdir() if p.is_file()) > MAX_WORKSPACE_BYTES:
                raise ValueError("Account storage is over 200 MB. Delete older files and retry.")
            generated[-1] = result
            paths = [out]

        with db() as conn:
            committed = conn.sql(
                "UPDATE jobs SET status='review', step=?, result=?, touched=? WHERE id=? AND status='processing'",
                (len(generated), json.dumps(generated), now(), job_id),
            ).rowcount
            if not committed:
                raise ValueError("Job cancelled.")
        generated = []
    except Exception as exc:
        with db() as conn:
            conn.sql(
                "UPDATE jobs SET status='failed', error=?, touched=? WHERE id=? AND status='processing'",
                (str(exc)[:900], now(), job_id),
            )
    finally:
        for item in generated:
            (space_dir(ws) / item["file"]).unlink(missing_ok=True)


def approve(conn, job):
    """Commit staged PDF versions onto the primary document if source versions match."""
    if job["status"] == "completed":
        return
    if job["status"] != "review":
        raise ValueError("This task is not ready to save.")

    sources = json.loads(job["payload"])["sources"]
    primary = sources[0]
    outputs = json.loads(job["result"])
    doc_id = primary["id"]
    parent_version = primary["active"]

    for src in sources:
        current = conn.one("SELECT active FROM docs WHERE id=? AND ws=?", (src["id"], job["ws"]))
        if not current or current["active"] != src["active"]:
            raise ValueError("A source file changed. Start a new plan.")

    for result in outputs:
        if result["ext"] != "pdf":
            continue
        version_id = uid()
        conn.sql(
            "INSERT INTO versions VALUES(?,?,?,?,?,?,?,?,?)",
            (version_id, doc_id, parent_version, result["label"], result["file"], result["pages"], result["size"], 0, now()),
        )
        parent_version = version_id

    if not conn.sql("UPDATE docs SET active=? WHERE id=? AND active=?", (parent_version, doc_id, primary["active"])).rowcount:
        raise ValueError("The active file changed. Start a new plan.")
    if not conn.sql("UPDATE jobs SET status='completed', touched=? WHERE id=? AND status='review'", (now(), job["id"])).rowcount:
        raise ValueError("This task was already saved.")
