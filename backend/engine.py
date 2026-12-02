"""Local PDF operations invoked inside bounded child processes."""
import csv
import io
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pymupdf as pdf
from PIL import Image, ImageOps

from . import formatlock
from .catalog import Step

MAX_PAGES = 300
MAX_BYTES = 48 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 24_000_000

SEARCH_STOPWORDS = {
    "what", "where", "which", "this", "that", "does", "with", "from", "find",
    "page", "pages", "about", "tell", "have", "show", "document", "the",
    "are", "and", "for", "say", "says", "summarize", "summary", "give",
    "how", "can", "you",
}


def readable_text(page):
    return page.get_text("text", flags=pdf.TEXTFLAGS_TEXT & ~pdf.TEXT_PRESERVE_LIGATURES, sort=True)


def page_list(raw, count):
    text = str(raw).strip().lower()
    if text == "all":
        return list(range(count))

    pages = []
    for bit in text.split(","):
        item = bit.strip().replace("last", str(count))
        match = re.fullmatch(r"(\d+)(?:\s*[-–]\s*(\d+))?", item)
        if not match:
            raise ValueError("Use page numbers and ranges, for example 1, 3-5.")
        first = int(match[1])
        last = int(match[2] or match[1])
        if first < 1 or last > count or first > last:
            raise ValueError(f"The selected page does not exist. This PDF has {count} page(s).")
        pages.extend(range(first - 1, last))
        if len(pages) > MAX_PAGES:
            raise ValueError("Too many pages selected.")

    if len(set(pages)) != len(pages):
        raise ValueError("Page ranges overlap. Use Duplicate pages to make copies.")
    return pages


def checked(path):
    doc = pdf.open(path)
    if not doc.is_pdf:
        raise ValueError("Please upload a valid PDF file.")
    if doc.needs_pass:
        raise ValueError("This PDF is password-protected.")
    if not 0 < len(doc) <= MAX_PAGES:
        raise ValueError(f"Please choose a PDF with 1 to {MAX_PAGES} pages.")
    for page in doc:
        if min(page.rect.width, page.rect.height) < 1 or max(page.rect.width, page.rect.height) > 3000:
            raise ValueError("This PDF's page size is outside supported limits.")
    return doc


def pix(page, scale=1, edge=1800):
    bounded = min(scale, edge / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pdf.Matrix(bounded, bounded), alpha=False)


def info(doc):
    return dict(pages=len(doc), signed=doc.get_sigflags() > 0, repaired=doc.is_repaired)


def make_pdf(doc):
    return doc.tobytes(garbage=4, deflate=True, use_objstms=1)


def import_file(src, dst):
    with open(src, "rb") as stream:
        header = stream.read(1024)
    if b"%PDF-" in header:
        doc = checked(src)
        shutil.copyfile(src, dst)
        return info(doc) | {"converted": False}

    with Image.open(src) as image:
        if image.format not in ("JPEG", "PNG", "WEBP") or image.width * image.height > 24_000_000:
            raise ValueError("Upload a PDF, JPEG, PNG, or WebP within the image size limit.")
        rgba = ImageOps.exif_transpose(image).convert("RGBA")
        canvas = Image.new("RGB", rgba.size, "white")
        canvas.paste(rgba, mask=rgba.getchannel("A"))
        buffer = io.BytesIO()
        canvas.save(buffer, "JPEG", quality=93)

        doc = pdf.open()
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=buffer.getvalue(), keep_proportion=True)
        Path(dst).write_bytes(make_pdf(doc))
        return info(doc) | {"converted": True}


def is_blank(page):
    if page.first_annot or page.first_widget or page.get_links() or page.get_text().strip():
        return False
    # Conservative check: white raster plus no drawing paths or embedded images.
    return not page.get_drawings() and not page.get_image_info() and min(pix(page, 0.5).samples) == 255


def compress(doc, args):
    input_size = len(doc.tobytes()) if not doc.name else Path(doc.name).stat().st_size
    lossless = make_pdf(doc)
    candidates = [lossless]
    if doc.name:
        candidates.append(Path(doc.name).read_bytes())
    best = min(candidates, key=len)

    limit = int(args["kb"] * 1000) if args.get("kb") else None
    presets = {
        "lossless": [],
        "balanced": [(180, 82), (144, 73)],
        "strong": [(150, 75), (110, 60), (85, 45)],
    }
    if not limit or len(best) > limit:
        for dpi, quality in presets[args["preset"]]:
            with pdf.open(stream=lossless, filetype="pdf") as attempt:
                attempt.rewrite_images(dpi_threshold=dpi + 10, dpi_target=dpi, quality=quality)
                trial = make_pdf(attempt)
            if len(trial) < len(best):
                best = trial
            if limit and len(best) <= limit:
                break

    note = f"{input_size:,} → {len(best):,} bytes."
    if limit:
        if len(best) <= limit:
            note += f" Target {limit:,} bytes met."
        else:
            note += f" Target {limit:,} bytes not met without further reducing quality."
    return best, note, {
        "input_size": input_size,
        "target_bytes": limit,
        "target_met": (len(best) <= limit) if limit else None,
    }


def export(doc, args, out, op):
    chosen = page_list(args.get("pages", "all"), len(doc))
    fmt = "split" if op == "split" else args["format"]

    if fmt == "txt":
        Path(out).write_text("\n\f\n".join(readable_text(doc[i]) for i in chosen), encoding="utf8")
        return "txt"

    if fmt == "csv":
        count = 0
        with Path(out).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["page", "table", "row", "cells..."])
            for page_idx in chosen:
                for table_idx, table in enumerate(doc[page_idx].find_tables().tables, 1):
                    for row_idx, row in enumerate(table.extract(), 1):
                        # Prefix formula characters so spreadsheet apps do not evaluate extracted cells.
                        safe_cells = [
                            ("'" + val if val.lstrip().startswith(("=", "+", "-", "@")) else val)
                            if isinstance(val, str)
                            else val
                            for val in row
                        ]
                        writer.writerow([page_idx + 1, table_idx, row_idx, *safe_cells])
                        count += 1
        if not count:
            raise ValueError("No tables were found in the chosen pages.")
        return "csv"

    if fmt == "docx":
        from docx import Document

        word_doc = Document()
        for idx, page_idx in enumerate(chosen):
            if idx:
                word_doc.add_page_break()
            for line in readable_text(doc[page_idx]).splitlines():
                word_doc.add_paragraph(line)
        word_doc.save(out)
        return "docx"

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        for page_idx in chosen:
            if fmt == "split":
                with pdf.open() as single:
                    single.insert_pdf(doc, from_page=page_idx, to_page=page_idx)
                    archive.writestr(f"page-{page_idx + 1:03}.pdf", make_pdf(single))
            else:
                archive.writestr(f"page-{page_idx + 1:03}.{fmt}", pix(doc[page_idx], 1.7).tobytes(fmt))
            if archive.fp.tell() > MAX_BYTES:
                raise ValueError("Export exceeds the local size limit. Pick fewer pages.")
    return "zip"


def _list_fields(doc, out):
    fields = [f"Page {i + 1}: {w.field_name} ({w.field_type_string})" for i, p in enumerate(doc) for w in p.widgets()]
    note = "\n".join(fields) or "No fillable form fields found."
    Path(out).write_text(note, encoding="utf8")
    return dict(ext="txt", pages=len(doc), note=note[:1500])


def _check_submission(doc, source_path, args, out):
    goal = pdf.paper_rect(args["paper"])
    goal_dims = sorted([round(goal.width), round(goal.height)])
    goal_exact = sorted([goal.width, goal.height])

    mismatches = []
    for idx, page in enumerate(doc):
        page_dims = sorted([round(page.rect.width), round(page.rect.height)])
        page_exact = sorted([page.rect.width, page.rect.height])
        if page_dims != goal_dims and max(abs(x - y) for x, y in zip(page_exact, goal_exact)) > 2:
            mismatches.append(idx + 1)

    size = Path(source_path).stat().st_size
    size_status = "PASS" if size <= 1000 * args["size_kb"] else "FAIL"
    count_status = "PASS" if len(doc) <= args["max_pages"] else "FAIL"
    dim_status = f"FAIL on pages {mismatches}" if mismatches else "PASS"
    note = (
        f"PDF format check: PASS. Size: {size_status} ({size:,} bytes, max {args['size_kb'] * 1000:,}). "
        f"Page count: {count_status} ({len(doc)}, max {args['max_pages']}). "
        f"{args['paper']} size: {dim_status}."
    )
    Path(out).write_text(note, encoding="utf8")
    return dict(ext="txt", pages=len(doc), note=note)


def _split_by_size(doc, args, out):
    limit = args["size_kb"] * 1000
    start = 0
    parts = 0

    def slice_bytes(lo, hi):
        with pdf.open() as chunk:
            chunk.insert_pdf(doc, from_page=lo, to_page=hi)
            return make_pdf(chunk)

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        while start < len(doc):
            end = start
            chosen = slice_bytes(start, start)
            if len(chosen) > limit:
                raise ValueError(f"Page {start + 1} alone exceeds the requested limit.")
            lo = start + 1
            hi = len(doc) - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                candidate = slice_bytes(start, mid)
                if len(candidate) <= limit:
                    end = mid
                    chosen = candidate
                    lo = mid + 1
                else:
                    hi = mid - 1
            archive.writestr(f"pages-{start + 1:03}-{end + 1:03}.pdf", chosen)
            start = end + 1
            parts += 1
    return dict(ext="zip", pages=len(doc), note=f"Saved {parts} PDF parts under {limit:,} bytes each.")


def _inspect_health(doc, out):
    blank_pages = []
    no_text_pages = []
    sizes = set()
    for idx, page in enumerate(doc):
        if is_blank(page):
            blank_pages.append(idx + 1)
        if not page.get_text().strip():
            no_text_pages.append(idx + 1)
        sizes.add((round(page.rect.width), round(page.rect.height)))

    note = (
        f"{len(doc)} pages. {len(sizes)} page size(s). "
        f"Blank pages: {blank_pages or 'none'}. "
        f"Pages without text: {no_text_pages or 'none'}. "
        f"Signature flags: {doc.get_sigflags()}. "
        f"Repaired on open: {doc.is_repaired}."
    )
    Path(out).write_text(note, encoding="utf8")
    return dict(ext="txt", pages=len(doc), note=note)


def _select_pages(doc, op, pages, args):
    if op == "reorder" and sorted(pages) != list(range(len(doc))):
        raise ValueError("Reorder must list every page once.")
    if op == "reverse":
        selected = list(reversed(pages))
    elif op == "delete":
        selected = [i for i in range(len(doc)) if i not in pages]
    elif op == "duplicate":
        selected = [i for i in range(len(doc)) for _ in range(2 if i in pages else 1)]
    elif op == "match":
        needle = args["text"].casefold()
        selected = [i for i in range(len(doc)) if needle in readable_text(doc[i]).casefold()]
    elif op == "unblank":
        selected = [i for i, page in enumerate(doc) if not is_blank(page)]
    else:
        selected = pages

    if not selected or len(selected) > MAX_PAGES:
        raise ValueError("This change would leave an empty or oversized PDF.")
    doc.select(selected)


def _fill_form_field(doc, args):
    hits = [(i, w.xref) for i, page in enumerate(doc) for w in page.widgets() if w.field_name == args["name"]]
    if len(hits) != 1:
        raise ValueError("Field name not found or matches more than one field. Run List form fields first.")
    page_idx, xref = hits[0]
    page = doc[page_idx]
    widget = page.load_widget(xref)
    if widget.field_type != pdf.PDF_WIDGET_TYPE_TEXT or widget.field_flags & 1:
        raise ValueError("Only editable text fields can be filled.")
    if widget.text_maxlen and len(args["text"]) > widget.text_maxlen:
        raise ValueError("Value is longer than this field allows.")
    widget.field_value = args["text"]
    widget.update()
    reloaded = doc.reload_page(page)
    if reloaded.load_widget(xref).field_value != args["text"]:
        raise ValueError("Could not save the updated field value.")
    return "Updated field value. Check the preview before saving."


def _arrange_print_sheets(doc, pages, args):
    per_sheet = int(args["per"])
    cols = 2 if per_sheet == 4 else 1
    rows = 2
    paper = pdf.paper_rect("A4")
    outdoc = pdf.open()
    for offset in range(0, len(pages), per_sheet):
        sheet = outdoc.new_page(width=paper.width, height=paper.height)
        for slot, page_idx in enumerate(pages[offset:offset + per_sheet]):
            x = slot % cols * paper.width / cols
            y = slot // cols * paper.height / rows
            cell = pdf.Rect(x + 8, y + 8, x + paper.width / cols - 8, y + paper.height / rows - 8)
            sheet.show_pdf_page(cell, doc, page_idx)
    return outdoc, "Print layout created. Interactive fields and links are removed."


def _resize_pages(doc, args):
    output = pdf.open()
    rect = pdf.paper_rect(args["paper"])
    for idx, page in enumerate(doc):
        if page.first_widget or page.first_annot or page.get_links():
            raise ValueError("Cannot resize pages that contain links, forms, or comments.")
        target = output.new_page(width=rect.width, height=rect.height)
        target.show_pdf_page(target.rect, doc, idx)
    return output, f"Fitted pages to {args['paper']}."


def _stamp_pages(doc, pages, op, args):
    for idx in pages:
        page = doc[idx]
        if page.rotation:
            raise ValueError("Rotate pages upright before adding text.")
        if op == "numbers":
            label = str(idx + 1)
            x = (page.rect.width - pdf.get_text_length(label, fontsize=10)) / 2
            page.insert_text((x, page.rect.height - 12), label, fontsize=10, color=(0.28, 0.28, 0.32))
        else:
            label = args["text"]
            if not label.isascii() or not label.isprintable():
                raise ValueError("Watermark text supports printable ASCII characters.")
            size = min(52, (page.rect.width * 0.8) / max(pdf.get_text_length(label, fontsize=1), 0.1))
            if size < 8:
                raise ValueError("Watermark text is too long to fit clearly.")
            x = (page.rect.width - pdf.get_text_length(label, fontsize=size)) / 2
            page.insert_text((x, page.rect.height / 2), label, fontsize=size, color=(0.3, 0.28, 0.55), fill_opacity=0.24)


def _run_ocr(doc):
    if not shutil.which("tesseract"):
        raise ValueError("Install Tesseract with English language data to recognize scanned text.")
    added = 0
    for page in doc:
        if page.get_text().strip() or is_blank(page):
            continue
        pm = pix(page, 2, 2200)
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "tsv"],
            input=pm.tobytes("png"),
            capture_output=True,
            timeout=30,
        )
        if result.returncode:
            raise ValueError("Tesseract could not read this page. Check English language data.")
        for row in csv.DictReader(io.StringIO(result.stdout.decode("utf8")), delimiter="\t", quoting=csv.QUOTE_NONE):
            word = (row.get("text") or "").strip()
            if not word or not word.isascii() or float(row["conf"]) < 35:
                continue
            x = int(row["left"]) * page.rect.width / pm.width
            y = (int(row["top"]) + int(row["height"])) * page.rect.height / pm.height
            box_w = int(row["width"]) * page.rect.width / pm.width
            fs = min(int(row["height"]) * page.rect.height / pm.height, box_w / max(pdf.get_text_length(word, fontsize=1), 0.1))
            if fs > 0 and not page.rotation:
                page.insert_text((x, y), word, fontsize=fs, render_mode=3)
                added += 1
    if added == 0:
        raise ValueError("No readable text found. Use an upright English scan.")
    return f"Added {added} searchable words. Check accuracy before saving."


def perform(sources, step, out):
    """Execute one validated tool operation and verify the resulting output."""
    validated = Step.model_validate(step)
    op, args = validated.op, validated.args
    doc = checked(sources[0])
    note = ""
    pages = page_list(args.get("pages", "all"), len(doc))

    if op in ("split", "export"):
        ext = export(doc, args, out, op)
        extra = " Word export keeps extracted text only." if ext == "docx" else ""
        return dict(ext=ext, pages=len(pages), note=f"Exported {len(pages)} page(s).{extra}")
    if op == "fields":
        return _list_fields(doc, out)
    if op == "submission":
        return _check_submission(doc, sources[0], args, out)
    if op == "split_size":
        return _split_by_size(doc, args, out)
    if op == "health":
        return _inspect_health(doc, out)

    if op == "merge":
        if len(sources) < 2:
            raise ValueError("Pick at least two PDFs to merge.")
        for src in sources[1:]:
            with checked(src) as other:
                if len(doc) + len(other) > MAX_PAGES:
                    raise ValueError("Merged PDF exceeds the page limit.")
                doc.insert_pdf(other)
        note = "Merged files in order."
    elif op in ("extract", "reorder", "reverse", "delete", "duplicate", "match", "unblank"):
        _select_pages(doc, op, pages, args)
    elif op == "fill":
        note = _fill_form_field(doc, args)
    elif op == "flatten":
        if doc.get_sigflags() > 0:
            raise ValueError("Signed forms cannot be locked by this tool.")
        doc.bake(annots=False, widgets=True)
    elif op == "print":
        doc, note = _arrange_print_sheets(doc, pages, args)
    elif op == "insert":
        if len(sources) != 2 or args["page"] > len(doc):
            raise ValueError("Pick two files and a valid insertion page.")
        with checked(sources[1]) as src:
            keep = page_list(args["source_pages"], len(src))
            if len(doc) + len(keep) > MAX_PAGES:
                raise ValueError("Output exceeds the page limit.")
            src.select(keep)
            doc.insert_pdf(src, start_at=args["page"])
    elif op == "crop":
        margin = args["margin"]
        for idx in pages:
            page = doc[idx]
            rect = page.cropbox
            if min(rect.width, rect.height) <= 2 * margin:
                raise ValueError("Trim size leaves no visible page area.")
            page.set_cropbox(pdf.Rect(rect.x0 + margin, rect.y0 + margin, rect.x1 - margin, rect.y1 - margin))
        note = "Trimmed visible page edges."
    elif op == "highlight":
        hits = 0
        for idx in pages:
            page = doc[idx]
            matches = page.search_for(args["text"], quads=True)
            if matches:
                page.add_highlight_annot(matches)
                hits += len(matches)
        if not hits:
            raise ValueError("No matching text found on the chosen pages.")
        note = f"Highlighted {hits} matching spot(s)."
    elif op == "rotate":
        angle = int(args["angle"])
        for idx in pages:
            page = doc[idx]
            page.set_rotation((page.rotation + angle) % 360)
    elif op == "blank":
        if args["page"] > len(doc) or len(doc) >= MAX_PAGES:
            raise ValueError("Pick an existing page within the size limit.")
        rect = doc[args["page"] - 1].rect
        doc.new_page(pno=args["page"], width=rect.width, height=rect.height)
    elif op == "resize":
        doc, note = _resize_pages(doc, args)
    elif op == "edit":
        note = formatlock.replace(doc, args)
    elif op in ("numbers", "watermark"):
        _stamp_pages(doc, pages, op, args)
    elif op == "metadata":
        doc.set_metadata({})
        doc.del_xml_metadata()
        note = "Removed hidden file details."
    elif op == "gray":
        doc.rewrite_images(set_to_gray=True)
        note = "Converted color images to black and white."
    elif op == "ocr":
        note = _run_ocr(doc)
    elif op != "compress":
        raise ValueError("Unsupported tool.")

    extra = {}
    if op == "compress":
        result, note, extra = compress(doc, args)
    else:
        result = make_pdf(doc)
    if len(result) > MAX_BYTES:
        raise ValueError("The output file exceeds the 48 MB limit.")
    Path(out).write_bytes(result)
    with checked(out) as check:
        if len(check) != len(doc):
            raise ValueError("Unable to verify the saved PDF pages.")
        for page in check:
            pix(page, 0.15, 220)
        payload = dict(ext="pdf", pages=len(check), note=(note + " " if note else "") + "Saved and checked every page.")
        payload.update({k: v for k, v in extra.items() if v is not None})
        return payload


def page_data(src, n, mode, out, scale):
    doc = checked(src)
    if n < 1 or n > len(doc):
        raise ValueError("The selected page does not exist.")
    page = doc[n - 1]
    if mode == "preview":
        Path(out).write_bytes(pix(page, scale).tobytes("png"))
        return {}
    spans = [span for _, span in formatlock.spans(page)][:500]

    def bounds(span):
        rect = pdf.Rect(span["bbox"]) * page.rotation_matrix
        return [
            rect.x0 / page.rect.width,
            rect.y0 / page.rect.height,
            rect.width / page.rect.width,
            rect.height / page.rect.height,
        ]

    return dict(
        spans=[span["text"] for span in spans],
        regions=[bounds(span) for span in spans],
        width=page.rect.width,
        height=page.rect.height,
    )


def search(src, query):
    doc = checked(src)
    terms = set(re.findall(r"\w+", query.casefold())) - SEARCH_STOPWORDS
    results = []
    summary = bool(re.search(r"\b(summary|summarize|overview|key points)\b", query, re.I))
    for page_idx, page in enumerate(doc):
        blocks = page.get_text("blocks", flags=pdf.TEXTFLAGS_BLOCKS & ~pdf.TEXT_PRESERVE_LIGATURES, sort=True)
        for block in blocks:
            snippet = " ".join(block[4].split())[:1600]
            tokens = set(re.findall(r"\w+", snippet.casefold()))
            score = len(terms & tokens)
            if snippet and (score or summary):
                results.append((score if not summary else min(len(snippet), 200), page_idx + 1, snippet[:600]))
    results.sort(key=lambda item: (-item[0], item[1]))
    return {"results": [{"page": page_num, "text": text} for _, page_num, text in results[:5]], "mode": "excerpts"}
