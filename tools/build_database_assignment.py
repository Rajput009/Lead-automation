"""Build a styled, self-contained professor-ready DOCX from the database report Markdown.

Run from the EstateIQ project root:
    python3 tools/build_database_assignment.py
"""
from __future__ import annotations

from pathlib import Path
import re

import mistune
from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_LINE_SPACING
from docx.shared import Inches, Pt, RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[1]
MD_PATH = ROOT / "docs" / "DATABASE_DOCUMENTATION.md"
OUT_PATH = ROOT / "docs" / "ESTATEIQ_DATABASE_ASSIGNMENT.docx"

NAVY = "102A43"
TEAL = "087E8B"
TEAL_DARK = "086972"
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


def set_cell_margins(cell, top=72, start=92, bottom=72, end=92) -> None:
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


def set_cell_width(cell, width_inches: float) -> None:
    cell.width = Inches(width_inches)
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_w = tc_pr.find(qn("w:tcW"))
    if tc_w is None:
        tc_w = OxmlElement("w:tcW")
        tc_pr.append(tc_w)
    tc_w.set(qn("w:w"), str(int(width_inches * 1440)))
    tc_w.set(qn("w:type"), "dxa")


def set_table_borders(table, color=BORDER, size="5") -> None:
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.first_child_found_in("w:tblBorders")
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = qn(f"w:{edge}")
        element = borders.find(tag)
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), size)
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), color)


def set_repeat_table_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def set_cant_split(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    element = OxmlElement("w:cantSplit")
    tr_pr.append(element)


def set_paragraph_border(paragraph, *, edge="bottom", color=TEAL, size="12", space="5") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = p_pr.find(qn("w:pBdr"))
    if p_bdr is None:
        p_bdr = OxmlElement("w:pBdr")
        p_pr.append(p_bdr)
    border = OxmlElement(f"w:{edge}")
    border.set(qn("w:val"), "single")
    border.set(qn("w:sz"), size)
    border.set(qn("w:space"), space)
    border.set(qn("w:color"), color)
    p_bdr.append(border)


def set_keep(paragraph, *, next_paragraph=False, together=False) -> None:
    paragraph.paragraph_format.keep_with_next = next_paragraph
    paragraph.paragraph_format.keep_together = together


def set_run_font(run, *, name="Aptos", size=10.2, color=INK, bold=None, italic=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    run.font.size = Pt(size)
    run.font.color.rgb = rgb(color)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic


def add_field(paragraph, instruction: str) -> None:
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {instruction} "
    separate = OxmlElement("w:fldChar")
    separate.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = "1"
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run._r.extend([begin, instr, separate, text, end])
    set_run_font(run, size=8.5, color=MUTED)


def plain_text(nodes) -> str:
    result = []
    for node in nodes or []:
        kind = node.get("type")
        if kind in {"text", "codespan"}:
            result.append(node.get("raw", ""))
        elif kind in {"softbreak", "linebreak"}:
            result.append(" ")
        elif kind == "image":
            result.append(plain_text(node.get("children", [])))
        else:
            result.append(plain_text(node.get("children", [])))
    return "".join(result)


def add_inline(paragraph, nodes, *, size=10.2, color=INK, bold=False, italic=False, in_table=False):
    for node in nodes or []:
        kind = node.get("type")
        if kind == "text":
            run = paragraph.add_run(node.get("raw", ""))
            set_run_font(run, size=size, color=color, bold=bold, italic=italic)
        elif kind == "codespan":
            run = paragraph.add_run(node.get("raw", ""))
            set_run_font(run, name="Consolas", size=max(7.5, size - 0.7), color=TEAL_DARK, bold=bold)
            r_pr = run._element.get_or_add_rPr()
            shd = OxmlElement("w:shd")
            shd.set(qn("w:fill"), PALE_TEAL)
            r_pr.append(shd)
        elif kind == "strong":
            add_inline(paragraph, node.get("children", []), size=size, color=color, bold=True, italic=italic, in_table=in_table)
        elif kind == "emphasis":
            add_inline(paragraph, node.get("children", []), size=size, color=color, bold=bold, italic=True, in_table=in_table)
        elif kind == "link":
            children = node.get("children", [])
            link_text = plain_text(children)
            run = paragraph.add_run(link_text)
            set_run_font(run, size=size, color=TEAL_DARK, bold=bold, italic=italic)
            run.underline = True
        elif kind in {"softbreak", "linebreak"}:
            paragraph.add_run().add_break()
        elif kind == "image":
            alt = plain_text(node.get("children", []))
            run = paragraph.add_run(alt)
            set_run_font(run, size=size, color=MUTED, italic=True)
        elif kind in {"inline_html", "raw_html"}:
            raw = node.get("raw", "")
            if raw:
                run = paragraph.add_run(raw)
                set_run_font(run, size=size, color=color, bold=bold, italic=italic)
        else:
            if node.get("children"):
                add_inline(paragraph, node["children"], size=size, color=color, bold=bold, italic=italic, in_table=in_table)


def set_cell_paragraph(cell, ast_children, *, header=False, banded=False):
    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.space_before = Pt(0)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.line_spacing = 1.02
    add_inline(paragraph, ast_children, size=8.0 if not header else 8.1,
               color=WHITE if header else INK, bold=header, in_table=True)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    set_cell_margins(cell, top=68, start=82, bottom=68, end=82)
    if header:
        shade(cell, NAVY)
    elif banded:
        shade(cell, "F5F8FA")


def render_table(doc, node):
    head_node = next((child for child in node.get("children", []) if child.get("type") == "table_head"), None)
    body_node = next((child for child in node.get("children", []) if child.get("type") == "table_body"), None)
    if head_node is None:
        return
    header_cells = head_node.get("children", [])
    col_count = len(header_cells)
    rows = [row.get("children", []) for row in (body_node or {}).get("children", [])]
    table = doc.add_table(rows=1 + len(rows), cols=col_count)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    table.allow_autofit = False
    set_table_borders(table)
    if col_count == 5:
        widths = [1.18, 0.82, 1.20, 1.30, 2.55]
    elif col_count == 2:
        widths = [2.00, 5.05]
    elif col_count == 3:
        widths = [1.65, 2.10, 3.30]
    elif col_count == 4:
        widths = [1.45, 1.40, 1.75, 2.45]
    else:
        widths = [7.05 / col_count] * col_count
    for row_index, ast_row in enumerate([header_cells] + rows):
        row = table.rows[row_index]
        set_cant_split(row)
        if row_index == 0:
            set_repeat_table_header(row)
        for col_index in range(col_count):
            cell = row.cells[col_index]
            set_cell_width(cell, widths[col_index])
            ast_cell = ast_row[col_index] if col_index < len(ast_row) else {"children": []}
            children = ast_cell.get("children", [])
            set_cell_paragraph(cell, children, header=(row_index == 0), banded=(row_index % 2 == 0))
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(2)
    paragraph.paragraph_format.space_before = Pt(0)


def render_code(doc, raw: str):
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.left_indent = Inches(0.10)
    paragraph.paragraph_format.right_indent = Inches(0.07)
    paragraph.paragraph_format.space_before = Pt(3)
    paragraph.paragraph_format.space_after = Pt(7)
    paragraph.paragraph_format.line_spacing = 0.96
    paragraph.paragraph_format.keep_together = False
    p_pr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), "F2F5F8")
    p_pr.append(shd)
    lines = raw.rstrip("\n").split("\n")
    for index, line in enumerate(lines):
        run = paragraph.add_run(line)
        set_run_font(run, name="Consolas", size=7.15, color="334E68")
        if index != len(lines) - 1:
            run.add_break()


def render_list(doc, node, depth=0):
    ordered = bool(node.get("attrs", {}).get("ordered"))
    style_name = "List Number" if ordered else "List Bullet"
    if depth > 0:
        style_name = "List Number 2" if ordered else "List Bullet 2"
    for item in node.get("children", []):
        if item.get("type") != "list_item":
            continue
        children = item.get("children", [])
        text_blocks = [child for child in children if child.get("type") in {"block_text", "paragraph"}]
        nested = [child for child in children if child.get("type") == "list"]
        if text_blocks:
            p = doc.add_paragraph(style=style_name)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.line_spacing = 1.07
            for block in text_blocks:
                add_inline(p, block.get("children", []), size=10.1)
        for child in children:
            if child.get("type") not in {"block_text", "paragraph", "list"}:
                render_block(doc, child)
        for sublist in nested:
            render_list(doc, sublist, depth + 1)


def render_image(doc, node):
    image_url = node.get("attrs", {}).get("url", "")
    image_path = (MD_PATH.parent / image_url).resolve()
    alt = plain_text(node.get("children", []))
    if not image_path.is_file():
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(f"[Diagram image not found: {image_url}]")
        set_run_font(run, size=9, color="B44848", italic=True)
        return
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(2)
    p.paragraph_format.space_after = Pt(8)
    p.paragraph_format.keep_together = True
    run = p.add_run()
    picture = run.add_picture(str(image_path), width=Inches(6.95))
    picture._inline.docPr.set("descr", alt)
    picture._inline.docPr.set("title", alt)


def render_block(doc, node):
    kind = node.get("type")
    if kind in {"blank_line", "thematic_break"}:
        return
    if kind == "heading":
        level = node.get("attrs", {}).get("level", 2)
        style_name = {1: "Title", 2: "Heading 1", 3: "Heading 2", 4: "Heading 3"}.get(level, "Heading 3")
        p = doc.add_paragraph(style=style_name)
        p.paragraph_format.keep_with_next = True
        p.paragraph_format.keep_together = True
        add_inline(p, node.get("children", []), size=10.2)
        return
    if kind == "paragraph":
        children = node.get("children", [])
        images = [child for child in children if child.get("type") == "image"]
        if len(images) == 1 and len(children) == 1:
            render_image(doc, images[0])
            return
        p = doc.add_paragraph(style="Normal")
        p.paragraph_format.widow_control = True
        add_inline(p, children)
        return
    if kind == "block_code":
        render_code(doc, node.get("raw", ""))
        return
    if kind == "table":
        render_table(doc, node)
        return
    if kind == "list":
        render_list(doc, node)
        return
    if kind == "block_quote":
        for child in node.get("children", []):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.18)
            p.paragraph_format.right_indent = Inches(0.10)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(8)
            set_paragraph_border(p, edge="left", color=TEAL, size="20", space="8")
            add_inline(p, child.get("children", []), size=9.8, color=MUTED, italic=True)
        return
    for child in node.get("children", []) or []:
        render_block(doc, child)


def configure_styles(doc):
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "Aptos"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Aptos")
    normal.font.size = Pt(10.2)
    normal.font.color.rgb = rgb(INK)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.12
    normal.paragraph_format.widow_control = True

    title = styles["Title"]
    title.font.name = "Aptos Display"
    title._element.rPr.rFonts.set(qn("w:eastAsia"), "Aptos Display")
    title.font.size = Pt(26)
    title.font.bold = True
    title.font.color.rgb = rgb(NAVY)
    title.paragraph_format.space_after = Pt(7)

    settings = [
        ("Heading 1", 17.0, NAVY, 13, 6),
        ("Heading 2", 12.8, TEAL_DARK, 10, 4),
        ("Heading 3", 10.8, NAVY, 8, 3),
    ]
    for name, size, color, before, after in settings:
        style = styles[name]
        style.font.name = "Aptos Display"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "Aptos Display")
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = rgb(color)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True
        style.paragraph_format.keep_together = True

    for name in ("List Bullet", "List Number", "List Bullet 2", "List Number 2"):
        if name in styles:
            style = styles[name]
            style.font.name = "Aptos"
            style.font.size = Pt(10.0)
            style.font.color.rgb = rgb(INK)


def configure_page(doc):
    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11)
    section.top_margin = Inches(0.72)
    section.bottom_margin = Inches(0.68)
    section.left_margin = Inches(0.70)
    section.right_margin = Inches(0.70)
    section.header_distance = Inches(0.34)
    section.footer_distance = Inches(0.34)
    section.different_first_page_header_footer = True

    header = section.header
    p = header.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run("ESTATEIQ   /   DATABASE DESIGN & DOCUMENTATION")
    set_run_font(run, size=8.0, color=TEAL_DARK, bold=True)
    set_paragraph_border(p, edge="bottom", color=BORDER, size="5", space="3")

    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p.paragraph_format.space_before = Pt(2)
    run = p.add_run("EstateIQ  •  SQLite schema  •  Page ")
    set_run_font(run, size=8.2, color=MUTED)
    add_field(p, "PAGE")
    first_header = section.first_page_header
    first_footer = section.first_page_footer
    first_header.paragraphs[0].text = ""
    first_footer.paragraphs[0].text = ""

    update = OxmlElement("w:updateFields")
    update.set(qn("w:val"), "true")
    doc.settings.element.append(update)


def add_cover(doc):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(48)
    p.paragraph_format.space_after = Pt(10)
    run = p.add_run("DATABASE DESIGN ASSIGNMENT   /   2026")
    set_run_font(run, size=10.5, color=TEAL_DARK, bold=True)

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(9)
    p.paragraph_format.space_after = Pt(1)
    run = p.add_run("EstateIQ")
    set_run_font(run, name="Aptos Display", size=38, color=NAVY, bold=True)

    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(10)
    run = p.add_run("Database Design & Documentation")
    set_run_font(run, name="Aptos Display", size=23, color=TEAL_DARK, bold=True)

    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(17)
    p.paragraph_format.line_spacing = 1.12
    run = p.add_run("A complete academic and technical description of the implemented SQLite database, its integrity rules, and the relationships that support the CRM and installment-collection workflows.")
    set_run_font(run, size=12.0, color=MUTED)
    set_paragraph_border(p, edge="bottom", color=TEAL, size="18", space="10")

    meta = doc.add_table(rows=5, cols=2)
    meta.alignment = WD_TABLE_ALIGNMENT.LEFT
    meta.autofit = False
    meta.allow_autofit = False
    widths = [1.65, 5.25]
    labels = [
        ("Prepared by", "____________________________________________"),
        ("Course / section", "____________________________________________"),
        ("Instructor", "____________________________________________"),
        ("Submission date", "2 December 2026"),
        ("Database engine", "SQLite"),
    ]
    for i, (label, value) in enumerate(labels):
        row = meta.rows[i]
        set_cant_split(row)
        for j, text in enumerate((label, value)):
            cell = row.cells[j]
            set_cell_width(cell, widths[j])
            set_cell_margins(cell, top=105, start=120, bottom=105, end=120)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            r = p.add_run(text)
            set_run_font(r, size=10.0, color=TEAL_DARK if j == 0 else INK, bold=(j == 0))
            if i % 2 == 0:
                shade(cell, "F4F8FA")
    set_table_borders(meta, color="E5ECF1", size="4")

    doc.add_paragraph().paragraph_format.space_after = Pt(10)
    callout = doc.add_table(rows=1, cols=1)
    callout.alignment = WD_TABLE_ALIGNMENT.CENTER
    callout.autofit = False
    callout.allow_autofit = False
    set_table_borders(callout, color="CBE3E2", size="7")
    cell = callout.cell(0, 0)
    set_cell_width(cell, 6.9)
    set_cell_margins(cell, top=150, start=180, bottom=150, end=180)
    shade(cell, PALE_TEAL)
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run("SCOPE AT A GLANCE")
    set_run_font(r, size=8.6, color=TEAL_DARK, bold=True)
    p2 = cell.add_paragraph()
    p2.paragraph_format.space_after = Pt(0)
    r = p2.add_run("10 implemented tables   •   3 visual diagrams   •   Full column data dictionary   •   Current DDL + API-level integrity rules")
    set_run_font(r, size=9.2, color=INK)
    p3 = doc.add_paragraph()
    p3.paragraph_format.space_before = Pt(12)
    p3.paragraph_format.space_after = Pt(0)
    p3.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p3.add_run("Source of truth: backend/app.py (SCHEMA) and backend/seed.py. Demo data is synthetic.")
    set_run_font(r, size=8.6, color=MUTED, italic=True)


def add_contents(doc, headings):
    doc.add_page_break()
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(15)
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run("Report map")
    set_run_font(run, name="Aptos Display", size=22, color=NAVY, bold=True)
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(11)
    run = p.add_run("A section-by-section guide to the assignment. The page-numbered footer begins after the cover.")
    set_run_font(run, size=10.0, color=MUTED)

    toc = doc.add_table(rows=1 + len(headings), cols=2)
    toc.alignment = WD_TABLE_ALIGNMENT.CENTER
    toc.autofit = False
    toc.allow_autofit = False
    set_table_borders(toc, color=BORDER, size="5")
    widths = [0.78, 6.27]
    header = toc.rows[0]
    set_repeat_table_header(header)
    for j, text in enumerate(("PART", "SECTION / TOPIC")):
        cell = header.cells[j]
        set_cell_width(cell, widths[j])
        set_cell_margins(cell, top=85, start=100, bottom=85, end=100)
        shade(cell, NAVY)
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(text)
        set_run_font(r, size=8.4, color=WHITE, bold=True)
    for i, title in enumerate(headings, start=1):
        row = toc.rows[i]
        set_cant_split(row)
        for j, text in enumerate((f"{i:02d}", title)):
            cell = row.cells[j]
            set_cell_width(cell, widths[j])
            set_cell_margins(cell, top=83, start=105, bottom=83, end=105)
            if i % 2 == 0:
                shade(cell, "F5F8FA")
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            r = p.add_run(text)
            set_run_font(r, size=9.1, color=TEAL_DARK if j == 0 else INK, bold=(j == 0))

    note = doc.add_paragraph()
    note.paragraph_format.space_before = Pt(10)
    note.paragraph_format.space_after = Pt(0)
    run = note.add_run("Reading note: the data dictionary describes every column; relationship and transaction sections clarify which rules are enforced in SQLite versus the Flask API.")
    set_run_font(run, size=9.1, color=MUTED, italic=True)
    doc.add_page_break()


def main():
    markdown = MD_PATH.read_text(encoding="utf-8")
    content_start = markdown.find("## Abstract")
    if content_start < 0:
        raise SystemExit("Could not find the Abstract section in DATABASE_DOCUMENTATION.md")
    content_md = markdown[content_start:]
    parser = mistune.create_markdown(renderer="ast", plugins=["table"])
    ast = parser(content_md)
    heading_titles = [
        plain_text(node.get("children", []))
        for node in ast
        if node.get("type") == "heading" and node.get("attrs", {}).get("level") == 2
    ]

    doc = Document()
    configure_styles(doc)
    configure_page(doc)
    doc.core_properties.title = "EstateIQ Database Design & Documentation"
    doc.core_properties.subject = "Relational database assignment: current SQLite schema, relationships, constraints, and data dictionary"
    doc.core_properties.author = "EstateIQ Project Documentation"
    doc.core_properties.keywords = "EstateIQ, SQLite, database, ERD, schema, data dictionary, assignment"
    doc.core_properties.comments = "Generated from docs/DATABASE_DOCUMENTATION.md and current project schema references."

    add_cover(doc)
    add_contents(doc, heading_titles)
    for node in ast:
        render_block(doc, node)

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT_PATH)
    print(f"Wrote {OUT_PATH.relative_to(ROOT)} ({OUT_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
