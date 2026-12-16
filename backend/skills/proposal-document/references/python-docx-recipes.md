# python-docx recipes

Working pieces for `run_python`: the MECHANICS only. The colours, fonts, sizes and wording
below are placeholders: replace them with the format you saw in the company's proposals
(`format.md`). python-docx is installed; the working directory holds any
images you saved with `library_file_images`. Save the result as `output.docx`.

```python
import re
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_COLOR_INDEX, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

NAVY, TITLE, BLUE = RGBColor(0x28, 0x4C, 0x82), RGBColor(0x1B, 0x36, 0x5D), RGBColor(0x00, 0x66, 0x99)
FONT, SIZE = "Times New Roman", 12

doc = Document()

# --- fonts that really apply (theme fonts otherwise override Times in Word) ---
def set_font(style, name=FONT, size=None):
    style.font.name = name
    if size: style.font.size = Pt(size)
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts"); rpr.append(fonts)
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        fonts.set(qn(a), name)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        fonts.attrib.pop(qn(a), None)

normal = doc.styles["Normal"]
set_font(normal, size=SIZE)
normal.paragraph_format.space_after = Pt(6)
normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
for name, size in (("Heading 1", 14), ("Heading 2", 13), ("Heading 3", 12)):
    st = doc.styles[name]; set_font(st, size=size)
    st.font.bold = True; st.font.color.rgb = NAVY
    st.paragraph_format.space_before, st.paragraph_format.space_after = Pt(10), Pt(4)
    st.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
for name in ("List Bullet", "List Number", "Header", "Footer"):
    set_font(doc.styles[name])

sec = doc.sections[0]
for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
    setattr(sec, side, Inches(1))
WIDTH = sec.page_width.inches - 2  # text width in inches

# --- text with highlighted fill-ins and real bold (no ** in the file) ---
MARK = re.compile(r"(\[Insert[^\]]*\])")
def add_runs(p, text, bold=False, size=None, color=None, italic=False):
    for piece in MARK.split(text):
        if not piece: continue
        r = p.add_run(piece)
        r.bold = bold or None; r.italic = italic or None
        if size: r.font.size = Pt(size)
        if color is not None: r.font.color.rgb = color
        if MARK.fullmatch(piece):
            r.bold = True; r.font.highlight_color = WD_COLOR_INDEX.YELLOW

def para(text, **kw):
    p = doc.add_paragraph(); add_runs(p, text, **kw); return p

def labeled(label, text):
    """A run-in label: 'Staffing Plan: text…' with the label bold."""
    p = doc.add_paragraph(); add_runs(p, label + ": ", bold=True); add_runs(p, text); return p

def bullet(text):
    p = doc.add_paragraph(style="List Bullet"); add_runs(p, text); return p

def check_lead(label, text, accent=NAVY):
    """✓ Bold Lead: text — outcomes and accomplishments, hanging indent."""
    p = doc.add_paragraph()
    p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Inches(0.25), Inches(-0.25)
    add_runs(p, "✓ ", bold=True, color=accent); add_runs(p, label + ": ", bold=True); add_runs(p, text)
    return p

# --- cell shading and borders ---
def shade(cell, hex_fill):
    tc = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd"); shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill); tc.append(shd)

def borders(table, size=4, color="808080"):
    tbl_pr = table._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "single"); el.set(qn("w:sz"), str(size)); el.set(qn("w:color"), color)
        b.append(el)
    tbl_pr.append(b)

def no_borders(table):
    tbl_pr = table._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}"); el.set(qn("w:val"), "nil"); b.append(el)
    tbl_pr.append(b)

# --- an exhibit: navy caption row, pale header row, body rows ---
def exhibit(caption, headers, rows, widths=None, body_size=None):
    cols = len(headers)
    t = doc.add_table(rows=0, cols=cols); borders(t); t.alignment = WD_TABLE_ALIGNMENT.CENTER
    cap = t.add_row().cells; merged = cap[0].merge(cap[-1]) if cols > 1 else cap[0]
    add_runs(merged.paragraphs[0], caption, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF)); shade(merged, "284C82")
    for cell, h in zip(t.add_row().cells, headers):
        add_runs(cell.paragraphs[0], h, bold=True); shade(cell, "DCE3EF")
    for row in rows:
        for cell, v in zip(t.add_row().cells, row):
            cell.paragraphs[0].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
            add_runs(cell.paragraphs[0], str(v), size=body_size)
    if widths:
        for row in t.rows:
            for cell, w in zip(row.cells, widths): cell.width = Inches(w)
    doc.add_paragraph()
    return t

# --- a bordered box (the legend) ---
def box(text, size=10):
    t = doc.add_table(rows=1, cols=1); borders(t, 6, "284C82")
    add_runs(t.cell(0, 0).paragraphs[0], text, size=size)

# --- header/footer: left text, right text via a right tab stop; PAGE field ---
def tabs(p, centre=False):
    stops = p.paragraph_format.tab_stops
    if centre: stops.add_tab_stop(Inches(WIDTH / 2), WD_TAB_ALIGNMENT.CENTER)
    stops.add_tab_stop(Inches(WIDTH), WD_TAB_ALIGNMENT.RIGHT)

def page_field(p, size=10):
    r = p.add_run(); r.font.size = Pt(size)
    for kind, text in (("begin", None), (None, "PAGE"), ("separate", None), ("t", "1"), ("end", None)):
        if kind == "t":
            el = OxmlElement("w:t"); el.text = text           # cached result, replaced on render
        elif kind:
            el = OxmlElement("w:fldChar"); el.set(qn("w:fldCharType"), kind)
        else:
            el = OxmlElement("w:instrText"); el.set(qn("xml:space"), "preserve"); el.text = text
        r._r.append(el)

sec.different_first_page_header_footer = True   # cover page: no running header
h = sec.header.paragraphs[0]; tabs(h); add_runs(h, "Company Legal Name\tProgram Short Name", size=10)
h2 = sec.header.add_paragraph(); tabs(h2); add_runs(h2, "Volume 1 – Management\tSolicitation 70ZA…", size=10)
f = sec.footer.paragraphs[0]; tabs(f, centre=True); add_runs(f, "December 10, 2026\tProprietary\tPage ", size=10); page_field(f)
cf = sec.first_page_footer.paragraphs[0]; add_runs(cf, "December 10, 2026", size=10)

# --- cover top: title left, logo right ---
top = doc.add_table(rows=1, cols=2); no_borders(top)
left, right = top.cell(0, 0), top.cell(0, 1)
add_runs(left.paragraphs[0], "Bid Title", bold=True, size=26, color=TITLE)
add_runs(left.add_paragraph(), "Solicitation Number: …", size=14, color=BLUE)
add_runs(left.add_paragraph(), "Volume 1 – …", size=14, color=BLUE)
# right.paragraphs[0].add_run().add_picture("logo.png", width=Inches(1.7))   # if you saved one
right.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT

# --- contents line with dot leaders: "2.1 Program Organization ........ 3" ---
def toc_line(text, page, level=0):
    p = doc.add_paragraph(); p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.left_indent = Inches(0.25 * level)
    p.paragraph_format.tab_stops.add_tab_stop(Inches(WIDTH), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    add_runs(p, f"{text}\t{page}", bold=(level == 0), size=11)

# --- body in a new section that restarts at Page 1 (front matter numbered i, ii, …) ---
def page_numbers(section, start=1, fmt="decimal"):     # fmt "lowerRoman" for front matter
    pg = OxmlElement("w:pgNumType"); pg.set(qn("w:start"), str(start)); pg.set(qn("w:fmt"), fmt)
    section._sectPr.append(pg)

# body = doc.add_section(WD_SECTION.NEW_PAGE); page_numbers(body, 1)
# body.different_first_page_header_footer = False
# page_numbers(doc.sections[0], 1, "lowerRoman")

# --- figures: draw with matplotlib, insert as PNG, caption underneath ---
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

def figure(png, caption, width=None):
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run().add_picture(png, width=Inches(width or WIDTH))
    c = doc.add_paragraph(); c.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_runs(c, caption, italic=True, bold=True, size=10, color=NAVY)

def org_chart(boxes, lines, path="org.png", size=(10, 5.5)):
    """boxes: {key: (x, y, w, h, "Title\nsubtitle", fill_hex, text_hex)} in 0-100 units.
    lines: [(from_key, to_key, dashed)] drawn from the bottom of one box to the top of the next."""
    fig, ax = plt.subplots(figsize=size); ax.set_xlim(0, 100); ax.set_ylim(0, 100); ax.axis("off")
    for a, b, dashed in lines:
        xa, ya, wa, ha = boxes[a][:4]; xb, yb, wb, hb = boxes[b][:4]
        mid = (ya + yb + hb) / 2
        ax.plot([xa + wa / 2, xa + wa / 2, xb + wb / 2, xb + wb / 2], [ya, mid, mid, yb + hb],
                color="#555555", lw=1.2, ls="--" if dashed else "-", zorder=1)
    for x, y, w, h, label, fill, ink in boxes.values():
        ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.3,rounding_size=1",
                                    fc=fill, ec="#284C82", lw=1, zorder=2))
        ax.text(x + w / 2, y + h / 2, label, ha="center", va="center", fontsize=8.5,
                color=ink, family="serif", zorder=3)
    fig.savefig(path, dpi=200, bbox_inches="tight"); plt.close(fig); return path

def gantt(tasks, milestones, path="timeline.png", xlabel="Calendar days from award", size=(10, 4)):
    """tasks: [(label, start, end, colour_hex)]; milestones: [(label, day)].
    Milestone labels sit above the chart; one that would touch its neighbour moves up a row,
    so close milestones never print on top of each other."""
    fig, ax = plt.subplots(figsize=size)
    for i, (label, a, b, colour) in enumerate(tasks):
        ax.barh(i, b - a, left=a, color=colour, height=0.55)
    ax.set_yticks(range(len(tasks)), [t[0] for t in tasks], fontsize=8, family="serif")
    ax.invert_yaxis()
    ax.set_xlabel(xlabel, fontsize=8, family="serif"); ax.tick_params(axis="x", labelsize=8)
    for side in ("top", "right"): ax.spines[side].set_visible(False)
    fig.canvas.draw(); r = fig.canvas.get_renderer()
    top = ax.get_xaxis_transform()            # x = days, y = fraction of the plot's height
    lanes = []                                # right edge (pixels) of the last label in each row
    for label, day in sorted(milestones, key=lambda m: m[1]):
        ax.axvline(day, color="#2E7D32", ls=":", lw=1)
        t = ax.text(day, 1.02, label, fontsize=8, color="#2E7D32", ha="center", va="bottom",
                    family="serif", transform=top, clip_on=False)
        box = t.get_window_extent(r)
        row = next((k for k, right in enumerate(lanes) if box.x0 > right + 6), len(lanes))
        if row == len(lanes): lanes.append(0)
        lanes[row] = box.x1
        t.set_y(1.02 + row * (box.height * 1.3) / ax.bbox.height)
    fig.savefig(path, dpi=200, bbox_inches="tight"); plt.close(fig); return path

# --- page break, headings ---
doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
doc.add_heading("Volume 1 – Management/Staffing and Coverage Approach", level=1)
doc.add_heading("1.0 Management and Staffing Approach", level=2)

doc.save("output.docx")
```

Notes:
- Merge before writing text into merged cells; write each row's text once.
- `cell.width` must be set on every cell of a column for Word to honour it.
- Keep exhibits to a width that fits `WIDTH` inches.
- An image saved by `library_file_images` is in the working directory under the name it reported.
- Build twice: once to learn the page of every heading (`run_python` reports them), then again
  with those numbers in the contents and the compliance map.
- For any schedule, call `gantt` as written; don't place milestone labels by hand. It moves
  labels that would collide up a row. Look at the figure in `view_my_document` anyway.
- Plan each figure's layout before drawing: boxes must not overlap and text must fit (keep
  labels to two short lines; widen the box or drop to 7.5 pt if not).
