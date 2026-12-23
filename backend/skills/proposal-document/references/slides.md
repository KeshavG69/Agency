# Slides: a pitch or briefing deck

Read this only when your OUTPUT FILE is a `.pptx`. Everything in `writing-guide.md` still holds
(the plan, innovation, targets, value, attestations); this is how a deck differs from a volume.

## What a deck is for

People will present it, live, inside a time limit, then answer questions. So:

- **One message per slide**, stated in the title as a full sentence the audience could repeat
  ("Four waves, each held until its readiness gate clears"), not a label ("Transition").
- **Budget the time first.** Divide the time limit across the required content, leave a tenth
  spare, and plan about two minutes a slide. A 45-minute pitch is 16 to 20 slides, not 40.
- **Follow the solicitation's required content, in its order**, one section per requirement, and
  say on the slide which requirement it answers (small, in the footer).
- **Show, don't list.** A figure, a timeline, a table of targets or one worked example beats five
  bullets. At most four short bullets on a slide, at least 16 pt; nothing an audience must read
  for a minute.
- **Speaker notes carry the talk.** Every slide gets notes: what to say (about 150 to 250 words
  for a two-minute slide), who should say it by ROLE, and the one thing the audience must
  remember. The notes are where the depth goes.
- **Say the same things as the white paper or volume**: same innovations, targets, dates and
  names, from the master plan. A pitch that differs from the paper it follows loses trust.
- **End with what is asked of the government and what happens next**, not "Questions?".
- **Backup slides** after the close: detail an evaluator may ask for (risk register, full target
  table, assumptions). Label them "Backup".

Never put on a slide: a price the company hasn't given, a name the plan doesn't give, a partner
who hasn't agreed, or a claim that someone reviewed or approved something.

## Building it with python-pptx

```python
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN

NAVY, ACCENT, INK, MUTED = RGBColor(0x1F,0x38,0x64), RGBColor(0x2E,0x75,0xB6), RGBColor(0x22,0x22,0x22), RGBColor(0x66,0x66,0x66)
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)     # 16:9
BLANK = prs.slide_layouts[6]
W, H = prs.slide_width, prs.slide_height

def text(slide, x, y, w, h, s, size=18, bold=False, color=INK, align=PP_ALIGN.LEFT):
    box = slide.shapes.add_textbox(x, y, w, h); tf = box.text_frame; tf.word_wrap = True
    p = tf.paragraphs[0]; p.alignment = align
    r = p.add_run(); r.text = s; r.font.size = Pt(size); r.font.bold = bold; r.font.color.rgb = color
    r.font.name = "Arial"
    return tf

def slide(title, requirement="", notes=""):
    s = prs.slides.add_slide(BLANK)
    bar = s.shapes.add_shape(1, 0, 0, W, Inches(0.12)); bar.fill.solid(); bar.fill.fore_color.rgb = NAVY; bar.line.fill.background()
    text(s, Inches(0.6), Inches(0.35), W - Inches(1.2), Inches(1.1), title, size=28, bold=True, color=NAVY)
    text(s, Inches(0.6), H - Inches(0.45), W - Inches(1.2), Inches(0.3),
         f"{COMPANY}  |  {BID}" + (f"  |  answers {requirement}" if requirement else ""), size=10, color=MUTED)
    n = text(s, W - Inches(1.1), H - Inches(0.45), Inches(0.6), Inches(0.3), str(len(prs.slides)), size=10, color=MUTED, align=PP_ALIGN.RIGHT)
    s.notes_slide.notes_text_frame.text = notes          # the talk itself
    return s

def bullets(s, items, x=Inches(0.6), y=Inches(1.6), w=None, size=20):
    tf = text(s, x, y, w or (W - Inches(1.2)), Inches(4.5), items[0], size=size)
    for it in items[1:]:
        p = tf.add_paragraph(); p.space_before = Pt(10)
        r = p.add_run(); r.text = it; r.font.size = Pt(size); r.font.color.rgb = INK; r.font.name = "Arial"

def table(s, rows, x=Inches(0.6), y=Inches(1.7), w=None, col_widths=None, size=14):
    w = w or (W - Inches(1.2))
    t = s.shapes.add_table(len(rows), len(rows[0]), x, y, w, Inches(0.4) * len(rows)).table
    for j, cw in enumerate(col_widths or []): t.columns[j].width = cw
    for i, row in enumerate(rows):
        for j, val in enumerate(row):
            c = t.cell(i, j); c.text = str(val)
            for p in c.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(size); r.font.name = "Arial"; r.font.bold = (i == 0)
                    r.font.color.rgb = RGBColor(0xFF,0xFF,0xFF) if i == 0 else INK
            c.fill.solid(); c.fill.fore_color.rgb = NAVY if i == 0 else (RGBColor(0xF2,0xF6,0xFB) if i % 2 else RGBColor(0xFF,0xFF,0xFF))

def picture(s, path, x=Inches(0.6), y=Inches(1.6), w=None):   # a matplotlib figure or the logo
    s.shapes.add_picture(path, x, y, width=w or (W - Inches(1.2)))

prs.save("output.pptx")
```

Notes:
- Take colours and the logo from the company's own decks or proposals (`format.md`); the values
  above are placeholders. Put the logo on the title slide and small on every slide if the
  company does.
- Draw figures with matplotlib at 13.3 x 5 inches, 200 dpi, with text large enough to read from
  the back of a room, and place them with `picture`.
- Text boxes do not shrink to fit: keep titles to two lines and check EVERY slide with
  `view_my_document` (it shows slides as pages). Fix any text that runs off the slide or over
  another shape, then rebuild.
- `run_python` reports the slide count as `pages`.

## Your final answer

The same JSON as `writing-guide.md`, with `pages` = the number of slides, and in `choices` the
time budget: minutes per section against the limit.
