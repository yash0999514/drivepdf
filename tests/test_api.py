import json
import os
from unittest.mock import patch
import tempfile
import time
import uuid
import unittest
from pathlib import Path
import pymupdf as pdf
from fastapi.testclient import TestClient
from backend import storage
from backend import main as api_module
from backend.main import app


def write_fixtures(folder):
    a = folder / "field-notes.pdf"
    d = pdf.open()
    p1 = d.new_page()
    p1.insert_text((72, 96), "Field Notes", fontname="helv", fontsize=43)
    p1.insert_text((72, 150), "Notes from window seats on the morning train.", fontname="helv", fontsize=12)
    p2 = d.new_page()
    p2.insert_text((72, 96), "The afternoon count", fontname="helv", fontsize=24)
    d.save(a)
    d.close()

    b = folder / "reading-list.pdf"
    d = pdf.open()
    p = d.new_page()
    p.insert_text((72, 96), "Reading List", fontname="helv", fontsize=36)
    d.save(b)
    d.close()
    return {"field-notes.pdf": a, "reading-list.pdf": b}


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.old = storage.ROOT
        storage.ROOT = Path(cls.tmp.name)
        cls.old_pg, cls.old_broker = storage.PG, api_module.BROKER
        storage.PG = api_module.BROKER = ""
        cls.fixtures = write_fixtures(Path(cls.tmp.name))
        cls.client = TestClient(app, headers={"X-DrivePDF": "1"})
        cls.client.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        storage.ROOT = cls.old
        storage.PG, api_module.BROKER = cls.old_pg, cls.old_broker
        cls.tmp.cleanup()

    def setUp(self):
        self.client.cookies.clear()
        self.p = "/api/v1"
        self.email = f"user-{uuid.uuid4().hex[:8]}@example.com"
        self.password = "simple-pass-123"
        self.client.post(self.p + "/auth/signup", json={"name": "Test User", "email": self.email, "password": self.password}).raise_for_status()

    def upload(self, name="field-notes.pdf"):
        f = self.fixtures[name]
        return self.client.post(self.p + "/documents", files={"file": (name, f.read_bytes(), "application/pdf")})

    def files(self):
        return self.client.get(self.p + "/workspace").json()["files"]

    def source(self, f):
        return dict(id=f["id"], version=f["active"])

    def runjob(self, files, steps):
        data = {"request_id": str(uuid.uuid4()), "files": files, "steps": steps}
        j = self.client.post(self.p + "/jobs", json=data)
        j.raise_for_status()
        key = j.json()["id"]
        again = self.client.post(self.p + "/jobs", json=data)
        self.assertEqual(again.json()["id"], key)
        for _ in range(120):
            status = self.client.get(self.p + "/jobs/" + key).json()
            if status["status"] not in ("queued", "processing"):
                return key, status
            time.sleep(0.1)
        self.fail("worker timeout")

    def test_auth_lifecycle(self):
        self.upload().raise_for_status()
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.client.post(self.p + "/auth/signup", json={"name": "Dup", "email": self.email, "password": self.password}).status_code, 422)
        self.client.post(self.p + "/auth/logout").raise_for_status()
        self.assertEqual(self.client.get(self.p + "/workspace").status_code, 401)
        self.assertEqual(self.client.post(self.p + "/auth/login", json={"email": self.email, "password": "wrong-password"}).status_code, 401)
        login = self.client.post(self.p + "/auth/login", json={"email": self.email, "password": self.password})
        login.raise_for_status()
        self.assertEqual(login.json()["user"]["email"], self.email)
        self.assertEqual(len(self.files()), 1)

    def test_render_hostname_and_secure_session(self):
        host = "drivepdf-demo.onrender.com"
        with patch.dict(os.environ, {"RENDER_EXTERNAL_HOSTNAME": host}):
            self.client.get(self.p + "/health", headers={"Host": host}).raise_for_status()
            result = self.client.post(self.p + "/auth/login",
                                      headers={"Host": host, "Origin": "https://" + host},
                                      json={"email": self.email, "password": self.password})
            result.raise_for_status()
            self.assertIn("Secure", result.headers["set-cookie"])
            self.assertIn("HttpOnly", result.headers["set-cookie"])
            other = self.client.get(self.p + "/health", headers={"Host": "other.onrender.com"})
            self.assertEqual(other.status_code, 403)

    def test_website_chat_stays_local_with_server_key(self):
        self.upload().raise_for_status()
        files = [self.source(self.files()[0])]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-only"}), patch.object(
            api_module.planner, "ask_model", side_effect=AssertionError("Unexpected external call")
        ):
            plan = self.client.post(self.p + "/chat", json={"files": files, "text": "Extract page 1"})
            plan.raise_for_status()
            self.assertEqual(plan.json()["steps"][0]["op"], "extract")
            answer = self.client.post(self.p + "/chat", json={"files": files, "mode": "question",
                                                              "text": "window seats"})
            answer.raise_for_status()
            self.assertTrue(answer.json()["citations"])

    def test_health_and_upload(self):
        self.assertTrue(self.client.get(self.p + "/health").json()["ok"])
        self.upload().raise_for_status()
        self.assertTrue(self.upload().json()["duplicate"])
        f = self.files()[0]
        res = self.client.get(self.p + "/documents/" + f["id"] + "/preview")
        self.assertTrue(res.content.startswith(b"\x89PNG"))
        self.assertEqual(f["pages"], 2)

    def test_chat_csv_download(self):
        with pdf.open() as table:
            page = table.new_page()
            for x in (50, 150, 250):
                page.draw_line((x, 50), (x, 150))
            for y in (50, 100, 150):
                page.draw_line((50, y), (250, y))
            for x, y, text in [(65, 80, "Seat"), (165, 80, "Count"), (65, 130, "Window"), (165, 130, "7")]:
                page.insert_text((x, y), text)
            self.client.post(self.p + "/documents", files={"file": ("seats.pdf", table.tobytes(), "application/pdf")}).raise_for_status()
        refs = [self.source(self.files()[0])]
        plan = self.client.post(self.p + "/chat", json={"files": refs, "text": "Convert to CSV"})
        plan.raise_for_status()
        key, job = self.runjob(refs, plan.json()["steps"])
        self.assertEqual(job["status"], "review", job)
        response = self.client.get(f"{self.p}/jobs/{key}/download")
        response.raise_for_status()
        self.assertEqual(response.headers["content-type"].split(";")[0], "text/csv")
        self.assertIn(".csv", response.headers["content-disposition"])
        self.assertIn("Window,7", response.content.decode("utf-8-sig"))

    def test_integrated_chat_and_workflow(self):
        self.upload()
        self.upload("reading-list.pdf")
        refs = [self.source(f) for f in self.files()[::-1]]
        plan = self.client.post(self.p + "/chat", json={"files": refs, "text": "Merge PDFs then add page numbers"})
        plan.raise_for_status()
        self.assertEqual(plan.json()["text"], "Merge PDFs → Add Page Numbers")
        key, j = self.runjob(refs, plan.json()["steps"])
        self.assertEqual(j["status"], "review", j)
        url = self.p + "/jobs/" + key
        with pdf.open(stream=self.client.get(url + "/download").content, filetype="pdf") as d:
            self.assertEqual(len(d), 3)
            self.assertIn("Reading List", d[2].get_text())
        self.client.post(url + "/approve").raise_for_status()
        self.client.post(url + "/approve").raise_for_status()
        history = self.client.get(self.p + "/workspace").json()["messages"]
        self.assertEqual(json.loads(history[-1]["body"])["text"], plan.json()["text"])
        first = refs[0]
        v = self.client.get(self.p + "/documents/" + first["id"] + "/versions").json()
        self.assertEqual(len(v["versions"]), 3)
        self.client.post(self.p + "/documents/" + first["id"] + "/restore/" + first["version"]).raise_for_status()
        self.assertEqual(self.files()[-1]["pages"], 2)

    def test_guests_and_invalid_uploads(self):
        me = self.upload().json()["id"]
        self.client.cookies.clear()
        self.assertEqual(self.client.get(self.p + "/workspace").status_code, 401)
        other = f"other-{uuid.uuid4().hex[:8]}@example.com"
        self.client.post(self.p + "/auth/signup", json={"name": "Other User", "email": other, "password": self.password}).raise_for_status()
        self.assertEqual(self.client.get(self.p + "/documents/" + me + "/download").status_code, 404)
        self.assertEqual(self.client.post(self.p + "/documents", files={"file": ("bad.pdf", b"hello")}).status_code, 422)
        d = pdf.open(self.fixtures["reading-list.pdf"])
        locked = d.tobytes(encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader")
        d.close()
        self.assertEqual(self.client.post(self.p + "/documents", files={"file": ("protected.pdf", locked)}).status_code, 422)

    def test_reject_and_discard(self):
        self.upload()
        refs = [self.source(self.files()[0])]
        key, j = self.runjob(refs, [{"op": "edit", "args": {"old": "Field Notes", "new": "Very wide replacement text"}}])
        self.assertEqual(j["status"], "failed")
        self.assertEqual(self.files()[0]["active"], refs[0]["version"])
        key, j = self.runjob(refs, [{"op": "rotate"}])
        self.client.post(self.p + "/jobs/" + key + "/cancel").raise_for_status()
        self.assertEqual(self.client.get(self.p + "/jobs/" + key).json()["status"], "cancelled")

    def test_stale_and_retention(self):
        self.upload()
        f = self.files()[0]
        refs = [self.source(f)]
        key, j = self.runjob(refs, [{"op": "rotate"}])
        second, _ = self.runjob(refs, [{"op": "numbers"}])
        self.client.post(self.p + "/jobs/" + key + "/approve").raise_for_status()
        self.assertEqual(self.client.post(self.p + "/jobs/" + second + "/approve").status_code, 422)
        self.client.delete(self.p + "/workspace").raise_for_status()
        self.assertEqual(self.client.get(self.p + "/workspace").status_code, 401)

    def test_search_recipes_and_rename(self):
        self.upload()
        f = self.files()[0]
        data = self.client.post(self.p + "/chat", json={"files": [self.source(f)], "text": "window seats", "mode": "question"}).json()
        self.assertTrue(data["citations"])
        self.assertEqual(data["citations"][0]["id"], f["id"])
        self.client.post(self.p + "/workflows", json={"name": "Number pages", "steps": [{"op": "numbers"}]}).raise_for_status()
        self.client.patch(self.p + "/documents/" + f["id"], json={"name": "renamed"}).raise_for_status()
        self.assertEqual(self.files()[0]["name"], "renamed.pdf")
        self.client.delete(self.p + "/documents/" + f["id"]).raise_for_status()
        self.assertFalse(self.files())

    def test_generate_and_protect(self):
        d = self.client.post(self.p + "/documents/create", json={"title": "Field visit", "body": "A first paragraph.\n\nA second paragraph.", "template": "Report"})
        d.raise_for_status()
        file = self.files()[0]
        self.assertEqual(file["name"], "Field visit.pdf")
        result = self.client.post(self.p + "/documents/" + file["id"] + "/protect", json={"version": file["active"], "password": "demo-example-123"})
        result.raise_for_status()
        with pdf.open(stream=result.content, filetype="pdf") as protected:
            self.assertTrue(protected.needs_pass)
            self.assertTrue(protected.authenticate("demo-example-123"))
            self.assertIn("A first paragraph", protected[0].get_text(flags=pdf.TEXTFLAGS_TEXT & ~pdf.TEXT_PRESERVE_LIGATURES))

    def test_expiry(self):
        self.upload()
        with storage.db() as c:
            c.sql("UPDATE spaces SET touched=0")
            c.sql("INSERT INTO spaces VALUES('orphan-space', 0)")
            c.sql("UPDATE sessions SET expires=0")
        storage.reap()
        self.assertEqual(self.client.get(self.p + "/workspace").status_code, 401)
        login = self.client.post(self.p + "/auth/login", json={"email": self.email, "password": self.password})
        login.raise_for_status()
        self.assertEqual(len(self.files()), 1)
