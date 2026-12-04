"""Exercise the running local website using isolated Chromium browser contexts."""
import argparse
import os
from pathlib import Path
import tempfile
import uuid
import zipfile
import pymupdf as pdf
from playwright.sync_api import sync_playwright, expect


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
    return a, b


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:3000")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        a, b = write_fixtures(Path(tmp))
        executable = os.getenv("DRIVEPDF_CHROMIUM")
        browser = pw.chromium.launch(executable_path=executable)
        context = browser.new_context(viewport={"width": 1440, "height": 1024}, accept_downloads=True)
        page = context.new_page()
        page.set_default_timeout(18000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(args.url)
        email = f"smoke-{uuid.uuid4().hex[:8]}@example.com"
        password = "simple-pass-123"
        page.get_by_role("tablist").get_by_role("button", name="Create account", exact=True).click()
        page.get_by_label("Name").fill("Smoke Tester")
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill(password)
        page.locator("#auth-form").get_by_role("button", name="Create account").click()
        expect(page.get_by_role("heading", name="Quick tools")).to_be_visible()
        page.get_by_role("button", name="Settings", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_role("heading", name="Settings")).to_be_visible()
        expect(dialog.get_by_role("button", name="Switch theme")).to_be_visible()
        expect(dialog.get_by_text("Gemini", exact=False)).to_have_count(0)
        dialog.get_by_role("button", name="Close").click()
        if args.screenshots:
            args.screenshots.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=args.screenshots / "dashboard.png")
        page.locator("#uploads").set_input_files([a, b])
        expect(page.get_by_role("heading", name="Document chat")).to_be_visible()
        page.get_by_label("Your message", exact=True).fill("Merge PDFs then add page numbers")
        page.get_by_label("Send message", exact=True).click()
        save_btn = page.get_by_role("button", name="Save changes", exact=True)
        expect(save_btn).to_be_visible()
        with page.expect_download() as info:
            page.locator(".jobbox").get_by_role("link", name="Download").click()
        out = Path(tmp) / "merged.pdf"
        info.value.save_as(out)
        with pdf.open(out) as doc:
            assert len(doc) == 3 and "Field Notes" in doc[0].get_text() and "Reading List" in doc[2].get_text()
        save_btn.click()
        expect(page.get_by_text("Saved to version history", exact=True)).to_be_visible()
        expect(page.get_by_text("Working on it...", exact=False)).to_have_count(0)
        page.get_by_role("button", name="Versions", exact=True).click()
        page.locator(".job-row").filter(has_text="Original").get_by_role("button", name="Restore").click()
        expect(page.get_by_text("Version restored.", exact=True)).to_be_visible()
        page.get_by_label("Your message", exact=True).fill('Replace "Field Notes" with "Lab Notes" on page 1')
        page.get_by_label("Send message", exact=True).click()
        expect(save_btn).to_be_visible()
        page.locator(".jobbox").get_by_role("button", name="Compare").click()
        expect(page.get_by_text("Original file", exact=True)).to_be_visible()
        if args.screenshots:
            page.screenshot(path=args.screenshots / "compare.png")
        with page.expect_download() as info:
            page.locator(".jobbox").get_by_role("link", name="Download").click()
        info.value.save_as(out)
        with pdf.open(out) as doc:
            assert "Lab Notes" in doc[0].get_text() and "Field Notes" not in doc[0].get_text()
        page.get_by_role("button", name="Discard", exact=True).click()
        page.get_by_label("Your message", exact=True).fill("Compress below 0.01 KB")
        page.get_by_label("Send message", exact=True).click()
        expect(page.get_by_text("Could not reach", exact=False)).to_be_visible()
        save_btn.click()
        expect(page.get_by_text("Saved to version history", exact=True)).to_be_visible()
        page.get_by_label("Your message", exact=True).fill("Split PDF")
        page.get_by_label("Send message", exact=True).click()
        expect(page.get_by_text("Your file is ready", exact=True)).to_be_visible()
        with page.expect_download() as info:
            page.locator(".jobbox").get_by_role("link", name="Download").click()
        z = Path(tmp) / "export.zip"
        info.value.save_as(z)
        with zipfile.ZipFile(z) as archive:
            assert len(archive.namelist()) == 2
        page.locator("nav").get_by_role("button", name="All tools").click()
        page.get_by_label("Search tools", exact=True).fill("crop")
        expect(page.get_by_role("button", name="Crop Margins", exact=False)).to_be_visible()
        page.get_by_label("Switch theme").click()
        assert "dark" in page.locator("body").get_attribute("class")
        page.get_by_label("Sign out").click()
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        page.get_by_label("Email").fill(email)
        page.get_by_label("Password").fill(password)
        page.locator("#auth-form").get_by_role("button", name="Sign in").click()
        expect(page.get_by_role("heading", name="Quick tools")).to_be_visible()

        mobile = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        m = mobile.new_page()
        m.goto(args.url)
        m.get_by_label("Email").fill(email)
        m.get_by_label("Password").fill(password)
        m.locator("#auth-form").get_by_role("button", name="Sign in").click()
        expect(m.get_by_role("heading", name="Quick tools")).to_be_visible()
        assert m.locator("body").evaluate("(b)=>b.scrollWidth<=window.innerWidth")
        m.locator("#main .file-open").filter(has_text="field-notes").click()
        m.locator(".mobtabs").get_by_role("button", name="Preview").click()
        expect(m.get_by_label("PDF preview")).to_be_visible()
        m.get_by_role("button", name="Next page").click()
        expect(m.get_by_label("Page number")).to_have_value("2")
        assert m.locator("body").evaluate("(b)=>b.scrollWidth<=window.innerWidth")
        assert not errors, errors
        browser.close()
    print("PASS: signup, login, logout, upload, direct chat actions, merge, numbering, download, restore, strict edit, compare, discard, target check, split, search, theme, mobile preview.")


if __name__ == "__main__":
    main()
