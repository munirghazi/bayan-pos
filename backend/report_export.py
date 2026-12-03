"""Excel and PDF files of a reports-centre report, on the tenant's letterhead.

The letterhead uses the organisation's logo, display name, colours and legal identity
(VAT / CR / unified number, address) from its settings. PDF is rendered by WeasyPrint with
the bundled Cairo font (OFL), so Arabic shaping and right-to-left order are correct on the
server too (scheduled e-mails have no browser).
"""
from __future__ import annotations

import html
import io
import os
import re

from sqlalchemy import text

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(BASE_DIR, "assets", "fonts", "Cairo.ttf")
DEFAULT_PRIMARY = "#2254A4"
DEFAULT_ACCENT = "#4DBA7F"
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


# ===================================================================== letterhead

def brand(db) -> dict:
    import invoicing as inv
    s = inv.seller_snapshot(db)
    st = db.execute(text("SELECT brand_name, logo_url, primary_color, accent_color FROM tenant_settings LIMIT 1")
                    ).mappings().first() or {}
    t = db.execute(text("SELECT show_powered_by FROM tenants "
                        "WHERE id = NULLIF(current_setting('app.current_tenant', true), '')::integer")).first()
    ids = []
    if s.get("vat_registered") and s.get("vat_number"):
        ids.append(f"الرقم الضريبي {s['vat_number']}")
    if s.get("cr_number"):
        ids.append(f"س.ت {s['cr_number']}")
    elif s.get("unified_number"):
        ids.append(f"الرقم الموحد {s['unified_number']}")
    if s.get("license_number"):
        ids.append(f"ترخيص {s['license_number']}")
    addr = "، ".join(x for x in (s.get("district"), s.get("city")) if x)
    logo = None
    url = (st.get("logo_url") or "").strip()
    if url.startswith("/uploads/") and ".." not in url:
        path = os.path.join(BASE_DIR, url.lstrip("/"))
        if os.path.isfile(path):
            logo = path

    def color(v, default):
        v = (v or "").strip()
        return v if _HEX.match(v) else default

    return {"name": (st.get("brand_name") or "").strip() or s.get("name") or "",
            "legal_name": s.get("name") or "", "ids": " · ".join(ids), "address": addr, "logo": logo,
            "primary": color(st.get("primary_color"), DEFAULT_PRIMARY),
            "accent": color(st.get("accent_color"), DEFAULT_ACCENT),
            "powered_by": bool(t[0]) if t else True}


# ===================================================================== formatting

def fmt(value, type_: str, row: dict | None = None) -> str:
    if value is None or value == "":
        return "—"
    if row and row.get("_pct") and type_ == "money":
        type_ = "percent"
    if type_ == "money":
        return f"{float(value):,.2f}"
    if type_ == "qty":
        v = float(value)
        return f"{v:,.3f}".rstrip("0").rstrip(".") if v != int(v) else f"{int(v):,}"
    if type_ == "int":
        return f"{int(value):,}"
    if type_ == "percent":
        return f"{float(value):.1f}%"
    return str(value)


def _numeric(type_: str) -> bool:
    return type_ in ("money", "qty", "int", "percent")


def filename(report: dict, ext: str) -> str:
    p = report.get("params") or {}
    stamp = p.get("as_of") if report["key"] == "stock_valuation" else \
        f"{p.get('date_from', '')}_{p.get('date_to', '')}"
    safe = re.sub(r"[^\w؀-ۿ-]+", "_", report["title"]).strip("_")
    return f"{report['code']}_{safe}_{stamp}.{ext}"


# ===================================================================== Excel

def to_xlsx(report: dict, b: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    primary = b["primary"].lstrip("#").upper()
    wb = Workbook()
    ws = wb.active
    ws.title = (report["code"] + " " + report["title"])[:31]
    ws.sheet_view.rightToLeft = True
    ws.sheet_view.showGridLines = False
    width = max([len(s["columns"]) for s in report["sections"]] + [4])
    thin = Side(style="thin", color="D1D5DB")
    border = Border(top=thin, bottom=thin, left=thin, right=thin)
    right = Alignment(horizontal="right", vertical="center", wrap_text=True)

    row = 1
    if b.get("logo"):
        try:
            from openpyxl.drawing.image import Image as XLImage
            from PIL import Image as PILImage
            im = PILImage.open(b["logo"])
            im.thumbnail((240, 64))
            buf = io.BytesIO()
            im.save(buf, format="PNG")
            buf.seek(0)
            pic = XLImage(buf)
            ws.add_image(pic, f"{get_column_letter(width)}1")     # left edge in an RTL sheet
        except Exception:  # noqa: BLE001 - a broken logo must not break the report
            pass

    def line(text_, size=10, bold=False, color="111827"):
        nonlocal row
        ws.cell(row=row, column=1, value=text_).font = Font(name="Cairo", size=size, bold=bold, color=color)
        ws.cell(row=row, column=1).alignment = Alignment(horizontal="right")
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=max(1, width - 1))
        row += 1

    line(b["name"], 14, True, primary)
    if b["ids"] or b["address"]:
        line(" · ".join(x for x in (b["ids"], b["address"]) if x), 9, False, "4B5563")
    row += 1
    line(f"{report['code']} — {report['title']}", 13, True)
    if report.get("filters"):
        line(" | ".join(report["filters"]), 10, False, "374151")
    line(f"أُعدّ في {report['generated_at']}", 9, False, "6B7280")
    row += 1

    if report.get("summary"):
        for s in report["summary"]:
            ws.cell(row=row, column=1, value=s["label"]).font = Font(name="Cairo", bold=True)
            c = ws.cell(row=row, column=2, value=s["value"])
            c.font = Font(name="Cairo")
            _xl_format(c, s["type"])
            row += 1
        row += 1

    head_fill = PatternFill("solid", fgColor=primary)
    tot_fill = PatternFill("solid", fgColor="EEF2FF")
    for sec in report["sections"]:
        cols = sec["columns"]
        if sec.get("title"):
            ws.cell(row=row, column=1, value=sec["title"]).font = Font(name="Cairo", size=11, bold=True)
            row += 1
        for j, col in enumerate(cols, 1):
            c = ws.cell(row=row, column=j, value=col["label"])
            c.font = Font(name="Cairo", bold=True, color="FFFFFF")
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = border
        header_row = row
        row += 1
        for r in sec["rows"]:
            for j, col in enumerate(cols, 1):
                c = ws.cell(row=row, column=j, value=r.get(col["key"]))
                c.font = Font(name="Cairo", bold=bool(r.get("_bold")))
                c.border = border
                t = "percent" if (r.get("_pct") and col["type"] == "money") else col["type"]
                _xl_format(c, t)
                if not _numeric(t):
                    c.alignment = right
            row += 1
        if sec.get("totals"):
            for j, col in enumerate(cols, 1):
                c = ws.cell(row=row, column=j, value=sec["totals"].get(col["key"]))
                c.font = Font(name="Cairo", bold=True)
                c.fill = tot_fill
                c.border = border
                _xl_format(c, col["type"])
            row += 1
        if len(report["sections"]) == 1:
            ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
        row += 1

    for n in report.get("notes") or []:
        line("• " + n, 9, False, "4B5563")
    if b.get("powered_by"):
        line("صادر من سهل نقطة البيع", 8, False, "9CA3AF")

    for j in range(1, width + 1):
        longest = 10
        for sec in report["sections"]:
            if j <= len(sec["columns"]):
                col = sec["columns"][j - 1]
                longest = max(longest, len(col["label"]) + 2,
                              *[len(fmt(r.get(col["key"]), col["type"])) + 2 for r in sec["rows"][:500]] or [0])
        ws.column_dimensions[get_column_letter(j)].width = min(longest * 1.15, 48)
    ws.print_options.horizontalCentered = True
    ws.page_setup.orientation = "landscape" if width > 7 else "portrait"
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToHeight = 0

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _xl_format(cell, type_):
    from openpyxl.styles import Alignment
    if type_ == "money":
        cell.number_format = "#,##0.00"
    elif type_ == "qty":
        cell.number_format = "#,##0.###"
    elif type_ == "int":
        cell.number_format = "#,##0"
    elif type_ == "percent":
        cell.number_format = '0.0"%"'
    if _numeric(type_):
        cell.alignment = Alignment(horizontal="left", vertical="center")


# ===================================================================== PDF

def _e(v) -> str:
    return html.escape(str(v), quote=True)


def to_html(report: dict, b: dict) -> str:
    width = max([len(s["columns"]) for s in report["sections"]] + [1])
    landscape = width > 7
    p, a = b["primary"], b["accent"]
    logo = (f'<img class="logo" src="file://{_e(b["logo"])}">' if b.get("logo") else "")
    sub = " · ".join(x for x in (b["ids"], b["address"]) if x)
    filters = "".join(f'<span class="chip">{_e(f)}</span>' for f in report.get("filters") or [])
    summary = "".join(
        f'<div class="card"><div class="lbl">{_e(s["label"])}</div>'
        f'<div class="val" dir="ltr">{_e(fmt(s["value"], s["type"]))}</div></div>'
        for s in report.get("summary") or [])

    sections = []
    for sec in report["sections"]:
        cols = sec["columns"]
        head = "".join(f'<th class="{"num" if _numeric(c["type"]) else ""}">{_e(c["label"])}</th>' for c in cols)
        body = []
        for r in sec["rows"]:
            cells = []
            for c in cols:
                t = c["type"]
                v = fmt(r.get(c["key"]), t, r)
                cells.append(f'<td class="num"><span dir="ltr">{_e(v)}</span></td>' if _numeric(t)
                             else f"<td>{_e(v)}</td>")
            body.append(f'<tr class="{"b" if r.get("_bold") else ""}">{"".join(cells)}</tr>')
        if not sec["rows"]:
            body.append(f'<tr><td colspan="{len(cols)}" class="empty">لا توجد بيانات في هذه الفترة</td></tr>')
        foot = ""
        if sec.get("totals"):
            tds = "".join(
                (f'<td class="num"><span dir="ltr">{_e(fmt(sec["totals"].get(c["key"]), c["type"]))}</span></td>'
                 if _numeric(c["type"]) and sec["totals"].get(c["key"]) is not None
                 else f'<td>{_e(sec["totals"].get(c["key"]) or "")}</td>') for c in cols)
            foot = f"<tfoot><tr>{tds}</tr></tfoot>"
        title = f'<h3>{_e(sec["title"])}</h3>' if sec.get("title") else ""
        sections.append(f'{title}<table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody>{foot}</table>')

    notes = "".join(f"<li>{_e(n)}</li>" for n in report.get("notes") or [])
    powered = "صادر من سهل نقطة البيع · " if b.get("powered_by") else ""
    return f"""<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><style>
@font-face {{ font-family: Cairo; src: url(file://{FONT_PATH}); font-weight: 200 1000; }}
@page {{ size: A4 {"landscape" if landscape else "portrait"}; margin: 30mm 11mm 15mm;
  @top-center {{ content: element(letterhead); width: 100%; }}
  @bottom-left {{ content: "صفحة " counter(page) " من " counter(pages); font: 8pt Cairo; color: #6b7280; }}
  @bottom-right {{ content: "{_e(powered)}{_e(report['code'])} {_e(report['title'])} · {_e(report['generated_at'])}";
                   font: 8pt Cairo; color: #6b7280; }} }}
html {{ font-family: Cairo, sans-serif; font-size: 9pt; color: #111827; }}
.lh {{ position: running(letterhead); display: flex; align-items: center; justify-content: space-between;
       border-bottom: 2.5px solid {p}; padding-bottom: 4px; }}
.lh .org {{ font-size: 14pt; font-weight: 700; color: {p}; line-height: 1.3; }}
.lh .sub {{ font-size: 8pt; color: #4b5563; }}
.lh .logo {{ max-height: 16mm; max-width: 45mm; }}
h1 {{ font-size: 15pt; margin: 0 0 2px; }}
h1 .code {{ color: {a}; margin-left: 6px; }}
h3 {{ font-size: 11pt; margin: 10px 0 4px; color: {p}; }}
.chip {{ display: inline-block; background: #f3f4f6; border-radius: 10px; padding: 0 8px; margin: 0 0 3px 4px;
         font-size: 8.5pt; color: #374151; }}
.meta {{ font-size: 8pt; color: #6b7280; margin-bottom: 8px; }}
.cards {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 10px; }}
.card {{ flex: 1 1 0; min-width: 28mm; border: 1px solid #e5e7eb; border-top: 3px solid {a}; border-radius: 6px;
         padding: 4px 8px; background: #fafafa; }}
.card .lbl {{ font-size: 8pt; color: #6b7280; }}
.card .val {{ font-size: 12pt; font-weight: 700; text-align: right; }}
table {{ width: 100%; border-collapse: collapse; margin-bottom: 8px; }}
thead {{ display: table-header-group; }}
tr {{ page-break-inside: avoid; }}
th {{ background: {p}; color: #fff; font-weight: 700; padding: 4px 5px; text-align: right; font-size: 8.5pt; }}
td {{ padding: 3px 5px; border-bottom: 1px solid #e5e7eb; }}
tbody tr:nth-child(even) td {{ background: #f9fafb; }}
tr.b td {{ font-weight: 700; }}
.num {{ text-align: left; white-space: nowrap; }}
tfoot td {{ font-weight: 700; background: #eef2ff; border-top: 1.5px solid {p}; }}
.empty {{ text-align: center; color: #6b7280; padding: 10px; }}
ul.notes {{ font-size: 8pt; color: #4b5563; padding-right: 14px; margin-top: 8px; }}
</style></head><body>
<div class="lh"><div><div class="org">{_e(b['name'])}</div><div class="sub">{_e(sub)}</div></div>{logo}</div>
<h1><span class="code">{_e(report['code'])}</span>{_e(report['title'])}</h1>
<div>{filters}</div>
<div class="meta">أُعدّ في {_e(report['generated_at'])}</div>
<div class="cards">{summary}</div>
{''.join(sections)}
{f'<ul class="notes">{notes}</ul>' if notes else ''}
</body></html>"""


def to_pdf(report: dict, b: dict) -> bytes:
    import logging
    import warnings
    from weasyprint import HTML
    logging.getLogger("weasyprint").setLevel(logging.ERROR)
    logging.getLogger("fontTools").setLevel(logging.ERROR)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return HTML(string=to_html(report, b), base_url=BASE_DIR).write_pdf()


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF_MIME = "application/pdf"


def render(report: dict, b: dict, fmt_: str) -> tuple[bytes, str, str]:
    """(bytes, mime, filename)"""
    if fmt_ == "xlsx":
        return to_xlsx(report, b), XLSX_MIME, filename(report, "xlsx")
    if fmt_ == "pdf":
        return to_pdf(report, b), PDF_MIME, filename(report, "pdf")
    raise ValueError(fmt_)
