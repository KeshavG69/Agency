"""The government's own PDF forms (SF 30, SF 33, SF 1449, DD 254...): read their fields and fill them.

A form the government supplies as a PDF is handed back as that same PDF. Until 2027-01-01 the
writer could only save Word, so it rebuilt every such form as a Word table: it looked like the
form and was not the form. Here the form's own pages are kept and only its fields are written to.

Three functions, all bytes in and bytes out, no storage and no model:
  fields(pdf)            every fillable field: its name, kind, current value, page and the words
                         printed beside it (a field is often named "Text12": the words are what
                         tells a person or a model which block it is)
  fill(pdf, values, pages)  the PDF with those fields set, optionally cut to some pages
  page_count(pdf)
A PDF with no fields (a flat print) has nothing to type into, so it is written ON instead, the
way a person writes on a printed form:
  words(pdf, page)       every printed word on a page with where it sits, so a model can find
                         the box a value belongs in (the "$" printed in a price cell, a label)
  write_on(pdf, marks, pages)  the PDF with text drawn on top at those spots, optionally cut to
                         the pages that are the form
"""
from __future__ import annotations

import io
import logging
import re

logger = logging.getLogger(__name__)

_KINDS = {"/Tx": "text", "/Btn": "checkbox", "/Ch": "choice", "/Sig": "signature"}
_LABEL_CHARS = 90
_PLACEHOLDER = re.compile(r"\s*(\[[^\]]*\]|_{3,}|tbd|to be (determined|provided|completed)|n/?a)?\s*$", re.I)


def _reader(data: bytes):
    from pypdf import PdfReader

    return PdfReader(io.BytesIO(data), strict=False)


def page_count(data: bytes) -> int:
    try:
        return len(_reader(data).pages)
    except Exception:  # noqa: BLE001
        return 0


def _inherited(annot, key):
    """A field's attribute, looked up through its parents (a widget often leaves /FT and /T there)."""
    node, hops = annot, 0
    while node is not None and hops < 8:
        if key in node:
            return node[key]
        parent = node.get("/Parent")
        node, hops = (parent.get_object() if parent is not None else None), hops + 1
    return None


def _full_name(annot) -> str:
    parts, node, hops = [], annot, 0
    while node is not None and hops < 8:
        if "/T" in node:
            parts.append(str(node["/T"]))
        parent = node.get("/Parent")
        node, hops = (parent.get_object() if parent is not None else None), hops + 1
    return ".".join(reversed(parts))


def _labels(data: bytes, boxes: list[tuple[int, tuple[float, float, float, float]]]) -> list[str]:
    """The printed words beside each field box: inside it first (a block's caption sits at the top
    of its own box on most standard forms), else just above it, else to its left."""
    out = [""] * len(boxes)
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as doc:
            words_by_page: dict[int, list[dict]] = {}
            for n, (page_no, (x0, y0, x1, y1)) in enumerate(boxes):
                if page_no >= len(doc.pages):
                    continue
                page = doc.pages[page_no]
                words = words_by_page.setdefault(page_no, page.extract_words() or [])
                top, bottom = float(page.height) - y1, float(page.height) - y0  # PDF y runs upward

                def near(ax0: float, atop: float, ax1: float, abottom: float) -> str:
                    hit = [w for w in words
                           if ax0 - 2 <= (w["x0"] + w["x1"]) / 2 <= ax1 + 2
                           and atop - 2 <= (w["top"] + w["bottom"]) / 2 <= abottom + 2]
                    hit.sort(key=lambda w: (round(w["top"]), w["x0"]))
                    return " ".join(w["text"] for w in hit)[:_LABEL_CHARS]

                out[n] = (near(x0, top, x1, bottom) or near(x0, top - 14, x1, top)
                          or near(x0 - 160, top, x0, bottom))
    except Exception as exc:  # noqa: BLE001 — a form can still be filled by field name alone
        logger.info("pdf form labels unavailable: %s", exc)
    return out


def fields(data: bytes) -> list[dict]:
    """Every fillable field, in page and reading order:
    [{"name", "kind", "value", "page" (1-based), "label", "options"}]. [] when the PDF has none."""
    try:
        reader = _reader(data)
    except Exception as exc:  # noqa: BLE001
        logger.info("pdf form unreadable: %s", exc)
        return []
    found: list[dict] = []
    boxes: list[tuple[int, tuple[float, float, float, float]]] = []
    seen: set[tuple[str, int]] = set()
    for page_no, page in enumerate(reader.pages):
        for ref in page.get("/Annots") or []:
            try:
                annot = ref.get_object()
                if annot.get("/Subtype") != "/Widget":
                    continue
                name = _full_name(annot)
                kind = _KINDS.get(str(_inherited(annot, "/FT")), "")
                if not name or not kind or (name, page_no) in seen:
                    continue
                seen.add((name, page_no))
                rect = tuple(float(v) for v in annot.get("/Rect") or (0, 0, 0, 0))
                x0, x1 = sorted((rect[0], rect[2]))
                y0, y1 = sorted((rect[1], rect[3]))
                value = _inherited(annot, "/V")
                options = []
                if kind == "checkbox":  # the names of its "on" states, e.g. /Yes
                    states = ((annot.get("/AP") or {}).get("/N") or {})
                    options = [str(k) for k in getattr(states, "keys", lambda: [])() if str(k) != "/Off"]
                elif kind == "choice":
                    options = [str(o[1] if isinstance(o, list) and len(o) > 1 else o)
                               for o in (_inherited(annot, "/Opt") or [])]
                found.append({"name": name, "kind": kind, "page": page_no + 1, "options": options,
                              "value": "" if value is None else str(value), "_top": -y1, "_left": x0})
                boxes.append((page_no, (x0, y0, x1, y1)))
            except Exception:  # noqa: BLE001 — one odd widget must not hide the rest
                continue
    for f, label in zip(found, _labels(data, boxes)):
        f["label"] = label
    found.sort(key=lambda f: (f["page"], round(f["_top"] / 6), f["_left"]))
    for f in found:
        f.pop("_top"), f.pop("_left")
    return found


def _pages(spec: str | None, total: int) -> list[int]:
    """'1' / '1-2' / '1,3' -> 0-based page indexes in order; [] means every page."""
    picked: list[int] = []
    for part in (spec or "").replace(" ", "").split(","):
        if not part:
            continue
        a, _, b = part.partition("-")
        try:
            lo, hi = int(a), int(b or a)
        except ValueError:
            continue
        picked += [i - 1 for i in range(lo, hi + 1) if 1 <= i <= total]
    return list(dict.fromkeys(picked))


def fill(data: bytes, values: dict[str, str] | None = None, pages: str | None = None) -> tuple[bytes, dict]:
    """(the PDF with `values` written into its fields, what happened).

    `values` is {field name: text}; a checkbox takes "yes"/"no" (or one of its own state names).
    A signature field is never written to. `pages` keeps only those pages ("1", "1-2"); the
    fields on dropped pages go with them. The report is
    {"filled": [names], "unknown": [names not in the form], "skipped": [names refused],
     "fillable": bool, "pages": int}."""
    from pypdf import PdfWriter
    from pypdf.generic import NameObject

    values = {str(k): ("" if v is None else str(v)) for k, v in (values or {}).items()}
    have = fields(data)
    by_name = {f["name"]: f for f in have}
    # A model may give the last part of a dotted name ("Block8" for "form1.page1.Block8").
    short = {}
    for f in have:
        short.setdefault(f["name"].rsplit(".", 1)[-1], []).append(f["name"])
    report = {"filled": [], "unknown": [], "skipped": [], "fillable": bool(have), "pages": page_count(data)}
    todo: dict[str, str] = {}
    for name, text in values.items():
        full = name if name in by_name else (short.get(name) or [None])[0] if len(short.get(name) or []) == 1 else None
        if not full:
            report["unknown"].append(name)
        elif by_name[full]["kind"] == "signature":
            report["skipped"].append(name)  # only a person signs
        elif _PLACEHOLDER.match(text):
            report["skipped"].append(name)  # "[Insert name]" typed into a real form is worse than an empty block
        else:
            todo[full] = text

    reader = _reader(data)
    keep = _pages(pages, len(reader.pages))
    writer = PdfWriter()
    writer.append(reader, pages=keep or None, import_outline=False)
    if "/AcroForm" not in writer._root_object and "/AcroForm" in reader.trailer["/Root"]:
        writer._root_object[NameObject("/AcroForm")] = reader.trailer["/Root"]["/AcroForm"].clone(writer)
    report["pages"] = len(writer.pages)
    if todo and have:
        try:
            writer.set_need_appearances_writer(True)  # viewers then draw the typed text themselves
        except Exception:  # noqa: BLE001
            pass
        for page in writer.pages:
            on_page: dict[str, str] = {}
            for ref in page.get("/Annots") or []:
                annot = ref.get_object()
                full = _full_name(annot) if annot.get("/Subtype") == "/Widget" else ""
                if full not in todo:
                    continue
                f, text = by_name[full], todo[full]
                if f["kind"] == "checkbox":
                    on = (f["options"] or ["/Yes"])[0]
                    wanted = text if text.startswith("/") else (on if re.match(r"(?i)\s*(y|yes|true|x|on|1|checked)\s*$", text) else "/Off")
                    on_page[full.rsplit(".", 1)[-1]] = wanted
                else:
                    on_page[full.rsplit(".", 1)[-1]] = text
                if full not in report["filled"]:
                    report["filled"].append(full)
            if on_page:
                try:
                    writer.update_page_form_field_values(page, on_page, auto_regenerate=False)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("pdf form: couldn't write %s: %s", list(on_page), exc)
                    report["filled"] = [n for n in report["filled"] if n.rsplit(".", 1)[-1] not in on_page]
                    report["skipped"] += list(on_page)
    report["unknown"] += [n for n in todo if n not in report["filled"] and n not in report["skipped"]
                          and n.rsplit(".", 1)[-1] not in report["skipped"]]
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), report


def filled_text(data: bytes) -> str:
    """What has been typed into the form, one line per field, for a reviewer that reads text
    (the typed values are not part of a page's own text)."""
    rows = [f'{f["label"] or f["name"]}: {f["value"]}' for f in fields(data)
            if f["value"] and f["kind"] != "signature" and f["value"] != "/Off"]
    return ("ENTERED IN THE FORM'S FIELDS:\n" + "\n".join(rows)) if rows else ""


def words(data: bytes, page: int) -> dict:
    """The printed words of one page (1 = first) and where each sits, in points from the page's
    TOP-LEFT corner: {"width", "height", "words": [{"text", "x0", "top", "x1", "bottom"}]}."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if not 1 <= page <= len(pdf.pages):
            raise ValueError(f"The file has {len(pdf.pages)} pages.")
        pg = pdf.pages[page - 1]
        found = pg.extract_words(keep_blank_chars=False, use_text_flow=False)
        return {"width": round(float(pg.width), 1), "height": round(float(pg.height), 1),
                "words": [{"text": w["text"], "x0": round(w["x0"], 1), "top": round(w["top"], 1),
                           "x1": round(w["x1"], 1), "bottom": round(w["bottom"], 1)} for w in found]}


def write_on(data: bytes, marks: list[dict], pages: list[int] | None = None) -> bytes:
    """The PDF with text drawn on top of its pages. Each mark is {"page", "x", "y", "text"} and
    optionally "size" (default 9): x and y are points from the page's TOP-LEFT corner, and y is
    the line the text sits on (its baseline). Nothing already on the page is changed or removed.
    `pages` keeps only those pages (1 = first), in that order."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas

    reader = _reader(data)
    writer = PdfWriter()
    writer.append(reader)
    by_page: dict[int, list[dict]] = {}
    for m in marks or []:
        by_page.setdefault(int(m["page"]), []).append(m)
    for number, todo in by_page.items():
        if not 1 <= number <= len(writer.pages):
            raise ValueError(f"The file has {len(writer.pages)} pages: there is no page {number}.")
        page = writer.pages[number - 1]
        box = page.mediabox
        width, height = float(box.width), float(box.height)
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(width, height))
        for m in todo:
            c.setFont("Helvetica", float(m.get("size") or 9))
            c.drawString(float(box.left) + float(m["x"]), float(box.bottom) + height - float(m["y"]), str(m["text"]))
        c.save()
        page.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])
    if pages:
        cut = PdfWriter()
        for n in pages:
            if not 1 <= n <= len(writer.pages):
                raise ValueError(f"The file has {len(writer.pages)} pages: there is no page {n}.")
            cut.add_page(writer.pages[n - 1])
        writer = cut
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
