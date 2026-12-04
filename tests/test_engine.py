import io
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

import pymupdf as pdf
from PIL import Image

from backend import engine, planner


def make_sample_pdfs(folder):
    first = folder / "field-notes.pdf"
    doc = pdf.open()
    page1 = doc.new_page()
    page1.insert_text((72, 96), "Field Notes", fontname="helv", fontsize=43)
    page1.insert_text((72, 150), "Quiet observations from window seats on the morning train.", fontname="helv", fontsize=12)
    for row in range(18):
        page1.insert_text(
            (72, 180 + row * 18),
            f"Entry {row + 1}: clear morning light along the hillside track and station platform.",
            fontname="helv",
            fontsize=11,
        )
    page2 = doc.new_page()
    page2.insert_text((72, 96), "The afternoon count", fontname="helv", fontsize=24)
    for row in range(18):
        page2.insert_text(
            (72, 140 + row * 18),
            f"Note {row + 1}: steady breeze and four sparrows crossed the courtyard before dusk.",
            fontname="helv",
            fontsize=11,
        )
    doc.save(first)
    doc.close()

    second = folder / "reading-list.pdf"
    doc = pdf.open()
    page = doc.new_page()
    page.insert_text((72, 96), "Reading List", fontname="helv", fontsize=36)
    page.insert_text((72, 145), "1. Typography and book layout", fontname="helv", fontsize=12)
    doc.save(second)
    doc.close()
    return first, second


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "result"
        self.a, self.b = make_sample_pdfs(self.root)

    def run_op(self, op, args=None, files=None):
        return engine.perform(files or [self.a], {"op": op, "args": args or {}}, self.out)

    def test_merge_and_insert(self):
        cases = [
            ("merge", {}, ["Field Notes", "The afternoon count", "Reading List"]),
            ("insert", {"page": 1}, ["Field Notes", "Reading List", "The afternoon count"]),
        ]
        for op, args, expected in cases:
            with self.subTest(op=op):
                self.run_op(op, args, [self.a, self.b])
                with pdf.open(self.out) as out:
                    self.assertEqual(len(out), 3)
                    for index, heading in enumerate(expected):
                        self.assertIn(heading, out[index].get_text())

    def test_page_operations(self):
        cases = [
            ("extract", {"pages": "last"}, 1, "The afternoon count"),
            ("delete", {"pages": "1"}, 1, "The afternoon count"),
            ("reverse", {}, 2, "The afternoon count"),
            ("reorder", {"pages": "2,1"}, 2, "The afternoon count"),
            ("duplicate", {"pages": "1"}, 3, "Field Notes"),
            ("blank", {"page": 2}, 3, "Field Notes"),
            ("match", {"text": "afternoon count"}, 1, "The afternoon count"),
        ]
        for op, args, count, heading in cases:
            with self.subTest(op=op):
                self.run_op(op, args)
                with pdf.open(self.out) as out:
                    self.assertEqual(len(out), count)
                    self.assertIn(heading, out[0].get_text())

    def test_edit(self):
        result = self.run_op("edit", dict(old="Field Notes", new="Lab Notes", page=1))
        self.assertIn("43 pt", result["note"])
        with pdf.open(self.out) as out:
            self.assertIn("Lab Notes", out[0].get_text())
            self.assertNotIn("Field Notes", out[0].get_text())
        with pdf.open(self.a) as original:
            self.assertIn("Field Notes", original[0].get_text())

    def test_smart_fit(self):
        args = {"old": "Field Notes", "new": "Field Notes.", "page": 1}
        with self.assertRaisesRegex(ValueError, "fit"):
            self.run_op("edit", args)
        info = self.run_op("edit", {**args, "mode": "smart fit"})
        self.assertIn("original 43 pt", info["note"])

    def test_rejected_edits(self):
        for text in ["This new heading is much too wide", "शब्द", "Unknown text"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                old = "Field Notes" if text != "Unknown text" else text
                self.run_op("edit", dict(old=old, new=text, page=1))

    def test_size_goals(self):
        for kb, status in [(200, "met"), (0.01, "not met")]:
            result = self.run_op("compress", {"kb": kb})
            self.assertIn(status, result["note"])
            self.assertEqual(self.out.stat().st_size <= kb * 1000, status == "met")

    def test_archive_exports(self):
        cases = [
            ("split", {}, ".pdf"),
            ("export", {"format": "png"}, ".png"),
            ("export", {"format": "jpg"}, ".jpg"),
            ("split_size", {"size_kb": 6}, ".pdf"),
        ]
        for op, args, ext in cases:
            with self.subTest(op=op, ext=ext):
                self.run_op(op, args)
                with zipfile.ZipFile(self.out) as archive:
                    self.assertTrue(archive.namelist())
                    self.assertTrue(all(name.endswith(ext) for name in archive.namelist()))
                    self.assertIsNone(archive.testzip())
                    for name in archive.namelist():
                        data = archive.read(name)
                        if op == "split_size":
                            self.assertLessEqual(len(data), 6000)
                        if ext == ".pdf":
                            self.assertGreaterEqual(len(pdf.open(stream=data, filetype="pdf")), 1)
                        else:
                            Image.open(io.BytesIO(data)).verify()

    def test_text_exports(self):
        self.run_op("export", {"format": "txt"})
        self.assertIn("Field Notes", self.out.read_text())

        from docx import Document

        self.run_op("export", {"format": "docx"})
        self.assertIn("Field Notes", [p.text for p in Document(self.out).paragraphs])

    def test_table_export(self):
        src = self.root / "table.pdf"
        doc = pdf.open()
        page = doc.new_page()
        for x in [50, 150, 250]:
            page.draw_line((x, 50), (x, 150))
        for y in [50, 100, 150]:
            page.draw_line((50, y), (250, y))
        for x, y, label in [(65, 80, "Seat"), (165, 80, "Count"), (65, 130, "Window"), (165, 130, "7")]:
            page.insert_text((x, y), label)
        doc.save(src)
        doc.close()

        self.run_op("export", {"format": "csv"}, [src])
        self.assertIn("Window,7", self.out.read_text(encoding="utf-8-sig"))

    def test_page_geometry(self):
        self.run_op("rotate", {"angle": "90", "pages": "2"})
        with pdf.open(self.out) as doc:
            self.assertEqual([page.rotation for page in doc], [0, 90])

        self.run_op("resize", {"paper": "Letter"})
        with pdf.open(self.out) as doc:
            self.assertEqual(doc[0].rect.width, 612)

        self.run_op("crop", {"margin": 15})
        with pdf.open(self.out) as doc:
            self.assertEqual(doc[0].rect.width, 565)

    def test_marks_and_metadata(self):
        self.run_op("numbers")
        with pdf.open(self.out) as doc:
            self.assertEqual(doc[1].get_text().splitlines()[-1], "2")

        self.run_op("watermark", {"text": "DRAFT"})
        with pdf.open(self.out) as doc:
            self.assertIn("DRAFT", doc[0].get_text())

        self.run_op("highlight", {"text": "Field Notes"})
        with pdf.open(self.out) as doc:
            self.assertIsNotNone(doc[0].first_annot)

        self.run_op("metadata")
        with pdf.open(self.out) as doc:
            self.assertFalse(doc.metadata["author"])

    def test_blank_and_inspection(self):
        doc = pdf.open(self.a)
        doc.new_page()
        path = self.root / "blank.pdf"
        doc.save(path)
        doc.close()

        self.assertIn("Blank pages: [3]", self.run_op("health", files=[path])["note"])
        self.assertEqual(self.run_op("unblank", files=[path])["pages"], 2)
        self.assertIn("PASS", self.run_op("submission", {"size_kb": 500})["note"])
        self.assertIn("FAIL", self.run_op("submission", {"size_kb": 1})["note"])

    def test_image_import_and_grayscale(self):
        img_path = self.root / "color.png"
        Image.new("RGB", (200, 150), "red").save(img_path)
        target = self.root / "image.pdf"
        self.assertTrue(engine.import_file(img_path, target)["converted"])

        self.run_op("gray", files=[target])
        with pdf.open(self.out) as out:
            r, g, b = out[0].get_pixmap().pixel(300, 420)
            self.assertAlmostEqual(r, g, delta=3)
            self.assertAlmostEqual(g, b, delta=3)

    @unittest.skipUnless(shutil.which("tesseract"), "Tesseract is optional")
    def test_ocr(self):
        with pdf.open(self.b) as doc:
            img = doc[0].get_pixmap(matrix=pdf.Matrix(2, 2)).tobytes("png")
        scan = pdf.open()
        page = scan.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=img)
        src = self.root / "scan.pdf"
        scan.save(src)
        scan.close()

        self.run_op("ocr", files=[src])
        with pdf.open(self.out) as out:
            self.assertIn("Reading", out[0].get_text())

    def test_page_validation(self):
        for val in ["0", "3", "2-1", "one", "1,1", "1,2-4"]:
            with self.subTest(val=val), self.assertRaises(ValueError):
                engine.page_list(val, 2)
        with self.assertRaises(ValueError):
            self.run_op("delete", {"pages": "all"})

    def test_strict_rejects_overlay(self):
        doc = pdf.open(self.a)
        doc[0].add_text_annot((300, 100), "Note")
        src = self.root / "annot.pdf"
        doc.save(src)
        doc.close()
        with self.assertRaisesRegex(ValueError, "annotations"):
            self.run_op("edit", {"old": "Field Notes", "new": "Lab Notes"}, [src])

    def test_local_planner(self):
        cases = [
            ("Merge PDFs then add page numbers", ["merge", "numbers"]),
            ("Is PDF ko 200 KB se kam karo", ["compress"]),
            ("Donhi PDF merge kara", ["merge"]),
            ("last page delete kar do", ["delete"]),
            ('Replace "Field Notes" with "Lab Notes" on page 1', ["edit"]),
            ("Extract pages 1-2", ["extract"]),
        ]
        for msg, expected_ops in cases:
            self.assertEqual([step["op"] for step in planner.local(msg)], expected_ops)
        with self.assertRaises(ValueError):
            planner.local("Do anything interesting")
        with self.assertRaises(ValueError):
            planner.validate_plan([{"op": "export"}, {"op": "numbers"}], 1)

    def test_rotation_phrases_and_page_selection(self):
        cases = [
            ("Rotate pages by 90", "all", "90"),
            ("Rotate all pages by 90 degrees", "all", "90"),
            ("Rotate 90 degrees", "all", "90"),
            ("Rotate pages 1, 3-5 by 270° clockwise", "1, 3-5", "270"),
            ("Rotate page 2 by 180", "2", "180"),
            ("Rotate last 90", "last", "90"),
        ]
        for phrase, pages, angle in cases:
            with self.subTest(phrase=phrase):
                plan = planner.validate_plan(planner.local(phrase), 1)
                self.assertEqual(plan, [{"op": "rotate", "args": {"pages": pages, "angle": angle}}])
        with self.assertRaises(ValueError):
            planner.local("Rotate pages by 45")

    def test_highlight_crop_and_quoted_workflows(self):
        steps = planner.validate_plan(planner.local('Highlight "Field Notes" then crop margins'), 1)
        self.assertEqual(steps, [
            {"op": "highlight", "args": {"text": "Field Notes", "pages": "all"}},
            {"op": "crop", "args": {"margin": 12, "pages": "all"}},
        ])
        steps = planner.validate_plan(planner.local(
            'Highlight “Terms and conditions, part one” on page 2 then crop margins by 8 pt on pages 1-2'
        ), 1)
        self.assertEqual(steps[0]["args"], {"text": "Terms and conditions, part one", "pages": "2"})
        self.assertEqual(steps[1]["args"], {"margin": 8, "pages": "1-2"})
        edit = planner.local('Replace "A and B" with "C, then D" on page 1')
        self.assertEqual(edit[0]["args"], {"old": "A and B", "new": "C, then D", "page": 1})
        with self.assertRaises(ValueError):
            planner.validate_plan(planner.local("Crop margins by 250 points"), 1)

    def test_citations(self):
        hits = engine.search(self.a, "window seats")["results"]
        self.assertTrue(hits)
        self.assertIn("window", hits[0]["text"].lower())
        self.assertIn(hits[0]["page"], [1, 2])

    def test_impossible_split(self):
        with self.assertRaisesRegex(ValueError, "alone exceeds"):
            self.run_op("split_size", {"size_kb": 1})

    def test_grounded_answer(self):
        matches = [{"page": 1, "text": "The sample."}]
        with patch.object(planner, "ask_model", return_value={"answer": "A sample.", "citations": [1]}):
            self.assertEqual(planner.answer_question("What?", matches), ("A sample.", matches))
        with patch.object(planner, "ask_model", return_value={"answer": "Wrong page.", "citations": [90]}):
            self.assertEqual(planner.answer_question("What?", matches), (None, []))

    def test_forms(self):
        doc = pdf.open()
        page = doc.new_page()
        widget = pdf.Widget()
        widget.field_type = pdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = "Visitor"
        widget.rect = pdf.Rect(30, 40, 240, 75)
        page.add_widget(widget)
        src = self.root / "form.pdf"
        doc.save(src)
        doc.close()

        self.assertIn("Visitor", self.run_op("fields", files=[src])["note"])
        self.run_op("fill", {"name": "Visitor", "text": "Sample Reader"}, [src])
        filled = self.root / "filled.pdf"
        shutil.copy(self.out, filled)
        with pdf.open(filled) as doc:
            self.assertEqual(doc[0].first_widget.field_value, "Sample Reader")

        self.run_op("flatten", files=[filled])
        with pdf.open(self.out) as doc:
            self.assertIsNone(doc[0].first_widget)
            self.assertIn("Sample Reader", doc[0].get_text())

    def test_print_layout(self):
        self.assertEqual(self.run_op("print")["pages"], 1)
        with pdf.open(self.out) as doc:
            text = doc[0].get_text()
            self.assertIn("Field Notes", text)
            self.assertIn("The afternoon count", text)

    def test_clickable_spans(self):
        result = engine.page_data(self.a, 1, "spans", None, 1)
        idx = result["spans"].index("Field Notes")
        self.assertTrue(all(0 < coord < 1 for coord in result["regions"][idx]))
