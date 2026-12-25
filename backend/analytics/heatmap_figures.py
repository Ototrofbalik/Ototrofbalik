"""Isı haritası Plotly figürleri (imzalar sözleşmeyle dondurulmuştur).

Tüm hücre değerleri girdideki TimeGrid / FromToMatrix nesnelerinden gelir; hiçbir sayı üretilmez.
Görsel dil: beyaz zemin, sıralı tek tonlu renk skalaları (renk körü dostu), Türkçe etiketler.
"""
from __future__ import annotations

import textwrap

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from backend import theme
from backend.analytics.heatmaps import FromToMatrix, TimeGrid
from backend.spaghetti.chart import TITLE_SIZE, rgba, style_figure

_MIN_CONTRAST = 4.5     # WCAG AA, küçük yazı
_WARN = theme.ALERT
_METRIC_LABEL = {"utilization": "Kullanım oranı", "down": "Arızada geçen süre", "avg_queue": "Ortalama kuyruk",
                 "max_queue": "En büyük kuyruk"}
_FT_LABEL = {
    "moves": ("hareket/sa", "Hareket sıklığı (hareket/sa)"),
    "metres": ("m/sa", "Taşıma yükü (m/sa)"),
    "distance": ("m", "İstasyonlar arası mesafe (m)"),
}
_MAX_CELL_TEXT_CELLS = 400
_MAX_CELL_TEXT_BINS = 18
# Arayüz figürleri 600–1200 px genişlikte gösterir: dipnot en dar genişliğe göre sarılır.
_WRAP = 100
_LINE_PX = 15
_MARGIN_L = 135
_MARGIN_R = 40
_LABEL_MAX = 40
_ROW_PX = 32          # karşılaştırmada istasyon satırı yüksekliği
_PANEL_GAP_PX = 44
_COMPARE_TOP = 92
_MODE_LABEL = {"network": "koridor ağı", "euclidean": "kuş uçuşu", "manhattan": "Manhattan"}


# --------------------------------------------------------------------------- hücre yazısı kontrastı
def _rgb(color: str) -> tuple[float, float, float]:
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return float(r), float(g), float(b)


def _luminance(rgb: tuple[float, ...]) -> float:
    """WCAG 2.x göreli parlaklık."""
    lin = [c / 3294.6 if c <= 10.31 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a: float, b: float) -> float:
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _scale_color(scale: list, t: float) -> tuple[float, ...]:
    """Plotly gibi: duraklar arasında sRGB doğrusal ara değer."""
    t = max(0.0, min(1.0, t))
    for (p0, c0), (p1, c1) in zip(scale, scale[1:], strict=False):
        if t <= p1 and p1 > p0:
            u = (t - p0) / (p1 - p0)
            return tuple(a + (b - a) * u for a, b in zip(_rgb(c0), _rgb(c1), strict=True))
    return _rgb(scale[-1][1])


def _readable_scale(scale: list) -> list:
    """Ne beyaz ne CARBON yazının 4.5 kontrasta ulaştığı dar parlaklık bandını ölçekten sert geçişle atlar.

    Tema renkleri durak olarak aynen kalır; yalnız bandın iki sınır rengi aynı konuma eklenir."""
    light = _MIN_CONTRAST * (_luminance(_rgb(theme.CARBON)) + 0.05) - 0.05 + 0.003    # CARBON yazı için alt sınır
    dark = 1.05 / _MIN_CONTRAST - 0.05 - 0.003                                        # beyaz yazı için üst sınır

    def crossing(p0: float, p1: float, target: float) -> tuple[float, str]:
        lo, hi = p0, p1
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if _luminance(_scale_color(scale, mid)) > target else (lo, mid)
        return lo, "#" + "".join(f"{round(c):02X}" for c in _scale_color(scale, lo))

    out = [list(scale[0])]
    for (p0, c0), (p1, c1) in zip(scale, scale[1:], strict=False):
        if _luminance(_rgb(c0)) >= light and _luminance(_rgb(c1)) <= dark:
            a, ca = crossing(p0, p1, light)
            b, cb = crossing(p0, p1, dark)
            mid = (a + b) / 2
            out += [[mid, ca], [mid, cb]]
        out.append([p1, c1])
    return out


_UTIL_SCALE = _readable_scale(theme.SEQ_BLUE)
_QUEUE_SCALE = _readable_scale(theme.SEQ_GRAY)
_FT_SCALE = _UTIL_SCALE


def _text_color(scale: list, t: float) -> str:
    """Hücre zemininde kontrastı yüksek olan yazı rengi (beyaz veya CARBON)."""
    bg = _luminance(_scale_color(scale, t))
    white, carbon = _contrast(1.0, bg), _contrast(_luminance(_rgb(theme.CARBON)), bg)
    return theme.WHITE if white > carbon else theme.CARBON


def _cell_html(scale: list, v: float | None, zmin: float, zmax: float, text: str) -> str:
    """Hücre yazısı kendi renginde (Plotly izi başına tek textfont rengi verilebildiği için span ile)."""
    if v is None or not text:
        return ""
    t = (v - zmin) / (zmax - zmin) if zmax > zmin else 0.0
    return f"<span style='fill:{_text_color(scale, t)}'>{text}</span>"


# --------------------------------------------------------------------------- yardımcılar
def _clock(sec: float) -> str:
    s = int(round(sec))
    h, rem = divmod(s, 3600)
    m, ss = divmod(rem, 60)
    return f"{h:02d}:{m:02d}" + (f":{ss:02d}" if ss else "")


def _bin_labels(edges: list[float]) -> list[str]:
    return [f"{_clock(a)}–{_clock(b)}" for a, b in zip(edges[:-1], edges[1:], strict=False)]


def _short_label(label: str) -> str:
    """Uzun senaryo adını kısaltır: ' — ' sonrasındaki ayrıntı atılır, hâlâ uzunsa '…' ile kesilir."""
    head = label.split(" — ")[0].strip() or label
    return head if len(head) <= _LABEL_MAX else head[: _LABEL_MAX - 1].rstrip() + "…"


def _cell_font(n_bins: int) -> int:
    return 12 if n_bins <= 10 else (10 if n_bins <= 13 else 8)


def _title(text: str) -> dict:
    return {"text": text, "x": 0.01, "font": {"size": TITLE_SIZE}}


def _warning(*lines: str) -> str:
    return "".join(f"<br><span style='font-size:12px;color:{_WARN}'>{ln}</span>" for ln in lines)


def _is_share(grid: TimeGrid) -> bool:
    return grid.metric in ("utilization", "down")


def _fmt_cell(grid: TimeGrid, v: float | None) -> str:
    if v is None:
        return ""
    if _is_share(grid):
        return f"%{round(v * 100)}"
    if grid.metric == "max_queue":
        return f"{round(v)}"
    return f"{v:.1f}"


def _fmt_hover(grid: TimeGrid, v: float | None) -> str:
    if v is None:
        return "veri yok"
    if _is_share(grid):
        return f"%{v * 100:.1f}"            # yüzde yazılır; "oran (0–1)" birimi burada yanıltıcı olur
    if grid.metric == "max_queue":
        return f"{round(v)} {grid.unit}"
    return f"{v:.2f} {grid.unit}"


def _cbar(metric: str, grid: TimeGrid) -> str:
    return metric if _is_share(grid) else f"{metric} ({grid.unit})"


def _vmax(grids: list[TimeGrid]) -> float:
    vals = [v for g in grids for row in g.values for v in row if v is not None]
    m = max(vals) if vals else 0.0
    return m if m > 0 else 1.0


def _warm_bins(grid: TimeGrid) -> list[int]:
    if grid.warmup_s <= 0:
        return []
    return [j for j, e in enumerate(grid.bin_edges_s[1:]) if e <= grid.warmup_s + 1e-9]


def _grid_trace(grid: TimeGrid, rows: list[tuple[str, str]], zmin: float, zmax: float,
                showscale: bool, cbar_title: str) -> go.Heatmap:
    """rows = [(station_id, name)] gösterim sırası; gridde olmayan satırlar boş (None)."""
    labels = _bin_labels(grid.bin_edges_s)
    n_bins = len(labels)
    by_id = {sid: i for i, sid in enumerate(grid.station_ids)}
    scale = _UTIL_SCALE if grid.metric == "utilization" else _QUEUE_SCALE
    z, text, custom = [], [], []
    for sid, name in rows:
        i = by_id.get(sid)
        vals: list[float | None] = list(grid.values[i]) if i is not None else [None] * n_bins
        vals = (vals + [None] * n_bins)[:n_bins]
        z.append(vals)
        text.append([_fmt_cell(grid, v) for v in vals])
        custom.append([[name, labels[j], _fmt_hover(grid, vals[j])] for j in range(n_bins)])
        text[-1] = [_cell_html(scale, v, zmin, zmax, t) for v, t in zip(vals, text[-1], strict=True)]
    show_text = len(rows) * n_bins <= _MAX_CELL_TEXT_CELLS and n_bins <= _MAX_CELL_TEXT_BINS
    metric = _METRIC_LABEL.get(grid.metric, grid.metric)
    return go.Heatmap(
        z=z, x=list(range(n_bins)), y=list(range(len(rows))),
        zmin=zmin, zmax=zmax, colorscale=scale,
        xgap=2, ygap=2, hoverongaps=False,
        text=text if show_text else None, texttemplate="%{text}" if show_text else None,
        textfont={"size": _cell_font(n_bins)}, customdata=custom,
        hovertemplate="<b>%{customdata[0]}</b><br>Aralık: %{customdata[1]}<br>"
                      f"{metric}: %{{customdata[2]}}<extra></extra>",
        showscale=showscale,
        colorbar={"title": {"text": cbar_title, "side": "right"}, "thickness": 14, "len": 0.9, "outlinewidth": 0,
                  **({"tickformat": ".0%"} if _is_share(grid) else {})},
    )


def _wrap_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    for ln in lines:
        out.extend(textwrap.wrap(ln, _WRAP) or [""])
    return out


def _empty_figure(title: str, msg: str) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=msg, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False,
                       font={"size": 14, "color": theme.PEWTER})
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.update_layout(title=_title(title), margin={"l": 40, "r": 40, "t": 70, "b": 40})
    return style_figure(fig)


def _style_axes(fig: go.Figure, rows: list[tuple[str, str]], grid: TimeGrid, row: int | None) -> None:
    kw = {"row": row, "col": 1} if row else {}
    labels = _bin_labels(grid.bin_edges_s)
    n = len(labels)
    step = max(1, -(-n // 12))  # çok dilimde etiketleri seyrelt
    fig.update_xaxes(tickmode="array", tickvals=list(range(0, n, step)),
                     ticktext=[labels[j] for j in range(0, n, step)], range=[-0.5, n - 0.5],
                     title_text="Zaman aralığı (saat:dakika)", title_standoff=14, tickangle=-35 if n > 6 else 0,
                     automargin=True, showgrid=False, zeroline=False, **kw)
    fig.update_yaxes(tickmode="array", tickvals=list(range(len(rows))), ticktext=[r[1] for r in rows],
                     range=[len(rows) - 0.5, -0.5], title_text="İstasyon", title_standoff=14,
                     automargin=True, showgrid=False, zeroline=False, **kw)


def _shade_warmup(fig: go.Figure, grid: TimeGrid, n_rows: int, axis: int = 1) -> bool:
    warm = _warm_bins(grid)
    if not warm:
        return False
    suffix = "" if axis == 1 else str(axis)
    for j in warm:
        fig.add_shape(type="rect", xref=f"x{suffix}", yref=f"y{suffix}", x0=j - 0.5, x1=j + 0.5, y0=-0.5,
                      y1=n_rows - 0.5, fillcolor=rgba(theme.WHITE, 0),   # dolgu yok: hücre yazısı kontrastı korunur
                      line={"color": theme.PEWTER, "width": 2, "dash": "dot"}, layer="above")
    fig.add_annotation(xref=f"x{suffix}", yref=f"y{suffix} domain", x=(warm[0] + warm[-1]) / 2, y=1.0,
                       yanchor="bottom", text="ısınma", showarrow=False, font={"size": 10, "color": theme.PEWTER})
    return True


def _axis_px(labels: list[str], angled: bool) -> int:
    """Plot alanının altında eksen etiketleri + eksen başlığı için gereken yükseklik (px)."""
    longest = max((len(x) for x in labels), default=0)
    ticks = int(longest * 6.5 * 0.58) + 14 if angled else 20
    return ticks + 48


def _footer(fig: go.Figure, lines: list[str], axis_px: int, top: int = 90) -> int:
    """Kenar boşluklarını kurar, dipnotu eksenin altına yerleştirir; alt boşluğu (px) döndürür."""
    wrapped = _wrap_lines(lines)
    bottom = axis_px + _LINE_PX * len(wrapped) + 16
    fig.update_layout(margin={"l": _MARGIN_L, "r": _MARGIN_R, "t": top, "b": bottom})
    if wrapped:
        # xshift: dipnot figürün sol kenarına yakın başlar; dar (600 px) genişlikte de sağdan kesilmez.
        fig.add_annotation(text="<br>".join(wrapped), xref="paper", yref="paper", x=0, y=0,
                           xshift=-(_MARGIN_L - 12), yshift=-(axis_px + 8), xanchor="left", yanchor="top",
                           showarrow=False, align="left", font={"size": 10, "color": theme.PEWTER})
    return bottom


def _footer_lines(grids: list[TimeGrid], warm: bool) -> list[str]:
    lines: list[str] = []
    if warm:
        lines.append("Noktalı çerçeveli sütunlar ısınma dilimidir (istatistiklere dahil edilmeyen dönem).")
    seen: set[str] = set()
    for g in grids:
        for n in g.notes:
            if n not in seen:
                seen.add(n)
                lines.append(n)
    return lines


# --------------------------------------------------------------------------- tek grid
def time_grid_figure(grid: TimeGrid, title: str = "", zmax: float | None = None) -> go.Figure:
    """İstasyon × zaman ısı haritası. zmax verilirse renk ölçeği sabitlenir (önce/sonra karşılaştırma)."""
    metric = _METRIC_LABEL.get(grid.metric, grid.metric)
    base_title = title or f"{metric} — istasyon × zaman"
    n_bins = len(grid.bin_edges_s) - 1
    if not grid.station_ids or n_bins < 1:
        return _empty_figure(base_title, "Gösterilecek veri yok (istasyon veya zaman dilimi bulunamadı).")
    rows = list(zip(grid.station_ids, grid.station_names, strict=True))
    if _is_share(grid):
        zmin, zhi = 0.0, 1.0 if zmax is None else zmax
    else:
        zmin, zhi = 0.0, zmax if zmax is not None else _vmax([grid])
    fig = go.Figure(_grid_trace(grid, rows, zmin, zhi, True, _cbar(metric, grid)))
    _style_axes(fig, rows, grid, None)
    warm = _shade_warmup(fig, grid, len(rows))
    t = base_title
    if grid.truncated:
        t += _warning("UYARI: olay logu kesildi; son dilimler eksik olabilir.")
    fig.update_layout(title=_title(t))
    style_figure(fig)
    lines = _footer_lines([grid], warm)
    if grid.truncated:
        lines.append("Olay logu kesildiği için son dilimler eksik olabilir.")
    lines.append(f"Gösterilen replikasyon: {grid.replication_shown}.")
    bottom = _footer(fig, lines, _axis_px(_bin_labels(grid.bin_edges_s), n_bins > 6))
    fig.update_layout(height=max(380, 44 * len(rows) + bottom + 90))
    return fig


# --------------------------------------------------------------------------- karşılaştırma
def time_grid_compare_figure(before: TimeGrid, after: TimeGrid, labels: tuple[str, str] = ("Önce", "Sonra")) -> go.Figure:
    """İki TimeGrid alt alta (2 satır), ORTAK renk ölçeği ve tek renk çubuğu."""
    metric = _METRIC_LABEL.get(before.metric, before.metric)
    title = f"{metric} karşılaştırması"
    short = (_short_label(labels[0]), _short_label(labels[1]))
    rows: list[tuple[str, str]] = []
    seen: set[str] = set()
    for g in (before, after):
        for sid, name in zip(g.station_ids, g.station_names, strict=True):
            if sid not in seen:
                seen.add(sid)
                rows.append((sid, name))
    if not rows or min(len(before.bin_edges_s), len(after.bin_edges_s)) < 2:
        return _empty_figure(title, "Karşılaştırılacak veri yok.")
    if _is_share(before) and _is_share(after):
        zmin, zmax = 0.0, 1.0
    else:
        zmin, zmax = 0.0, _vmax([before, after])
    panel = max(110, _ROW_PX * len(rows))
    plot_h = 2 * panel + _PANEL_GAP_PX
    fig = make_subplots(rows=2, cols=1, subplot_titles=short, vertical_spacing=_PANEL_GAP_PX / plot_h)
    fig.add_trace(_grid_trace(before, rows, zmin, zmax, False, ""), row=1, col=1)
    fig.add_trace(_grid_trace(after, rows, zmin, zmax, True, _cbar(metric, after)), row=2, col=1)
    _style_axes(fig, rows, before, 1)
    _style_axes(fig, rows, after, 2)
    if before.bin_edges_s == after.bin_edges_s:   # aynı zaman ekseni: etiketler yalnız altta
        fig.update_xaxes(showticklabels=False, title_text=None, row=1, col=1)
    else:
        plot_h += _axis_px(_bin_labels(before.bin_edges_s), True)
        fig = _respace(fig, panel, plot_h)
    warm = _shade_warmup(fig, before, len(rows), 1)
    warm = _shade_warmup(fig, after, len(rows), 2) or warm
    if before.truncated or after.truncated:
        who = [lb for lb, g in zip(short, (before, after), strict=True) if g.truncated]
        title += _warning("UYARI: olay logu kesildi; son dilimler eksik olabilir.", f"({', '.join(who)})")
    fig.update_layout(title=_title(title))
    style_figure(fig)
    fig.update_annotations(font={"size": 13, "color": theme.CARBON}, selector=lambda a: a.text in short)
    lines = [f"Her iki panel ortak renk ölçeğini kullanır ({zmin:g}–{zmax:g})."]
    lines += _footer_lines([before, after], warm)
    n_bins = len(after.bin_edges_s) - 1
    top = _COMPARE_TOP + (30 if before.truncated or after.truncated else 0)
    bottom = _footer(fig, lines, _axis_px(_bin_labels(after.bin_edges_s), n_bins > 6), top)
    fig.update_layout(height=top + plot_h + bottom)
    return fig


def _respace(fig: go.Figure, panel: int, plot_h: int) -> go.Figure:
    """Üst panelin de zaman etiketleri varsa paneller arasına yer açar."""
    frac = panel / plot_h
    fig.update_yaxes(domain=[1 - frac, 1.0], row=1, col=1)
    fig.update_yaxes(domain=[0.0, frac], row=2, col=1)
    fig.layout.annotations[1].y = frac
    return fig


# --------------------------------------------------------------------------- from-to
def _ft_fmt(v: float) -> str:
    return f"{v:.0f}" if abs(v) >= 100 else f"{v:.1f}".rstrip("0").rstrip(".")


def from_to_figure(m: FromToMatrix, value: str = "moves", title: str = "") -> go.Figure:
    """value: 'moves' (hareket/sa) | 'metres' (m/sa) | 'distance' (m). Boş hücreler boş kalır."""
    if value not in _FT_LABEL:
        raise ValueError(f"Geçersiz value={value!r}; 'moves', 'metres' veya 'distance' olmalı.")
    unit, label = _FT_LABEL[value]
    base = title or f"From-To matrisi — {label}"
    names = list(m.station_names)
    n = len(names)
    if n == 0:
        return _empty_figure(base, "Gösterilecek veri yok (istasyon bulunamadı).")
    src = {"moves": m.moves_per_hour, "metres": m.metres_per_hour, "distance": m.distance_m}[value]
    z: list[list[float | None]] = []
    text: list[list[str]] = []
    for i in range(n):
        row: list[float | None] = []
        trow: list[str] = []
        for j in range(n):
            v = src[i][j] if i < len(src) and j < len(src[i]) else None
            if v is None or v == 0:
                row.append(None)
                trow.append("")
            else:
                row.append(v)
                trow.append(_ft_fmt(v))
        z.append(row)
        text.append(trow)
    zmax = max([v for r in z for v in r if v is not None] or [1.0])
    custom = [[[names[i], names[j]] for j in range(n)] for i in range(n)]
    text = [[_cell_html(_FT_SCALE, v, 0, zmax, t) for v, t in zip(zr, tr, strict=True)]
            for zr, tr in zip(z, text, strict=True)]
    fig = go.Figure(go.Heatmap(
        z=z, x=list(range(n)), y=list(range(n)), colorscale=_FT_SCALE, xgap=2, ygap=2, hoverongaps=False,
        zmin=0, zmax=zmax, text=text, texttemplate="%{text}", textfont={"size": 12 if n <= 10 else 9},
        customdata=custom,
        hovertemplate="Kaynak: <b>%{customdata[0]}</b><br>Hedef: <b>%{customdata[1]}</b><br>"
                      f"{label.split(' (')[0]}: %{{z:.2f}} {unit}<extra></extra>",
        colorbar={"title": {"text": unit, "side": "right"}, "thickness": 14, "len": 0.9, "outlinewidth": 0}))
    for i in range(n):  # köşegen soluk
        fig.add_shape(type="rect", x0=i - 0.5, x1=i + 0.5, y0=i - 0.5, y1=i + 0.5,
                      fillcolor=theme.ASH, line={"color": theme.SILVER, "width": 1}, layer="above")
    fig.update_xaxes(title_text="Hedef", tickmode="array", tickvals=list(range(n)), ticktext=names,
                     range=[-0.5, n - 0.5], tickangle=-35 if n > 6 else 0, title_standoff=18, automargin=True,
                     showgrid=False, zeroline=False)
    fig.update_yaxes(title_text="Kaynak", tickmode="array", tickvals=list(range(n)), ticktext=names,
                     range=[n - 0.5, -0.5], title_standoff=14, automargin=True, showgrid=False, zeroline=False)
    t = base
    if m.mode != "network":
        t += _warning(f"UYARI: mesafe modu '{_MODE_LABEL.get(m.mode, m.mode)}';",
                      "değerler yaklaşık mesafedir (koridor ağı yolu değil).")
    fig.update_layout(title=_title(t))
    style_figure(fig)
    lines = [f"Toplam taşıma yükü: {m.total_metres_per_hour:.1f} m/sa (mod: {_MODE_LABEL.get(m.mode, m.mode)}). "
             "Boş hücre = o yönde hareket yok; soluk köşegen = aynı istasyon."]
    lines += list(m.notes)
    bottom = _footer(fig, lines, _axis_px(names, n > 6))
    fig.update_layout(height=max(420, 44 * n + bottom + 90))
    return fig
