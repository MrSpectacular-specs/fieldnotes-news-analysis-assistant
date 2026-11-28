"""PDF and DOCX rendering for citation-validated report snapshots."""

from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from docx import Document
from docx.shared import Inches, Pt
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)


def citation_label(citation: dict) -> str:
    return (
        f"Article #{citation['article_id']} · {citation.get('outlet_name') or 'Outlet unavailable'} · "
        f"Paragraph {citation['paragraph_index'] + 1}"
    )


def _pdf_styles():
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="ReportTitle", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=20, leading=24, textColor=colors.HexColor("#294b43"), alignment=TA_LEFT, spaceAfter=4))
    styles.add(ParagraphStyle(name="ReportMeta", parent=styles["Normal"], fontSize=8, textColor=colors.HexColor("#687a73"), leading=11))
    styles.add(ParagraphStyle(name="ReportSection", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=12, leading=15, textColor=colors.HexColor("#315b4c"), spaceBefore=12, spaceAfter=6))
    styles.add(ParagraphStyle(name="ReportBody", parent=styles["BodyText"], fontSize=9, leading=13, spaceAfter=3))
    styles.add(ParagraphStyle(name="ReportCitation", parent=styles["BodyText"], fontSize=7, leading=10, textColor=colors.HexColor("#58796b"), leftIndent=8, spaceAfter=2))
    styles.add(ParagraphStyle(name="ReportQuote", parent=styles["BodyText"], fontName="Helvetica-Oblique", fontSize=8, leading=11, textColor=colors.HexColor("#68756f"), leftIndent=12, spaceAfter=5))
    return styles


def render_report_pdf(content: dict) -> bytes:
    """Render a small, text-only PDF; it never embeds source article bodies."""
    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=letter,
        rightMargin=0.65 * inch, leftMargin=0.65 * inch,
        topMargin=0.62 * inch, bottomMargin=0.62 * inch,
        title=content["header"]["topic"], author="News Analysis Assistant",
    )
    styles = _pdf_styles()
    story = [
        Paragraph(escape(content["header"]["topic"]), styles["ReportTitle"]),
        Paragraph(
            f"{escape(content['header']['date'])} · {content['header']['source_count']} sources · Cited analysis",
            styles["ReportMeta"],
        ),
        Spacer(1, 8),
        HRFlowable(width="100%", thickness=0.7, color=colors.HexColor("#d8e2da")),
    ]

    def heading(title: str):
        story.append(Paragraph(escape(title), styles["ReportSection"]))

    def narrative(text: str, citation: dict):
        return KeepTogether([
            Paragraph(escape(text), styles["ReportBody"]),
            Paragraph(escape(citation_label(citation)), styles["ReportCitation"]),
        ])

    cost = content.get("cost_control", {})
    known_cost = cost.get("known_cost_usd")
    cost_label = f"${known_cost:.4f}" if isinstance(known_cost, (int, float)) else "unavailable"
    story.append(Paragraph("Cost and runtime", styles["ReportSection"]))
    story.append(Paragraph(
        escape(
            f"Known cost {cost_label} · budget ${cost.get('budget_usd', 0.15):.2f} · "
            f"{cost.get('article_count', content['header']['source_count'])} articles · "
            f"{cost.get('elapsed_seconds', 0.0):.2f}s (target under {cost.get('target_seconds', 90.0):.0f}s)."
        ), styles["ReportBody"],
    ))
    if cost.get("truncated"):
        story.append(Paragraph(escape(cost.get("truncation_reason") or "Some analysis was omitted to protect the report cost cap."), styles["ReportBody"]))

    heading("Situation")
    story.extend(narrative(item["text"], item["citation"]) for item in content["situation"])
    heading("What happened")
    for index, item in enumerate(content["what_happened"], start=1):
        story.append(narrative(f"{index}. {item['text']}", item["citation"]))
    heading("Claim ledger")
    for item in content["claim_ledger"]:
        story.append(narrative(f"[{item.get('source_flag') or 'unclassified'}] {item['claim_text']}", item["citation"]))
    heading("Where outlets differ")
    if not content["differences"]:
        empty_text = cost.get("truncation_reason") if cost.get("truncated") else "No supported differences were identified in the selected grounded claims."
        story.append(Paragraph(escape(empty_text or "Comparison was omitted to protect the report cost cap."), styles["ReportBody"]))
    for item in content["differences"]:
        story.append(Paragraph(escape(item["statement"]), styles["ReportBody"]))
        for citation in item["citations"]:
            story.append(Paragraph(escape(citation_label(citation)), styles["ReportCitation"]))
    heading("What is not established")
    if not content["open_questions"]:
        empty_text = cost.get("truncation_reason") if cost.get("truncated") else "No explicit open questions were identified in the selected grounded claims."
        story.append(Paragraph(escape(empty_text or "Open-question synthesis was omitted to protect the report cost cap."), styles["ReportBody"]))
    for item in content["open_questions"]:
        story.append(Paragraph(escape(item["question"]), styles["ReportBody"]))
        for citation in item["citations"]:
            story.append(Paragraph(escape(citation_label(citation)), styles["ReportCitation"]))
            story.append(Paragraph(escape(f'“{citation["quote"]}”'), styles["ReportQuote"]))
    if content["coverage_gaps"]:
        story.append(Paragraph("Potential gaps in the reviewed claim ledger", styles["Heading3"]))
        story.append(Paragraph(escape(content["coverage_gap_disclaimer"]), styles["ReportMeta"]))
        for gap in content["coverage_gaps"]:
            story.append(Paragraph(escape(gap["topic"]), styles["ReportBody"]))
            story.append(Paragraph(escape(gap["note"]), styles["ReportMeta"]))
            for citation in gap["citations"]:
                story.append(Paragraph(escape(citation_label(citation)), styles["ReportCitation"]))
            for article_id in gap["unmentioned_article_ids"]:
                story.append(Paragraph(escape(f"No matching extracted claim for Article #{article_id}."), styles["ReportMeta"]))
    heading("Sources")
    for index, source in enumerate(content["sources"], start=1):
        title = source.get("title") or f"Article {source['article_id']}"
        outlet = source.get("outlet_name") or source.get("outlet_domain") or "Outlet unavailable"
        details = f"{outlet} — {title} · Article #{source['article_id']} · {source.get('published_at') or 'date not provided'}"
        if source.get("is_duplicate"):
            details += " · duplicate copy"
        story.append(Paragraph(escape(f"{index}. {details}"), styles["ReportBody"]))
        if source.get("url"):
            story.append(Paragraph(escape(source["url"]), styles["ReportCitation"]))

    document.build(story)
    return output.getvalue()


def render_report_docx(content: dict) -> bytes:
    """Render a DOCX snapshot containing report content and citations only."""
    document = Document()
    section = document.sections[0]
    section.top_margin = Inches(0.65)
    section.bottom_margin = Inches(0.65)
    section.left_margin = Inches(0.72)
    section.right_margin = Inches(0.72)
    normal = document.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(9)
    document.add_heading(content["header"]["topic"], level=0)
    document.add_paragraph(f"{content['header']['date']} · {content['header']['source_count']} sources · Cited analysis")
    cost = content.get("cost_control", {})
    known_cost = cost.get("known_cost_usd")
    cost_label = f"${known_cost:.4f}" if isinstance(known_cost, (int, float)) else "unavailable"
    document.add_heading("Cost and runtime", level=1)
    document.add_paragraph(
        f"Known cost {cost_label} · budget ${cost.get('budget_usd', 0.15):.2f} · "
        f"{cost.get('article_count', content['header']['source_count'])} articles · "
        f"{cost.get('elapsed_seconds', 0.0):.2f}s (target under {cost.get('target_seconds', 90.0):.0f}s)."
    )
    if cost.get("truncated"):
        document.add_paragraph(cost.get("truncation_reason") or "Some analysis was omitted to protect the report cost cap.")

    def section_heading(title: str):
        document.add_heading(title, level=1)

    def add_citation(citation: dict):
        p = document.add_paragraph()
        p.paragraph_format.left_indent = Inches(0.12)
        run = p.add_run(citation_label(citation))
        run.bold = True
        run.font.size = Pt(8)

    section_heading("Situation")
    for item in content["situation"]:
        document.add_paragraph(item["text"])
        add_citation(item["citation"])
    section_heading("What happened")
    for item in content["what_happened"]:
        document.add_paragraph(item["text"], style="List Number")
        add_citation(item["citation"])
    section_heading("Claim ledger")
    table = document.add_table(rows=1, cols=3)
    table.style = "Light Shading Accent 1"
    table.rows[0].cells[0].text = "Claim"
    table.rows[0].cells[1].text = "Sourcing"
    table.rows[0].cells[2].text = "Citation"
    for item in content["claim_ledger"]:
        cells = table.add_row().cells
        cells[0].text = item["claim_text"]
        cells[1].text = item.get("source_flag") or "unclassified"
        cite = item["citation"]
        cells[2].text = citation_label(cite)
    section_heading("Where outlets differ")
    if not content["differences"]:
        document.add_paragraph(cost.get("truncation_reason") if cost.get("truncated") else "No supported differences were identified in the selected grounded claims.")
    for item in content["differences"]:
        document.add_paragraph(item["statement"])
        for citation in item["citations"]:
            add_citation(citation)
    section_heading("What is not established")
    if not content["open_questions"]:
        document.add_paragraph(cost.get("truncation_reason") if cost.get("truncated") else "No explicit open questions were identified in the selected grounded claims.")
    for item in content["open_questions"]:
        document.add_paragraph(item["question"])
        for citation in item["citations"]:
            add_citation(citation)
    if content["coverage_gaps"]:
        document.add_heading("Potential gaps in the reviewed claim ledger", level=2)
        document.add_paragraph(content["coverage_gap_disclaimer"])
        for gap in content["coverage_gaps"]:
            document.add_paragraph(gap["topic"])
            document.add_paragraph(gap["note"])
            for citation in gap["citations"]:
                add_citation(citation)
            for article_id in gap["unmentioned_article_ids"]:
                document.add_paragraph(f"No matching extracted claim for Article #{article_id}.")
    section_heading("Sources")
    for source in content["sources"]:
        outlet = source.get("outlet_name") or source.get("outlet_domain") or "Outlet unavailable"
        title = source.get("title") or f"Article {source['article_id']}"
        paragraph = document.add_paragraph(style="List Number")
        paragraph.add_run(f"{outlet} — {title}. Article #{source['article_id']}. ")
        paragraph.add_run(source.get("published_at") or "date not provided")
        if source.get("is_duplicate"):
            paragraph.add_run(" · duplicate copy")
        if source.get("url"):
            document.add_paragraph(source["url"])
    output = BytesIO()
    document.save(output)
    return output.getvalue()
