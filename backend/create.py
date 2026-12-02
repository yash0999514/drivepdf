"""Local document generation and password-protected export."""
from html import escape
import secrets
import pymupdf as pdf
from .engine import checked

TEMPLATES = {"Report": "Report", "Letter": "Letter", "Study notes": "Study notes"}


def compose(out, title, body, template):
    """Render structured HTML text into an A4 PDF and verify page count."""
    if template not in TEMPLATES:
        raise ValueError("Choose an available style.")
    paragraphs = [escape(p).replace("\n", "<br>") for p in body.strip().split("\n\n") if p.strip()]
    if not title.strip() or not paragraphs:
        raise ValueError("Enter a title and some text.")

    css = (
        "body{font-family:sans-serif;font-size:11pt;color:#23232e;line-height:1.5}"
        "h1{font-size:26pt;color:#40377b;margin-top:6pt}"
        "small{color:#616176}"
        "p{margin-bottom:10pt}"
    )
    html = f"<small>{TEMPLATES[template].upper()}</small><h1>{escape(title)}</h1>" + "".join(
        f"<p>{p}</p>" for p in paragraphs
    )
    story = pdf.Story(html=html, user_css=css)
    writer = pdf.DocumentWriter(str(out))
    rect = pdf.paper_rect("A4")
    try:
        for _ in range(100):
            device = writer.begin_page(rect)
            remaining, _ = story.place(rect + (50, 54, -50, -54))
            story.draw(device)
            writer.end_page()
            if not remaining:
                break
        else:
            raise ValueError("Text exceeds the page limit for generated PDFs.")
    finally:
        writer.close()

    with checked(out) as check:
        return {"pages": len(check)}


def protect(src, out, password):
    """Encrypt a copy of a PDF with AES-256 and verify it opens with the given password."""
    if len(password) < 8 or len(password) > 40 or not password.isascii():
        raise ValueError("Use an 8–40 character ASCII password.")
    with checked(src) as doc:
        doc.save(
            str(out),
            garbage=4,
            deflate=True,
            encryption=pdf.PDF_ENCRYPT_AES_256,
            owner_pw=secrets.token_hex(16),
            user_pw=password,
            permissions=int(doc.permissions),
        )
    with pdf.open(out) as verified:
        if not verified.needs_pass or not verified.authenticate(password):
            raise ValueError("Password protection check failed.")
    return {"verified": True}
