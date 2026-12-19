"""The skill-based document writer (prototype, 2026-12-10).

The writer researches, writes AND lays out the document itself, following the
`proposal-document` skill (backend/skills/), and builds the .docx with python-docx through the
`run_python` tool. No JSON form, no fixed renderer: the format lives in the skill as text, so
it can change (or follow a company's own layout) without code.

What stays in code: the tools (library, web, reading whole files, images, running the build
script), the page count it reports back, and the checks that run on the finished file.

`run_python` runs model-written code: a subprocess in the document's own temp directory, with
no secrets in its environment, behind agent/sandbox_runner.py (no network, no other programs,
writes only in that directory, no secret files, CPU/memory/file-size caps) and a timeout.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from agno.agent import Agent
from agno.media import Image
from agno.skills import Skills
from agno.skills.loaders.local import LocalSkills
from agno.tools.function import ToolResult

from agent.company_profile import company_context
from agent.standards_reviewer import web_search_tool
from app.settings import settings
from client.llm_client import get_chat_llm_agno
from utils.library_tools import library_tools

logger = logging.getLogger(__name__)

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"
_RUN_TIMEOUT = 120
_SANDBOX = Path(__file__).resolve().parent / "sandbox_runner.py"
_FILE_CHARS = 60000   # one library file read whole, capped
_VIEW_PAGES = 6       # pages shown per look; each page is an image the model reads
_VIEW_DPI = 70        # enough to read the layout and most text, small enough to send


def _as_pdf(path: Path) -> Path:
    """The file as a PDF (LibreOffice for Word/PowerPoint/Excel; a PDF is used as it is)."""
    if path.suffix.lower() == ".pdf":
        return path
    out = path.parent / "_pdf"
    out.mkdir(exist_ok=True)
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(out), str(path)],
                   capture_output=True, timeout=120)
    return out / path.with_suffix(".pdf").name


def _pick(spec: str, total: int) -> list[int]:
    """'1-4' / '2,5,9' / '' → 0-based page indexes, at most _VIEW_PAGES of them."""
    picked: list[int] = []
    for part in (spec or f"1-{_VIEW_PAGES}").replace(" ", "").split(","):
        if not part:
            continue
        a, _, b = part.partition("-")
        try:
            lo, hi = int(a), int(b or a)
        except ValueError:
            continue
        picked += [i - 1 for i in range(lo, hi + 1) if 1 <= i <= total]
    return list(dict.fromkeys(picked))[:_VIEW_PAGES]


def _page_images(pdf: Path, pages: str) -> tuple[list[Image], list[int], int]:
    """Render the chosen pages as JPEG images. Returns (images, 1-based pages shown, total)."""
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(pdf))
    try:
        total = len(doc)
        idx = _pick(pages, total)
        images = []
        for i in idx:
            buf = io.BytesIO()
            doc[i].render(scale=_VIEW_DPI / 72).to_pil().convert("RGB").save(buf, "JPEG", quality=70)
            images.append(Image(content=buf.getvalue(), format="jpeg"))
        return images, [i + 1 for i in idx], total
    finally:
        doc.close()


def _layout(path: Path) -> dict:
    """Page count of the built file, and the physical page each heading lands on, from a PDF
    LibreOffice makes of it (what Word would show, near enough). Empty when LibreOffice isn't
    there."""
    try:
        out = path.parent / "_pages"
        out.mkdir(exist_ok=True)
        subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(out), str(path)],
                       capture_output=True, timeout=120)
        pdf = out / path.with_suffix(".pdf").name
        import pdfplumber
        from docx import Document
        with pdfplumber.open(pdf) as d:
            texts = [" ".join((pg.extract_text() or "").split()) for pg in d.pages]
        headings = [" ".join(par.text.split()) for par in Document(path).paragraphs
                    if par.style.name.lower().startswith(("heading", "title")) and par.text.strip()]
        where, start = {}, 0
        for h in headings:
            key = h[:60]
            for i in range(start, len(texts)):
                if key in texts[i]:
                    where[h[:90]] = i + 1
                    start = i
                    break
        return {"pages": len(texts), "heading_pages": where}
    except Exception:  # noqa: BLE001 — a layout we can't measure is just not reported
        return {}


def document_tools(organization_id: str, employee_email: str | None, workdir: Path, on_call=None):
    from client.library_store import UPLOAD, get_library_store
    from utils.file_store import download

    store = get_library_store()
    rows = {r["item_id"]: r for r in store.analysed(organization_id, email=employee_email)}

    def fetch(r: dict) -> bytes:
        """A library file's bytes. Uploads live in our own storage, not SharePoint or Drive."""
        if r.get("source") == UPLOAD:
            from tasks.library_tasks import _uploaded_bytes
            key = store.docs.find_one({"organization_id": organization_id, "item_id": r["item_id"]},
                                      {"_id": 0, "object_key": 1}) or {}
            return _uploaded_bytes({**r, **key})
        return download(organization_id, r.get("drive_id"), r["item_id"])

    def list_library_files() -> str:
        """Every file in the company's library: id, name, category (past_proposal,
        past_performance, cpars, resume, capability_statement, …) and a one-line summary.
        Start here to see what the company has."""
        return json.dumps([{"id": r["item_id"], "name": r.get("name"), "category": r.get("category"),
                            "summary": (r.get("summary") or "")[:200]} for r in rows.values()])

    def read_library_file(file_id: str) -> str:
        """The full text of one library file (a past proposal, a CPARS, a resume…), up to about
        60,000 characters. Use it for files that matter to this document: a past proposal of the
        same kind shows the company's approach, structure, wording and company details."""
        if on_call:
            on_call("read", rows.get(file_id, {}).get("name") or file_id, None)
        if file_id not in rows:
            return "No such file in the library. Use list_library_files for the ids."
        text = store.source_text(organization_id, file_id) or ""
        return text[:_FILE_CHARS] + ("\n…[cut]" if len(text) > _FILE_CHARS else "")

    def view_library_file(file_id: str, pages: str = "1-6") -> ToolResult | str:
        """LOOK at pages of one library file (a past proposal, capability statement…) as images,
        the way a person sees them: cover, headers and footers, fonts, colours, heading styles,
        tables, figures, logo placement. Use it to learn the company's own format before you
        lay out the document. `pages` like "1-4" or "1,3,8"; at most 6 pages per look."""
        if on_call:
            on_call("view", f"{rows.get(file_id, {}).get('name') or file_id} p{pages}", None)
        r = rows.get(file_id)
        if not r:
            return "No such file in the library. Use list_library_files for the ids."
        try:
            name = Path(r.get("name") or f"{file_id}.pdf").name
            src = workdir / "_library" / f"{file_id[:8]}_{name}"
            if not src.exists():
                src.parent.mkdir(exist_ok=True)
                src.write_bytes(fetch(r))
            images, shown, total = _page_images(_as_pdf(src), pages)
        except Exception as exc:  # noqa: BLE001
            logger.warning("view_library_file %s: %s", file_id, exc)
            return "Couldn't render that file's pages."
        if not images:
            return f"That file has {total} pages; none of {pages!r} exist."
        return ToolResult(content=f"{r.get('name')}: pages {shown} of {total} attached as images.",
                          images=images)

    def view_my_document(pages: str = "1-6") -> ToolResult | str:
        """LOOK at pages of the output.docx you last built, as images: check the cover, logo,
        figures (is the text readable?), tables breaking across pages, spacing and anything
        that looks wrong. `pages` like "1-4"; at most 6 pages per look."""
        out = workdir / "output.docx"
        if not out.exists():
            return "Build output.docx with run_python first."
        if on_call:
            on_call("view", f"own draft p{pages}", None)
        try:
            pdf = workdir / "_pages" / "output.pdf"
            if not pdf.exists() or pdf.stat().st_mtime < out.stat().st_mtime:
                _layout(out)
            images, shown, total = _page_images(pdf, pages)
        except Exception as exc:  # noqa: BLE001
            logger.warning("view_my_document: %s", exc)
            return "Couldn't render the draft."
        return ToolResult(content=f"Your draft: pages {shown} of {total} attached as images.", images=images)

    def library_file_images(file_id: str) -> ToolResult | str:
        """Save the pictures inside one library .docx/.pptx/.xlsx (logos, exhibits) into the
        working directory, so `run_python` can place them. Returns their file names and a small
        preview of each, in the same order, so you can tell which one is the logo. PDFs are not
        supported."""
        r = rows.get(file_id)
        if not r:
            return "No such file in the library."
        if (r.get("ext") or Path(r.get("name") or "").suffix).lower().lstrip(".") not in ("docx", "pptx", "xlsx"):
            return "Only Word, PowerPoint and Excel files carry extractable images here."
        try:
            from PIL import Image as PILImage
            data = fetch(r)
            out, previews = [], []
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for n in z.namelist():
                    if "/media/" in n and n.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".bmp")):
                        blob = z.read(n)
                        name = f"{file_id[:8]}_{Path(n).name}"
                        (workdir / name).write_bytes(blob)
                        item = {"file": name, "bytes": len(blob)}
                        if len(previews) < 16:
                            try:
                                im = PILImage.open(io.BytesIO(blob)).convert("RGB")
                                item["size"] = f"{im.width}x{im.height}"
                                im.thumbnail((240, 240))
                                buf = io.BytesIO(); im.save(buf, "JPEG", quality=75)
                                previews.append(Image(content=buf.getvalue(), format="jpeg"))
                                item["preview"] = len(previews)
                            except Exception:  # noqa: BLE001 — an image PIL can't open just has no preview
                                pass
                        out.append(item)
            if not out:
                return "No images in that file."
            return ToolResult(content=json.dumps(out) + "\nPreviews attached in order (preview n = image n).",
                              images=previews or None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("library_file_images %s: %s", file_id, exc)
            return "Couldn't read that file's images."

    def run_python(code: str) -> str:
        """Run a python-docx script in the working directory. It must save `output.docx`.
        Returns the script's output or error, the built file's page count, and the physical
        page (1 = first sheet, cover included) each heading lands on. Run the WHOLE
        build script each time (nothing is kept between runs except files on disk)."""
        script = workdir / "build.py"
        script.write_text(code)
        runs = len(list(workdir.glob("build_*.py"))) + 1
        (workdir / f"build_{runs}.py").write_text(code)   # every version kept, for debugging
        # No secret in the environment, and the script runs behind sandbox_runner's guard:
        # no network, no other programs, writes only in workdir, CPU/memory/file-size caps.
        (workdir / "tmp").mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL")}
        env.update({"HOME": str(workdir), "TMPDIR": str(workdir / "tmp"), "MPLBACKEND": "Agg",
                    "MPLCONFIGDIR": str(Path(tempfile.gettempdir()) / "collecct-mpl")})
        try:
            p = subprocess.run([sys.executable, "-I", str(_SANDBOX), str(workdir), str(script)],
                               cwd=workdir, capture_output=True, text=True,
                               timeout=_RUN_TIMEOUT, env=env)
        except subprocess.TimeoutExpired:
            return f"Timed out after {_RUN_TIMEOUT}s."
        out = workdir / "output.docx"
        result = {"returncode": p.returncode, "stdout": p.stdout[-2000:], "stderr": p.stderr[-4000:],
                  "saved": out.exists()}
        if p.returncode == 0 and out.exists():
            result.update(_layout(out))
        if on_call:
            on_call("build", f"pages={result.get('pages')}", None)
        return json.dumps(result)

    return [list_library_files, read_library_file, view_library_file, library_file_images,
            run_python, view_my_document]


_FORM_NAME = re.compile(r"\b(template|form|questionnaire|worksheet|matrix|table|schedule|"
                        r"checklist|certification|representations?|resume|résumé|sf[-\s]?\d+|dd[-\s]?\d+)\b", re.I)


def _bid_files(opp: dict) -> list[dict]:
    """The bid's own files (SAM.gov attachments, or what a person uploaded): name + how to fetch."""
    out: list[dict] = []
    if opp.get("source") == "sam.gov" and opp.get("notice_id"):
        from utils.sam_documents import list_attachments

        for a in list_attachments(opp["notice_id"]) or []:
            name, rid = a.get("name"), a.get("resourceId")
            if not name or not rid or a.get("deletedFlag") in ("1", 1, True):
                continue
            if (a.get("accessLevel") or "public") != "public":
                continue  # controlled: SAM won't hand it over without an account
            out.append({"name": name, "url": f"https://sam.gov/api/prod/opps/v3/opportunities/resources/files/{rid}/download"})
    if opp.get("id"):
        from client.crm_store import get_crm_store

        for d in get_crm_store().list_documents(str(opp["id"])):
            if d.get("agent_id") == "manual_upload" and (d.get("object_key") or d.get("url")):
                out.append({"name": d.get("title") or "document", "object_key": d.get("object_key"), "url": d.get("url")})
    return out


def bid_tools(opp: dict, workdir: Path, on_call=None):
    """The solicitation's own files, so the writer can find and use a form the government supplies."""
    files: list[dict] | None = None

    def _files() -> list[dict]:
        nonlocal files
        if files is None:
            try:
                files = _bid_files(opp)
            except Exception as exc:  # noqa: BLE001
                logger.warning("bid files for %s: %s", opp.get("id"), exc)
                files = []
        return files

    def _fetch(f: dict) -> Path:
        dest = workdir / "bid" / re.sub(r"[^\w.\- ]+", "_", f["name"])
        if not dest.exists():
            dest.parent.mkdir(exist_ok=True)
            url = f.get("url")
            if f.get("object_key"):
                from client.idrive_storage import get_idrive_storage

                url = get_idrive_storage().get_presigned_url(f["object_key"], expiration=600)
            import httpx

            r = httpx.get(url, follow_redirects=True, timeout=120)
            r.raise_for_status()
            dest.write_bytes(r.content)
        return dest

    def list_bid_files() -> str:
        """List the solicitation's OWN files: the RFP, its attachments, amendments and any blank
        forms or templates the government supplies (Attachment J-1, Personnel template, résumé
        form, pricing workbook, compliance matrix…). Check this before you lay out the document:
        if the government supplies a form for it, you fill in that form instead of designing one."""
        if on_call:
            on_call("bid", "list files", None)
        fs = _files()
        if not fs:
            return "No solicitation files are available to open."
        return "\n".join(f"- {f['name']}" + ("   (looks like a form/template)" if _FORM_NAME.search(f["name"]) else "")
                         for f in fs)

    def open_bid_file(name: str, pages: str = "1-4") -> ToolResult | str:
        """Open one of the solicitation's files (exact name from list_bid_files): saves it in your
        working directory under bid/ so run_python can open and fill it (python-docx for .docx,
        openpyxl for .xlsx), and shows `pages` of it as images so you can see what it asks for
        and how it is laid out."""
        f = next((x for x in _files() if x["name"] == name), None) or \
            next((x for x in _files() if name.lower() in x["name"].lower()), None)
        if not f:
            return "No such file. Use list_bid_files for the exact names."
        if on_call:
            on_call("bid", f"open {f['name']}", None)
        try:
            path = _fetch(f)
        except Exception as exc:  # noqa: BLE001
            logger.warning("open_bid_file %s: %s", name, exc)
            return "Couldn't download that file."
        rel = path.relative_to(workdir)
        try:
            images, shown, total = _page_images(_as_pdf(path), pages)
        except Exception:  # noqa: BLE001 — a file we can't render can still be filled
            images, shown, total = [], [], 0
        msg = f"Saved as {rel} (open it with run_python)." + (f" Pages {shown} of {total} attached as images." if images else "")
        return ToolResult(content=msg, images=images) if images else msg

    return [list_bid_files, open_bid_file]


def write_with_skill(organization_id: str, opp: dict, outline: dict, item: dict, source_text: str,
                     employee_email: str | None = None, *, voice: str = "", on_search=None,
                     workdir: Path | None = None) -> dict:
    """Write one checklist item as a finished .docx. Returns {"docx": bytes, "summary": dict,
    "workdir": path}."""
    workdir = workdir or Path(tempfile.mkdtemp(prefix="docwriter_"))
    workdir.mkdir(parents=True, exist_ok=True)
    company, profile = company_context(organization_id)
    notes = "\n".join(f"- {n.get('text')}" for n in (item.get("writer_notes") or []) if n.get("text"))

    instructions = (
        "You are the company's proposal writer. Use the `proposal-document` skill: read its "
        "instructions and all three references before you write, then follow them.\n\n"
        f"COMPANY (from its registration, may be incomplete; its own documents in the library may "
        f"have more): {company}\n{profile}\n" + (f"\n{voice}" if voice else "")
    )
    context = (
        f"SOLICITATION FILES:\n{source_text}\n\n"
        f"HOW IT WILL BE SCORED: {json.dumps(outline.get('evaluation') or {})[:3000]}\n"
        f"FORMAT RULES FOUND IN THE SOLICITATION: {json.dumps(outline.get('format_rules') or {})[:2000]}\n"
        f"RULES THAT DISQUALIFY AN OFFER: {json.dumps([p.get('rule') for p in outline.get('pass_fail_rules') or []])[:2500]}\n"
        f"WHAT NOT TO SUBMIT: {json.dumps(outline.get('prohibited') or [])[:1500]}"
    )
    brief = (
        f"BID: {opp.get('title')} ({opp.get('solicitation_number') or 'no number'}), "
        f"{opp.get('agency') or 'agency not stated'}\n"
        f"DOCUMENT TO WRITE: {item.get('title')}\n"
        f"WHAT IT MUST CONTAIN: {item.get('detail') or 'see the solicitation'}\n"
        f"PAGE LIMIT: {item.get('page_limit') or 'none stated'}\n"
        f"WHERE IT IS ASKED FOR: {item.get('source_ref') or 'not stated'}\n"
        f"REQUIRED FORMAT OR TEMPLATE (as the solicitation names it): {item.get('format') or 'none named'}\n"
        f"TODAY: {__import__('datetime').date.today():%B %-d, %Y}\n"
        + (f"\nWHAT THE PERSON REVIEWING THIS TOLD YOU (treat as true, follow it):\n{notes}\n" if notes else "")
        + "\nWrite the document and save output.docx with run_python. Then reply with the JSON summary."
    )
    agent = Agent(
        name="DocumentWriter",
        model=get_chat_llm_agno(model=settings.WRITER_MODEL, max_tokens=128000,
                                reasoning_effort=settings.WRITER_EFFORT, timeout=900),
        skills=Skills(loaders=[LocalSkills(str(SKILLS_DIR))]),
        tools=[*library_tools(organization_id, employee_email, on_call=on_search),
               web_search_tool(lambda q: on_search and on_search("web", q, None), limit=15),
               *document_tools(organization_id, employee_email, workdir, on_search),
               *bid_tools(opp, workdir, on_search)],
        instructions=instructions,
        additional_context=context,
        tool_call_limit=80,
    )
    result = agent.run(brief)
    # The agent library returns a failed run (out of credits, a provider error) as a normal reply
    # with the error as its text. A file built before the failure is half-finished: never save it.
    from agno.run.base import RunStatus

    if getattr(result, "status", None) == RunStatus.error:
        raise RuntimeError(f"The writer's run failed: {str(result.content or '')[:500]}")
    text = str(result.content or "")
    m = re.search(r"\{.*\}", text, re.S)
    try:
        summary = json.loads(m.group(0)) if m else {}
    except ValueError:
        summary = {"raw": text[:3000]}
    out = workdir / "output.docx"
    return {"docx": out.read_bytes() if out.exists() else None, "summary": summary, "workdir": str(workdir)}
