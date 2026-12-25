"""[Frontend&Reporting Engineer] Rapor çıktı biçimleri: HTML (Jinja2), PDF (reportlab), Excel (openpyxl), PNG."""
from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from backend import theme

TEMPLATE_DIR = Path(__file__).parent / "templates"
# Genişlik küçük tutulur: A4/HTML'e ölçeklenince figür yazıları okunur kalır (yükseklik None: figür belirler).
FIG_SIZES = {"before_after": (700, None), "layout_current": (800, None), "layout_proposed": (800, None),
             "spaghetti_current": (800, None), "heatmap_current": (800, None), "kpi_deltas": (900, None), "heatmap_util": (900, None),
             "heatmap_queue": (900, None), "heatmap_from_to": (900, None), "heatmap_compare": (900, None),
             "scenarios": (800, None)}
DEFAULT_FIG_SIZE = (1000, 650)


def fmt(v: Any) -> str:
    """Tablo hücresi biçimleyici (görüntü için; ham değerler ctx'te kalır)."""
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "Evet" if v else "Hayır"
    if isinstance(v, float):
        return f"{v:,.2f}"
    return str(v)


def is_warning(text: str) -> bool:
    """Uyarı/geçersizlik satırları ALERT rengiyle yazılır (metin değişmez)."""
    return "UYARI" in text or "GEÇERSİZ" in text


def figure_png(ctx: dict, key: str) -> bytes:
    """Plotly figürünü PNG'ye çevirir (kaleido); sonuç ctx içinde önbelleğe alınır."""
    cache: dict[str, bytes] = ctx["_png"]
    if key not in cache:
        fig = ctx["_figures"][key]["fig"]
        w, h = FIG_SIZES.get(key, DEFAULT_FIG_SIZE)
        kw: dict[str, Any] = {"format": "png", "width": w, "scale": 1.5}
        if h is not None:
            kw["height"] = h
        elif fig.layout.height is None:
            kw["height"] = DEFAULT_FIG_SIZE[1]
        cache[key] = fig.to_image(**kw)
    return cache[key]


def _out_name(ctx: dict, ext: str) -> str:
    return f"report_{ctx['project_id']}.{ext}"


def _subs(section: dict) -> list[dict]:
    """Bölümün alt başlıkları sırasıyla (10. bölüm: senaryolar, ardından maliyet)."""
    sub = section.get("sub")
    return [sub, *_subs(sub)] if sub else []


def _units(ctx: dict) -> list[dict]:
    """Bölümler ve alt başlıkları çıktı sırasıyla."""
    return [u for s in ctx["sections"] for u in (s, *_subs(s))]


# --------------------------------------------------------------------------- HTML
def export_html(ctx: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=select_autoescape(["html", "j2"]))
    env.filters["fmt"] = fmt
    env.filters["subs"] = _subs
    env.tests["warning"] = is_warning
    used = {k for s in _units(ctx) for k in s["figures"]}
    figs = {k: {"caption": ctx["_figures"][k]["caption"],
                "b64": base64.b64encode(figure_png(ctx, k)).decode("ascii")} for k in used}
    html = env.get_template("report.html.j2").render(ctx=ctx, figs=figs, theme=theme)
    path = out_dir / _out_name(ctx, "html")
    path.write_text(html, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- PDF
_KEEP_ROWS = 20


def _col_widths(t: dict, avail: float) -> list[float]:
    """Sütun genişlikleri içeriğin uzunluğuyla orantılı (kısa/uzun uçları sınırlanmış)."""
    weights = []
    for j, head in enumerate(t["columns"]):
        longest = max([len(str(head))] + [len(fmt(row[j])) for row in t["rows"]])
        weights.append(min(max(longest, 9), 34))
    total = sum(weights)
    return [avail * w / total for w in weights]


def _register_font() -> str:
    """Türkçe karakterler için DejaVu Sans (matplotlib ile birlikte gelir); yalnız normal ağırlık kullanılır."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "DejaVuSans" not in pdfmetrics.getRegisteredFontNames():
        import matplotlib

        base = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        pdfmetrics.registerFont(TTFont("DejaVuSans", str(base / "DejaVuSans.ttf")))
    return "DejaVuSans"


def export_pdf(ctx: dict, out_dir: Path) -> Path:
    from xml.sax.saxutils import escape

    from PIL import Image as PILImage
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        BaseDocTemplate,
        CondPageBreak,
        Frame,
        Image,
        KeepTogether,
        NextPageTemplate,
        PageBreak,
        PageTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    reg = _register_font()
    carbon, graphite, pewter, cloud = (colors.HexColor(c) for c in
                                       (theme.CARBON, theme.GRAPHITE, theme.PEWTER, theme.CLOUD))
    body = ParagraphStyle("body", fontName=reg, fontSize=9, leading=13, textColor=graphite, spaceAfter=2)
    cell = ParagraphStyle("cell", fontName=reg, fontSize=7, leading=9, textColor=graphite)
    cellh = ParagraphStyle("cellh", parent=cell, textColor=pewter)
    h1 = ParagraphStyle("h1", fontName=reg, fontSize=20, leading=25, spaceAfter=10, textColor=carbon)
    h2 = ParagraphStyle("h2", fontName=reg, fontSize=14, leading=18, spaceBefore=18, spaceAfter=8, textColor=carbon)
    h3 = ParagraphStyle("h3", parent=h2, fontSize=12, leading=16, spaceBefore=14, spaceAfter=6)
    cap = ParagraphStyle("cap", fontName=reg, fontSize=9, leading=12, spaceBefore=10, spaceAfter=3, textColor=carbon)
    label = ParagraphStyle("label", parent=body, textColor=carbon, fontSize=10, leading=14)
    warn = ParagraphStyle("warn", parent=body, textColor=colors.HexColor(theme.ALERT))

    def para(text: str, prefix: str = "") -> Paragraph:
        return Paragraph(prefix + escape(text), warn if is_warning(text) else body)

    page = landscape(A4)
    avail_w = page[0] - 30 * mm
    path = out_dir / _out_name(ctx, "pdf")
    m = 15 * mm
    doc = BaseDocTemplate(str(path), pagesize=page, title=ctx["title"], author="FactoryFlow AI")
    # Uzun (dikey) figürler yatay sayfada okunamayacak kadar küçülür; onlar için dikey sayfa şablonu var.
    doc.addPageTemplates([PageTemplate(id=name, pagesize=size, frames=[
        Frame(m, m, size[0] - 2 * m, size[1] - 2 * m, id=name)]) for name, size in (("yatay", page), ("dikey", A4))])
    orientation = "yatay"
    tall_blocks: set[int] = set()
    story: list[Any] = [Paragraph(escape(ctx["title"]), h1),
                        Paragraph(escape(f"Oluşturulma (UTC): {ctx['generated_at']} · Proje: {ctx['project_id']}"), body)]
    if ctx["data_label"]:
        story += [Spacer(1, 4), Paragraph(escape(ctx["data_label"]), label)]
    frame_h = page[1] - 30 * mm - 12

    def height(flowables: list[Any]) -> float:
        return sum(f.wrap(avail_w, frame_h)[1] + f.getSpaceBefore() + f.getSpaceAfter() for f in flowables)

    for s in _units(ctx):
        # blocks[0] bölüm başlığı + metin; sonrakiler tablo/figür grupları
        head: list[Any] = [Paragraph(escape(f"{s['no']}. {s['title']}"), h2) if "no" in s
                           else Paragraph(escape(s["title"]), h3)]
        head += [para(p) for p in s["paragraphs"]]
        head += [para(b, "• ") for b in s["bullets"]]
        blocks: list[list[Any]] = []
        for t in s["tables"]:
            data = [[Paragraph(escape(str(c)), cellh) for c in t["columns"]]]
            data += [[Paragraph(escape(fmt(v)), cell) for v in row] for row in t["rows"]]
            tbl = Table(data, repeatRows=1, colWidths=_col_widths(t, avail_w))
            tbl.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.7, cloud),
                                     ("LEFTPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 3),
                                     ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                                     ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            blocks.append([Paragraph(escape(t["caption"]), cap), tbl])
        table_blocks = len(blocks)
        for key in s["figures"]:
            png = figure_png(ctx, key)
            w, h = PILImage.open(io.BytesIO(png)).size
            tall = h > w
            width = (A4[0] - 31 * mm - 12) if tall else min(avail_w, 230 * mm)
            img_h = width * h / w
            # yatay sayfada bölüm başlığı + açıklama figürle aynı sayfaya sığsın
            max_h = A4[1] - 45 * mm if tall else frame_h - 32 * mm
            if img_h > max_h:
                width, img_h = width * max_h / img_h, max_h
            blocks.append([KeepTogether([Image(io.BytesIO(png), width=width, height=img_h),
                                         Paragraph(escape(ctx["_figures"][key]["caption"]), cap)])])
            if tall:
                tall_blocks.add(id(blocks[-1]))
        if s.get("figures_first"):
            blocks = blocks[table_blocks:] + blocks[:table_blocks]
        if s.get("notes"):
            blocks.append([Spacer(1, 8), *[para(n) for n in s["notes"]]])
        # Başlık sayfa sonunda, kısa tablo da iki sayfaya bölünmüş kalmasın: sığmıyorsa yeni sayfaya geçilir.
        for i, block in enumerate(blocks or [[]]):
            group = head + block if i == 0 else block
            wanted = "dikey" if id(block) in tall_blocks else "yatay"
            if wanted != orientation:
                story += [NextPageTemplate(wanted), PageBreak()]
                orientation = wanted
            if wanted == "dikey":
                story += group
                continue
            if not block or isinstance(block[-1], Paragraph):
                need = height(group)
            elif isinstance(block[-1], KeepTogether):
                img, caption = block[-1]._content
                need = height(group[:-1]) + height([img, caption])
            elif len(block[-1]._cellvalues) - 1 <= _KEEP_ROWS:
                need = height(group)
            else:   # uzun tablo bölünebilir; en az birkaç satırı başlıkla birlikte başlasın
                need = height(group[:-1]) + 80
            story.append(CondPageBreak(min(need, frame_h)))
            story += group
    doc.build(story)
    return path


# --------------------------------------------------------------------------- Excel
def _with_internal(t: dict) -> tuple[list[str], list[list[Any]]]:
    """KPI tablolarında makine-okur iç ad kaybolmaz: Türkçe adın yanına "iç ad" sütunu (yalnız Excel)."""
    names = t.get("internal")
    if names is None:
        return t["columns"], t["rows"]
    cols = [t["columns"][0], "iç ad", *t["columns"][1:]]
    return cols, [[r[0], n, *r[1:]] for n, r in zip(names, t["rows"], strict=True)]


def _xl(color: str) -> str:
    return color.lstrip("#")


def _caption(cell: Any) -> None:
    from openpyxl.styles import Font

    cell.font = Font(color=_xl(theme.CARBON), size=13)


def _header(cell: Any) -> None:
    from openpyxl.styles import Font

    cell.font = Font(color=_xl(theme.CARBON))
    _rule(cell)


def _rule(cell: Any) -> None:
    """Yalnız yatay ince alt çizgi."""
    from openpyxl.styles import Border, Side

    cell.border = Border(bottom=Side(style="thin", color=_xl(theme.CLOUD)))


def _write_table(ws: Any, t: dict, row0: int) -> int:
    _caption(ws.cell(row=row0, column=1, value=t["caption"]))
    columns, rows = _with_internal(t)
    for j, c in enumerate(columns, start=1):
        _header(ws.cell(row=row0 + 1, column=j, value=c))
    for i, row in enumerate(rows, start=row0 + 2):
        for j, v in enumerate(row, start=1):
            _rule(ws.cell(row=i, column=j,
                          value=v if isinstance(v, (int, float, str, bool)) or v is None else str(v)))
    return row0 + 2 + len(rows) + 1


def _autowidth(ws: Any) -> None:
    from openpyxl.utils import get_column_letter

    for col in ws.columns:
        width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(10, width + 2), 60)


def export_excel(ctx: dict, out_dir: Path) -> Path:
    from openpyxl import Workbook

    out_dir.mkdir(parents=True, exist_ok=True)
    tables = {t["key"]: t for s in ctx["sections"] for t in s["tables"]}
    notes = {s["id"]: s for s in ctx["sections"]}
    wb = Workbook()
    wb.remove(wb.active)

    def sheet(name: str, keys: list[str], note_from: str | None = None) -> None:
        ws = wb.create_sheet(name)
        r = 1
        if ctx["data_label"]:
            ws.cell(row=r, column=1, value=ctx["data_label"])
            r += 2
        present = [tables[k] for k in keys if k in tables]
        for t in present:
            r = _write_table(ws, t, r)
        if not present and note_from:
            for p in notes[note_from]["paragraphs"] or ["(veri yok)"]:
                ws.cell(row=r, column=1, value=p)
                r += 1
        _autowidth(ws)

    sheet("Proje", ["project_info", "sim_config", "resources", "failures", "products"])
    sheet("KPI", ["kpis", "improvement", "savings", "ci95"], note_from="improvement_kpis")
    sheet("İstasyonlar", ["stations", "station_stats", "resource_stats", "validation"])
    sheet("From-To", ["from_to", "vehicle_distance"])
    sheet("Darboğaz", ["bottleneck_ranking", "resource_constraints"])
    sheet("Olay Özeti", ["event_summary"])
    sheet("Alternatifler", ["alternatives", "moved"], note_from="proposed_layout")
    sheet("Karşılaştırma", ["comparison"], note_from="scenario_comparison")
    for block in (u for u in _units(ctx) if "sheet" in u):
        _block_sheet(wb, ctx, block)
    sheet("Metodoloji", ["methodology"])
    _heatmap_sheets(wb, ctx)
    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
    path = out_dir / _out_name(ctx, "xlsx")
    wb.save(path)
    return path


def _block_sheet(wb: Any, ctx: dict, block: dict) -> None:
    """Alt başlığın sayfası: bulgular, sayısal tablolar, notlar ve grafik; sonuç yoksa yalnız nedeni."""
    from openpyxl.drawing.image import Image as XLImage

    ws = wb.create_sheet(block["sheet"])
    r = 1
    if ctx["data_label"]:
        ws.cell(row=r, column=1, value=ctx["data_label"])
        r += 2
    _caption(ws.cell(row=r, column=1, value=block["title"]))
    r += 1
    for text in block["paragraphs"] + block["bullets"]:
        ws.cell(row=r, column=1, value=text)
        r += 1
    if not block["tables"]:
        ws.column_dimensions["A"].width = 100
        return
    r += 1
    for t in block["tables"]:
        columns, rows = t["xl"]
        r = _write_table(ws, {"caption": t["caption"], "columns": columns, "rows": rows}, r)
        for row in ws.iter_rows(min_row=r - len(rows) - 1, max_row=r - 2, min_col=2, max_col=len(columns)):
            for c in row:
                if isinstance(c.value, float) and "number_format" in t:
                    c.number_format = t["number_format"]
    for text in block["notes"]:
        ws.cell(row=r, column=1, value=text)
        r += 1
    for key in block["figures"]:
        ws.add_image(XLImage(io.BytesIO(figure_png(ctx, key))), f"A{r + 1}")
    # Uzun bulgu/not cümleleri ilk sütunu şişirmesin: genişlik yalnız tablolardan.
    from openpyxl.utils import get_column_letter

    grid = [row for t in block["tables"] for row in (t["xl"][0], *t["xl"][1])]
    for j in range(max(map(len, grid))):
        longest = max(len(row[j]) for row in grid if j < len(row) and isinstance(row[j], str))
        ws.column_dimensions[get_column_letter(j + 1)].width = min(max(10, longest + 2), 60)


def _grid_block(ws: Any, grid: Any, caption: str, row0: int, unit_hdr: str) -> int:
    """TimeGrid -> sayfa: başlıkta birim; hücreler grid.values ile birebir."""
    from backend.analytics.heatmap_figures import _bin_labels

    _caption(ws.cell(row=row0, column=1, value=caption))
    hdr = ["İstasyon kimliği", "İstasyon"] + [f"{lb} ({unit_hdr})" for lb in _bin_labels(grid.bin_edges_s)]
    for j, h in enumerate(hdr, start=1):
        _header(ws.cell(row=row0 + 1, column=j, value=h))
    for i, (sid, name, vals) in enumerate(zip(grid.station_ids, grid.station_names, grid.values, strict=True),
                                          start=row0 + 2):
        _rule(ws.cell(row=i, column=1, value=sid))
        _rule(ws.cell(row=i, column=2, value=name))
        for j, v in enumerate(vals, start=3):
            _rule(ws.cell(row=i, column=j, value=v))
    r = row0 + 2 + len(grid.station_ids)
    for n in grid.notes:
        ws.cell(row=r, column=1, value=n)
        r += 1
    return r + 1


def _heatmap_sheets(wb: Any, ctx: dict) -> None:
    o = ctx["_objects"]
    label = ctx.get("data_label")
    start = 3 if label else 1

    ws = wb.create_sheet("Saatlik Doluluk")
    if label:
        ws.cell(row=1, column=1, value=label)
    g = o["util_grid"]
    _grid_block(ws, g, f"Saatlik doluluk ({g.unit}); replikasyon {g.replication_shown}", start, "oran 0–1")
    _autowidth(ws)

    ws = wb.create_sheet("Saatlik Kuyruk")
    if label:
        ws.cell(row=1, column=1, value=label)
    r = _grid_block(ws, o["queue_avg_grid"], "Saatlik ortalama kuyruk (adet)", start, "adet, ortalama")
    _grid_block(ws, o["queue_max_grid"], "Saatlik en büyük kuyruk (adet)", r, "adet, en büyük")
    _autowidth(ws)

    if o["down_grid"]:
        ws = wb.create_sheet("Saatlik Arıza")
        if label:
            ws.cell(row=1, column=1, value=label)
        _grid_block(ws, o["down_grid"], "Saatlik arızada geçen süre (oran 0–1)", start, "oran 0–1")
        _autowidth(ws)

    ws = wb.create_sheet("From-To Matrisi")
    if label:
        ws.cell(row=1, column=1, value=label)
    ft = o["from_to"]
    r = start
    for caption, mat, unit in (("Hareket sıklığı", ft.moves_per_hour, "hareket/sa"),
                               ("Taşıma yükü", ft.metres_per_hour, "m/sa"),
                               ("İstasyonlar arası mesafe", ft.distance_m, "m")):
        _caption(ws.cell(row=r, column=1, value=f"{caption} ({unit}); satır = nereden, sütun = nereye"))
        _header(ws.cell(row=r + 1, column=1, value="Nereden / Nereye"))
        for j, nm in enumerate(ft.station_names, start=2):
            _header(ws.cell(row=r + 1, column=j, value=f"{nm} ({unit})"))
        for i, (nm, row) in enumerate(zip(ft.station_names, mat, strict=True), start=r + 2):
            _rule(ws.cell(row=i, column=1, value=nm))
            for j, v in enumerate(row, start=2):
                _rule(ws.cell(row=i, column=j, value=v))
        r += len(ft.station_names) + 3
    ws.cell(row=r, column=1, value=f"Toplam taşıma yükü (m/sa): {ft.total_metres_per_hour}")
    for n in ft.notes:
        r += 1
        ws.cell(row=r, column=1, value=n)
    _autowidth(ws)


# --------------------------------------------------------------------------- PNG
def export_png(ctx: dict, out_dir: Path) -> list[Path]:
    """Layout, spaghetti (+ varsa önerilen layout ve önce/sonra) PNG dosyaları."""
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = {"layout_current": "layout_current", "spaghetti_current": "spaghetti_current",
              "layout_proposed": "layout_proposed", "before_after": "before_after",
              "heatmap_util": "heatmap_util", "heatmap_down": "heatmap_down", "scenarios": "senaryolar", "heatmap_queue": "heatmap_queue",
              "heatmap_from_to": "heatmap_from_to", "heatmap_compare": "heatmap_compare"}
    paths: list[Path] = []
    for key, stem in wanted.items():
        if key in ctx["_figures"]:
            p = out_dir / f"{stem}_{ctx['project_id']}.png"
            p.write_bytes(figure_png(ctx, key))
            paths.append(p)
    return paths
