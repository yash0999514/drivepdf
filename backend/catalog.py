"""The single operation registry used by the planner, UI, and PDF worker."""
from pydantic import BaseModel, ConfigDict, Field, model_validator


def field(name, label, kind="text", default="", *, labels=None, advanced=False, **kwargs):
    data = dict(name=name, label=label, kind=kind, default=default, advanced=advanced, **kwargs)
    if labels:
        data["labels"] = labels
    return data


PAGES = field("pages", "Pages", default="all", hint="Use all, last, or numbers like 1, 3-5", advanced=True)
PAGES_PRIMARY = field("pages", "Pages", default="all", hint="Use all, last, or numbers like 1, 3-5")
RANGE = field("pages", "Pages", default="1", hint="For example: 1, 3-5, or last")
TARGET = field("kb", "Target file size in KB (optional)", "number", "", min=0.001, max=100000)
PAGE_SIZES = field("paper", "Paper size", "select", "A4", choices=["A4", "A3", "Letter"])
TOOLS = {}


def tool(key, title, desc, group, icon, fields=(), *, action=None, progress=None, multi=False, terminal=False):
    TOOLS[key] = dict(
        id=key,
        title=title,
        description=desc,
        group=group,
        icon=icon,
        action=action or title,
        progress=progress or f"{title}...",
        fields=list(fields),
        multi=multi,
        terminal=terminal,
    )


tool(
    "compress",
    "Compress PDF",
    "Reduce PDF file size.",
    "Optimize",
    "compress",
    [
        field(
            "preset",
            "Compression level",
            "select",
            "balanced",
            choices=["lossless", "balanced", "strong"],
            labels={
                "lossless": "Low — Best quality",
                "balanced": "Balanced — Recommended",
                "strong": "High — Smallest file size",
            },
        ),
        TARGET,
    ],
    action="Compress PDF",
    progress="Compressing PDF...",
)
tool(
    "merge",
    "Merge PDFs",
    "Combine multiple PDFs into one file.",
    "Organize",
    "merge",
    action="Merge PDFs",
    progress="Merging PDFs...",
    multi=True,
)
tool(
    "edit",
    "Edit PDF",
    "Replace text on a page while keeping the original look.",
    "Edit",
    "edit",
    [
        field("page", "Page", "number", 1, min=1, max=300),
        field("old", "Text to replace"),
        field("new", "New text"),
        field(
            "mode",
            "Text fit",
            "select",
            "strict",
            choices=["strict", "smart fit"],
            labels={
                "strict": "Keep exact font size",
                "smart fit": "Shrink slightly if needed (up to 8%)",
            },
            advanced=True,
        ),
    ],
    action="Save Changes",
    progress="Saving changes...",
)
tool(
    "export",
    "Convert PDF",
    "Save pages as Word, text, images, or tables.",
    "Convert",
    "convert",
    [
        field(
            "format",
            "Output format",
            "select",
            "txt",
            choices=["txt", "png", "jpg", "docx", "csv"],
            labels={
                "txt": "Plain text (.txt)",
                "docx": "Word document (.docx)",
                "png": "PNG images (.zip)",
                "jpg": "JPEG images (.zip)",
                "csv": "Detected tables (.csv)",
            },
        ),
        PAGES,
    ],
    action="Convert PDF",
    progress="Converting document...",
    terminal=True,
)
tool(
    "split",
    "Split PDF",
    "Save selected pages as separate PDF files.",
    "Organize",
    "split",
    [PAGES_PRIMARY],
    action="Split PDF",
    progress="Splitting PDF...",
    terminal=True,
)
tool(
    "extract",
    "Extract Pages",
    "Save only the selected pages into a new PDF.",
    "Organize",
    "extract",
    [RANGE],
    action="Extract Pages",
    progress="Extracting pages...",
)
tool(
    "rotate",
    "Rotate Pages",
    "Turn selected pages clockwise.",
    "Organize",
    "rotate",
    [
        field(
            "angle",
            "Rotation",
            "select",
            "90",
            choices=["90", "180", "270"],
            labels={
                "90": "90° clockwise",
                "180": "180°",
                "270": "270° clockwise (90° left)",
            },
        ),
        PAGES,
    ],
    action="Rotate Pages",
    progress="Rotating pages...",
)
tool(
    "delete",
    "Delete Pages",
    "Remove selected pages from the PDF.",
    "Organize",
    "remove",
    [RANGE],
    action="Delete Pages",
    progress="Removing pages...",
)
tool(
    "reorder",
    "Reorder Pages",
    "Arrange pages in a new order.",
    "Organize",
    "sort",
    [field("pages", "New page order", default="2, 1")],
    action="Save Order",
    progress="Saving page order...",
)
tool(
    "duplicate",
    "Duplicate Pages",
    "Insert a copy right after each selected page.",
    "Organize",
    "copy",
    [RANGE],
    action="Duplicate Pages",
    progress="Duplicating pages...",
)
tool(
    "reverse",
    "Reverse Pages",
    "Flip the page order from back to front.",
    "Organize",
    "reverse",
    action="Reverse Pages",
    progress="Reversing pages...",
)
tool(
    "blank",
    "Insert Blank Page",
    "Add a blank page after the chosen page.",
    "Organize",
    "plus",
    [field("page", "Insert after page", "number", 1, min=1, max=300)],
    action="Insert Blank Page",
    progress="Inserting blank page...",
)
tool(
    "unblank",
    "Remove Blank Pages",
    "Remove pages that are completely white.",
    "Organize",
    "remove",
    action="Remove Blank Pages",
    progress="Removing blank pages...",
)
tool(
    "resize",
    "Resize Pages",
    "Fit pages onto standard paper sizes.",
    "Organize",
    "resize",
    [PAGE_SIZES],
    action="Resize Pages",
    progress="Resizing pages...",
)
tool(
    "numbers",
    "Add Page Numbers",
    "Place page numbers at the bottom of each page.",
    "Edit",
    "numbers",
    action="Add Page Numbers",
    progress="Saving changes...",
)
tool(
    "watermark",
    "Add Watermark",
    "Place light text across selected pages.",
    "Edit",
    "stamp",
    [field("text", "Watermark text", default="DRAFT"), PAGES],
    action="Add Watermark",
    progress="Saving changes...",
)
tool(
    "metadata",
    "Remove Hidden Details",
    "Clear author, title, and document metadata.",
    "Privacy",
    "shield",
    action="Remove Details",
    progress="Saving changes...",
)
tool(
    "ocr",
    "Make Text Searchable",
    "Add searchable English text to scanned pages.",
    "Scan",
    "scan",
    action="Recognize Text",
    progress="Recognizing text...",
)
tool(
    "match",
    "Find Matching Pages",
    "Extract pages that contain a specific phrase.",
    "Organize",
    "search",
    [field("text", "Word or phrase")],
    action="Extract Pages",
    progress="Extracting pages...",
)
tool(
    "health",
    "Check Document",
    "Inspect page sizes, text layers, and blank pages.",
    "Inspect",
    "activity",
    action="Check Document",
    progress="Checking document...",
    terminal=True,
)
tool(
    "gray",
    "Grayscale Images",
    "Convert color pictures to black and white.",
    "Optimize",
    "contrast",
    action="Convert Images",
    progress="Converting images...",
)
tool(
    "submission",
    "Check Size & Limits",
    "Check file size, page count, and paper dimensions.",
    "Inspect",
    "check",
    [
        field("size_kb", "Maximum file size (KB)", "number", 500, min=1, max=100000),
        field("max_pages", "Maximum pages", "number", 10, min=1, max=300),
        PAGE_SIZES,
    ],
    action="Check Limits",
    progress="Checking document...",
    terminal=True,
)
tool(
    "split_size",
    "Split by File Size",
    "Split into smaller PDFs under a size limit.",
    "Organize",
    "split",
    [field("size_kb", "Maximum size per file (KB)", "number", 500, min=1, max=48000)],
    action="Split PDF",
    progress="Splitting PDF...",
    terminal=True,
)
tool(
    "crop",
    "Crop Margins",
    "Trim edges of each page by the same amount.",
    "Organize",
    "resize",
    [field("margin", "Trim on each edge (points)", "number", 12, min=1, max=200), PAGES],
    action="Crop Margins",
    progress="Saving changes...",
)
tool(
    "insert",
    "Insert Pages",
    "Add pages from a second PDF into the first.",
    "Organize",
    "plus",
    [
        field("page", "Insert after page in first file", "number", 1, min=1, max=300),
        field("source_pages", "Pages from second file", default="all", advanced=True),
    ],
    action="Insert Pages",
    progress="Saving changes...",
    multi=True,
)
tool(
    "highlight",
    "Highlight Text",
    "Highlight matching words on selected pages.",
    "Edit",
    "edit",
    [field("text", "Text to highlight"), PAGES],
    action="Highlight Text",
    progress="Saving changes...",
)
tool(
    "fields",
    "List Form Fields",
    "Show fillable form field names and pages.",
    "Forms",
    "text",
    action="List Form Fields",
    progress="Checking document...",
    terminal=True,
)
tool(
    "fill",
    "Fill Form Field",
    "Fill in an existing form field by name.",
    "Forms",
    "edit",
    [field("name", "Field name"), field("text", "Field value")],
    action="Save Changes",
    progress="Saving changes...",
)
tool(
    "flatten",
    "Lock Form Fields",
    "Make fillable form fields permanent.",
    "Forms",
    "merge",
    action="Lock Form Fields",
    progress="Saving changes...",
)
tool(
    "print",
    "Print Multiple Pages",
    "Arrange 2 or 4 pages per A4 sheet.",
    "Print",
    "copy",
    [
        field(
            "per",
            "Pages per sheet",
            "select",
            "2",
            choices=["2", "4"],
            labels={"2": "2 pages per sheet", "4": "4 pages per sheet"},
        ),
        PAGES,
    ],
    action="Create Print PDF",
    progress="Converting document...",
)


class Step(BaseModel):
    """Validated workflow step with normalized arguments for a registered tool."""

    model_config = ConfigDict(extra="forbid")
    op: str
    args: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_fields(self):
        spec = TOOLS.get(self.op)
        if not spec:
            raise ValueError("Unable to complete this request. Please choose an available tool.")
        allowed = {f["name"]: f for f in spec["fields"]}
        if set(self.args) - allowed.keys():
            raise ValueError("Please check the entered options and try again.")

        normalized = {}
        for key, spec_field in allowed.items():
            value = self.args.get(key, spec_field["default"])
            if key == "kb" and value in ("", None):
                continue
            if spec_field["kind"] == "number":
                if isinstance(value, bool):
                    raise ValueError(f"Enter a valid {spec_field['label'].lower()}.")
                try:
                    value = float(value) if key == "kb" else int(str(value))
                except ValueError as exc:
                    raise ValueError(f"Enter a valid {spec_field['label'].lower()}.") from exc
                if not spec_field["min"] <= value <= spec_field["max"]:
                    raise ValueError(f"{spec_field['label']} must be between {spec_field['min']} and {spec_field['max']}.")
            else:
                if not isinstance(value, str) or not value.strip() or len(value) > 500:
                    raise ValueError(f"Enter {spec_field['label'].lower()}.")
                if spec_field["kind"] == "select" and value not in spec_field["choices"]:
                    raise ValueError(f"Choose a valid {spec_field['label'].lower()}.")
            normalized[key] = value

        self.args = normalized
        return self
