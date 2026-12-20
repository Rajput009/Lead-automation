"""Build a styled, submission-ready DOCX from docs/FYP_DOCUMENTATION.md.

Run from the EstateIQ project root:
    .venv/Scripts/python.exe tools/build_fyp_documentation.py
"""
from __future__ import annotations

from pathlib import Path
import re

import mistune
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
MD_PATH = ROOT / "docs" / "FYP_DOCUMENTATION.md"
OUT_PATH = ROOT / "docs" / "FYP_DOCUMENTATION.docx"

NAVY = "102A43"
TEAL = "087E8B"
INK = "243B53"
MUTED = "627D98"
PALE = "F3F7FA"
PALE_TEAL = "E8F5F4"
BORDER = "D8E2EA"
WHITE = "FFFFFF"
GOLD = "D29B36"


def rgb(hex_value: str) -> RGBColor:
    return RGBColor.from_string(hex_value)


def shade(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)
    shd.set(qn("w:val"), "clear")


def set_cell_margins(cell, top=72, start=96, bottom=72, end=96) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for margin, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{margin}"))
        if node is None:
            node = OxmlElement(f"w:{margin}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color: str = BORDER, sz: str = "4") -> None:
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is not None:
        tbl_pr.remove(borders)
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), sz)
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        borders.append(el)
    tbl_pr.append(borders)


def add_bottom_border(paragraph, color: str = TEAL, sz: str = "12") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), sz)
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), color)
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def add_page_number_field(paragraph) -> None:
    run = paragraph.add_run()
    run.font.size = Pt(8.5)
    run.font.color.rgb = rgb(MUTED)
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")
    instr_text = OxmlElement("w:instrText")
    instr_text.set(qn("xml:space"), "preserve")
    instr_text.text = "PAGE"
    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "end")
    run._r.extend([fld_char1, instr_text, fld_char2])


def add_cover_page(doc: Document) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(36)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("FINAL YEAR PROJECT DOCUMENTATION · PHASE I")
    r.font.name = "Calibri"
    r.font.size = Pt(11)
    r.font.bold = True
    r.font.color.rgb = rgb(TEAL)

    title = doc.add_paragraph()
    title.paragraph_format.space_before = Pt(24)
    title.paragraph_format.space_after = Pt(10)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = title.add_run("AI-Powered Lead Automation\nand Management System")
    tr.font.name = "Calibri"
    tr.font.size = Pt(28)
    tr.font.bold = True
    tr.font.color.rgb = rgb(NAVY)

    sub = doc.add_paragraph()
    sub.paragraph_format.space_after = Pt(28)
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sr = sub.add_run("EstateIQ — Real-Estate CRM, ML Lead Scoring & Installment Tracking\n(Implementation-Aligned Edition · Flask + SQLite + Bootstrap 5)")
    sr.font.name = "Calibri"
    sr.font.size = Pt(12)
    sr.font.italic = True
    sr.font.color.rgb = rgb(MUTED)

    add_bottom_border(sub, color=GOLD, sz="18")

    def add_centered_label(text: str, space_before: int = 24, bold: bool = True, color: str = TEAL, size: int = 11):
        lp = doc.add_paragraph()
        lp.paragraph_format.space_before = Pt(space_before)
        lp.paragraph_format.space_after = Pt(6)
        lp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        lr = lp.add_run(text)
        lr.font.name = "Calibri"
        lr.font.size = Pt(size)
        lr.font.bold = bold
        lr.font.color.rgb = rgb(color)

    add_centered_label("DEVELOPED BY", space_before=36)
    members_tbl = doc.add_table(rows=3, cols=2)
    members_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(members_tbl, color=BORDER, sz="4")
    members = [
        ("Member 01  [Fill Name]", "UOC-CS-F2023-001"),
        ("Member 02  [Fill Name]", "UOC-IT-F2023-002"),
        ("Member 03  [Fill Name]", "UOC-CS-F2023-003"),
    ]
    for i, (name, roll) in enumerate(members):
        c0, c1 = members_tbl.rows[i].cells
        c0.width = Inches(2.9)
        c1.width = Inches(2.1)
        shade(c0, PALE if i % 2 == 0 else WHITE)
        shade(c1, PALE if i % 2 == 0 else WHITE)
        set_cell_margins(c0, top=80, start=120, bottom=80, end=120)
        set_cell_margins(c1, top=80, start=120, bottom=80, end=120)
        p0 = c0.paragraphs[0]
        p0.alignment = WD_ALIGN_PARAGRAPH.LEFT
        r0 = p0.add_run(name)
        r0.font.size = Pt(11)
        r0.font.bold = True
        r0.font.color.rgb = rgb(NAVY)
        p1 = c1.paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        r1 = p1.add_run(roll)
        r1.font.size = Pt(10.5)
        r1.font.color.rgb = rgb(INK)

    add_centered_label("SUPERVISED BY", space_before=30)
    add_centered_label("Supervisor Name  [Fill Actual Name]", space_before=2, bold=True, color=NAVY, size=12)

    add_centered_label("COLLABORATION PARTNER", space_before=26)
    add_centered_label("Aamer Habib Group", space_before=2, bold=False, color=INK, size=11.5)

    dept = doc.add_paragraph()
    dept.paragraph_format.space_before = Pt(46)
    dept.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for line, bold, color, sz in [
        ("Department of Computer Science & Information Technology\n", True, NAVY, 11.5),
        ("Faculty of Computing & Information Technology\n", False, INK, 11),
        ("The University of Chakwal\n", True, NAVY, 12),
        ("Bachelor of Science in Computer Science / Information Technology (2023–2027)", False, MUTED, 10.5),
    ]:
        rr = dept.add_run(line)
        rr.font.name = "Calibri"
        rr.font.size = Pt(sz)
        rr.font.bold = bold
        rr.font.color.rgb = rgb(color)

    brk = doc.add_paragraph()
    brk.add_run().add_break(WD_BREAK.PAGE)


def add_inline_runs(paragraph, children, default_color: str = INK, default_size: float = 9.5) -> None:
    for node in children:
        ntype = node.get("type")
        if ntype == "text":
            r = paragraph.add_run(node.get("raw", ""))
            r.font.name = "Calibri"
            r.font.size = Pt(default_size)
            r.font.color.rgb = rgb(default_color)
        elif ntype == "strong":
            before = len(paragraph.runs)
            add_inline_runs(paragraph, node.get("children", []), default_color, default_size)
            for r in paragraph.runs[before:]:
                r.font.bold = True
        elif ntype == "emphasis":
            before = len(paragraph.runs)
            add_inline_runs(paragraph, node.get("children", []), default_color, default_size)
            for r in paragraph.runs[before:]:
                r.font.italic = True
        elif ntype == "codespan":
            r = paragraph.add_run(node.get("raw", ""))
            r.font.name = "Consolas"
            r.font.size = Pt(max(default_size - 0.8, 7.5))
            r.font.color.rgb = rgb(TEAL)
        elif ntype == "link":
            before = len(paragraph.runs)
            add_inline_runs(paragraph, node.get("children", []), TEAL, default_size)
            for r in paragraph.runs[before:]:
                r.font.underline = True
        elif ntype == "softbreak":
            paragraph.add_run(" ")
        elif ntype == "linebreak":
            paragraph.add_run().add_break()


def render_table(doc: Document, token) -> None:
    head_cells = []
    body_rows = []
    for child in token.get("children", []):
        if child.get("type") == "table_head":
            head_cells = child.get("children", [])
        elif child.get("type") == "table_body":
            body_rows = child.get("children", [])
    ncols = max(len(head_cells), max((len(r.get("children", [])) for r in body_rows), default=0))
    if ncols == 0:
        return

    table = doc.add_table(rows=1 + len(body_rows), cols=ncols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    set_table_borders(table, color=BORDER, sz="4")

    hdr_row = table.rows[0]
    tr_pr = hdr_row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))

    for idx, cell_tok in enumerate(head_cells):
        cell = hdr_row.cells[idx]
        shade(cell, NAVY)
        set_cell_margins(cell, top=64, start=76, bottom=64, end=76)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        add_inline_runs(p, cell_tok.get("children", []), default_color=WHITE, default_size=8.5)
        for r in p.runs:
            r.font.bold = True

    for r_i, row_tok in enumerate(body_rows):
        row = table.rows[r_i + 1]
        bg = PALE if r_i % 2 == 1 else WHITE
        for c_i, cell_tok in enumerate(row_tok.get("children", [])):
            cell = row.cells[c_i]
            shade(cell, bg)
            set_cell_margins(cell, top=52, start=76, bottom=52, end=76)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
            add_inline_runs(p, cell_tok.get("children", []), default_color=INK, default_size=8.2)

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(0)
    spacer.paragraph_format.space_after = Pt(6)


def render_callout(doc: Document, children) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl, color=TEAL, sz="6")
    cell = tbl.rows[0].cells[0]
    shade(cell, PALE_TEAL)
    set_cell_margins(cell, top=90, start=140, bottom=90, end=140)
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    for ch in children:
        if ch.get("type") == "paragraph":
            add_inline_runs(p, ch.get("children", []), default_color=NAVY, default_size=9.0)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_after = Pt(6)


def render_code_block(doc: Document, raw: str, lang: str) -> None:
    label = f"Diagram Source ({lang})" if lang else "Code Block"
    lp = doc.add_paragraph()
    lp.paragraph_format.space_before = Pt(4)
    lp.paragraph_format.space_after = Pt(2)
    lr = lp.add_run(label)
    lr.font.size = Pt(8.0)
    lr.font.bold = True
    lr.font.color.rgb = rgb(MUTED)

    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl, color=BORDER, sz="4")
    cell = tbl.rows[0].cells[0]
    shade(cell, PALE)
    set_cell_margins(cell, top=70, start=100, bottom=70, end=100)
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run(raw.rstrip())
    r.font.name = "Consolas"
    r.font.size = Pt(7.5)
    r.font.color.rgb = rgb(NAVY)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_after = Pt(4)


def render_list(doc: Document, token, level: int = 0) -> None:
    ordered = token.get("attrs", {}).get("ordered", False)
    for idx, item in enumerate(token.get("children", []), start=1):
        prefix = f"{idx}. " if ordered else "• "
        for ch in item.get("children", []):
            ctype = ch.get("type")
            if ctype in ("paragraph", "block_text"):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Inches(0.28 + level * 0.22)
                p.paragraph_format.first_line_indent = Inches(-0.14)
                p.paragraph_format.space_before = Pt(1)
                p.paragraph_format.space_after = Pt(2.5)
                pr = p.add_run(prefix)
                pr.font.name = "Calibri"
                pr.font.size = Pt(9.2)
                pr.font.bold = True
                pr.font.color.rgb = rgb(TEAL)
                add_inline_runs(p, ch.get("children", []), default_color=INK, default_size=9.2)
                prefix = "   "
            elif ctype == "list":
                render_list(doc, ch, level + 1)


def build() -> None:
    md_text = MD_PATH.read_text(encoding="utf-8")
    # Remove top cover block since we generate a styled Word cover page
    split_marker = "## Table of Contents"
    if split_marker in md_text:
        md_text = md_text[md_text.index(split_marker):]

    parser = mistune.create_markdown(renderer="ast", plugins=["table"])
    tokens = parser(md_text)

    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.75)
        section.bottom_margin = Inches(0.75)
        section.left_margin = Inches(0.75)
        section.right_margin = Inches(0.75)
        section.different_first_page_header_footer = True

        hp = section.header.paragraphs[0]
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        hr = hp.add_run("EstateIQ · AI-Powered Lead Automation and Management System (FYP Documentation)")
        hr.font.size = Pt(8)
        hr.font.color.rgb = rgb(MUTED)

        fp = section.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        fr = fp.add_run("The University of Chakwal  |  Page ")
        fr.font.size = Pt(8.5)
        fr.font.color.rgb = rgb(MUTED)
        add_page_number_field(fp)

    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(9.5)
    normal.font.color.rgb = rgb(INK)

    add_cover_page(doc)

    for tok in tokens:
        ttype = tok.get("type")
        if ttype == "heading":
            lvl = tok.get("attrs", {}).get("level", 2)
            text = "".join(c.get("raw", "") for c in tok.get("children", []))
            if lvl == 2 and re.match(r"^Chapter \d+:", text):
                brk = doc.add_paragraph()
                brk.add_run().add_break(WD_BREAK.PAGE)
            p = doc.add_paragraph()
            p.paragraph_format.keep_with_next = True
            if lvl <= 2:
                p.paragraph_format.space_before = Pt(14)
                p.paragraph_format.space_after = Pt(6)
                add_inline_runs(p, tok.get("children", []), default_color=NAVY, default_size=16 if lvl == 2 else 18)
                for r in p.runs:
                    r.font.bold = True
                add_bottom_border(p, color=TEAL, sz="12")
            elif lvl == 3:
                p.paragraph_format.space_before = Pt(10)
                p.paragraph_format.space_after = Pt(4)
                add_inline_runs(p, tok.get("children", []), default_color=TEAL, default_size=12.5)
                for r in p.runs:
                    r.font.bold = True
            else:
                p.paragraph_format.space_before = Pt(7)
                p.paragraph_format.space_after = Pt(3)
                add_inline_runs(p, tok.get("children", []), default_color=NAVY, default_size=10.5)
                for r in p.runs:
                    r.font.bold = True
        elif ttype == "paragraph":
            children = tok.get("children", [])
            if len(children) == 1 and children[0].get("type") == "image":
                img_tok = children[0]
                rel = img_tok.get("attrs", {}).get("url", "")
                alt = "".join(c.get("raw", "") for c in img_tok.get("children", []))
                img_path = ROOT / "docs" / rel
                if img_path.exists():
                    ip = doc.add_paragraph()
                    ip.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    ip.paragraph_format.space_before = Pt(4)
                    ip.paragraph_format.space_after = Pt(2)
                    ip.add_run().add_picture(str(img_path), width=Inches(6.6))
                    cp = doc.add_paragraph()
                    cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    cp.paragraph_format.space_after = Pt(8)
                    cr = cp.add_run(f"Screenshot: {alt}")
                    cr.font.size = Pt(8.2)
                    cr.font.italic = True
                    cr.font.color.rgb = rgb(MUTED)
            else:
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(2)
                p.paragraph_format.space_after = Pt(5)
                p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
                p.paragraph_format.line_spacing = 1.15
                add_inline_runs(p, children, default_color=INK, default_size=9.5)
        elif ttype == "table":
            render_table(doc, tok)
        elif ttype == "list":
            render_list(doc, tok)
        elif ttype == "block_quote":
            render_callout(doc, tok.get("children", []))
        elif ttype == "block_code":
            lang = tok.get("attrs", {}).get("info", "") or ""
            render_code_block(doc, tok.get("raw", ""), lang)
        elif ttype == "thematic_break":
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(4)
            add_bottom_border(p, color=BORDER, sz="6")

    doc.save(OUT_PATH)
    print(f"Built {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build()
