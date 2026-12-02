"""Conservative strict-mode editing for horizontal Base-14 text spans."""
import math
import pymupdf as pdf
from PIL import Image, ImageChops, ImageDraw

FONTS = {
    pdf.Font(code).name: code
    for code in ("helv", "hebo", "heit", "hebi", "tiro", "tibo", "tiit", "tibi", "cour", "cobo", "coit", "cobi")
}


def spans(page):
    for block in page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                yield line, span


def image(page):
    pm = page.get_pixmap(matrix=pdf.Matrix(1.5, 1.5), alpha=False)
    return Image.frombytes("RGB", (pm.width, pm.height), pm.samples)


def replace(doc, args):
    """Replace one unique Base-14 span and verify no unrelated text or pixels changed."""
    index = args["page"] - 1
    if not 0 <= index < len(doc):
        raise ValueError("The selected page does not exist.")
    page = doc[index]
    if page.rotation or page.cropbox_position != pdf.Point(0, 0):
        raise ValueError("This page cannot be edited in place because it is rotated or cropped.")

    matches = [(line, s) for line, s in spans(page) if s["text"] == args["old"]]
    if len(matches) != 1:
        raise ValueError("Select one unique text phrase on this page. Scanned text cannot be edited directly.")

    line, span = matches[0]
    box = pdf.Rect(span["bbox"])
    font_code = FONTS.get(span["font"])
    resources = [f for f in page.get_fonts() if f[3] == span["font"]]
    if (
        font_code is None
        or not resources
        or any(f[1] != "n/a" or f[2] != "Type1" or f[5] not in ("WinAnsiEncoding", "StandardEncoding", "") for f in resources)
        or tuple(line["dir"]) != (1, 0)
        or span.get("alpha", 255) != 255
    ):
        raise ValueError("This font or text style cannot be edited in place.")

    new_text = args["new"]
    if new_text == args["old"] or not new_text.isascii() or not new_text.isprintable():
        raise ValueError("Enter different standard text characters to replace this text.")

    size = span["size"]
    width = pdf.get_text_length(new_text, fontname=font_code, fontsize=size)
    if width > box.width + 0.15 and args.get("mode") == "smart fit":
        size = math.floor(size * box.width / width * 100) / 100
        if size < span["size"] * 0.92:
            raise ValueError("The new text is too long to fit, even when scaled slightly.")
        width = pdf.get_text_length(new_text, fontname=font_code, fontsize=size)

    orig_width = pdf.get_text_length(span["text"], fontname=font_code, fontsize=span["size"])
    if width > box.width + 0.15 or not math.isclose(orig_width, box.width, abs_tol=0.35):
        raise ValueError("The new text does not fit in the original space.")

    for _, other in spans(page):
        if other is not span and other["text"] != span["text"] and not (box & pdf.Rect(other["bbox"])).is_empty:
            raise ValueError("This edit overlaps nearby text.")
    if next(page.annots() or iter(()), None) is not None or page.first_widget or page.get_links():
        raise ValueError("Cannot edit text on pages that contain links, forms, or annotations.")
    if any(box.intersects(pdf.Rect(i["bbox"])) for i in page.get_image_info()) or any(
        box.intersects(d["rect"]) for d in page.get_drawings()
    ):
        raise ValueError("This text overlaps an image or graphic.")

    prior = image(page)
    before = [item["text"] for _, item in spans(page)]
    color = pdf.sRGB_to_pdf(span["color"])

    page.add_redact_annot(box, fill=False, cross_out=False)
    page.apply_redactions(images=0, graphics=0, text=0)
    page.insert_text(span["origin"], new_text, fontname=font_code, fontsize=size, color=color)

    page = doc.reload_page(page)
    after = [item["text"] for _, item in spans(page)]
    expected = before.copy()
    expected.remove(span["text"])
    expected.append(new_text)
    if sorted(expected) != sorted(after):
        raise ValueError("Text verification failed. The original file is unchanged.")

    diff = ImageChops.difference(prior, image(page))
    if not diff.getbbox():
        raise ValueError("No visible change could be verified.")
    ImageDraw.Draw(diff).rectangle(
        (
            math.floor(box.x0 * 1.5) - 2,
            math.floor(box.y0 * 1.5) - 2,
            math.ceil(box.x1 * 1.5) + 2,
            math.ceil(box.y1 * 1.5) + 2,
        ),
        fill=(0, 0, 0),
    )
    if diff.getbbox():
        raise ValueError("Unexpected visual changes occurred outside the edited text.")

    return (
        f"Page {index + 1}: replaced one span in {span['font']} at {size:g} pt "
        f"(original {span['size']:g} pt). Verified text and pixels outside the edit."
    )
