"""Senaryo figürü: verim farkı (adet/saat) nokta + %95 güven aralığı.

Tüm sayılar ScenarioExperiment'ten okunur; hesap yapılmaz. Senaryo adları y ekseninde değil, her satırın üstünde
yazılır: dar ekranda da kesilmez ve çizim alanı tam genişlikte kalır. Renk tek başına bilgi taşımaz, sonuç
ayrıca yazıyla belirtilir.
"""
from __future__ import annotations

import html
import re
import textwrap

import plotly.graph_objects as go

from backend import theme
from backend.analytics.number_format import signed
from backend.schemas import Layout, PairedDelta, ScenarioExperiment
from backend.spaghetti.chart import style_figure

_WRAP = 40            # 390 px genişlikte 12 px yazı sığar
_LINE_PX = 16
_DOT_PX = 34          # nokta ve aralık çizgisinin satırdaki payı
_TOP = 64
_BOTTOM = 80

BETTER, WORSE, UNCLEAR = "iyileşme", "kötüleşme", "belirsiz"


def verdict(delta: PairedDelta) -> str:
    """Anlamlı artış / anlamlı düşüş / belirsiz (verim için yön: artış iyidir)."""
    if not delta.significant:
        return UNCLEAR
    return BETTER if delta.mean > 0 else WORSE


_COLOR = {BETTER: theme.BLUE, WORSE: theme.ALERT, UNCLEAR: theme.FOG}


def _name_lines(name: str) -> list[str]:
    """Senaryo adının satırları; bir satıra sığan parantez içi ("(Alternatif 2)") bölünmez."""
    glued = re.sub(r"\([^()]*\)", lambda m: m[0].replace(" ", "\u00a0") if len(m[0]) <= _WRAP else m[0], name)
    return [line.replace("\u00a0", " ") for line in textwrap.wrap(glued, _WRAP)]


def throughput_figure(exp: ScenarioExperiment, layout: Layout) -> go.Figure:
    """Ranking sırasıyla (en iyi üstte) senaryo başına verim farkı ve %95 aralığı."""
    by_id = {o.scenario.id: o for o in exp.outcomes}
    rows = [(by_id[i], by_id[i].delta("throughput_per_hour")) for i in exp.ranking]
    labels = [_name_lines(o.scenario.name) or [o.scenario.id] for o, _ in rows]
    heights = [(len(lines) + 1) * _LINE_PX + _DOT_PX for lines in labels]      # ad satırları + sonuç satırı + nokta
    total = sum(heights)

    fig = go.Figure()
    top = 0
    for (o, d), lines, h in zip(rows, labels, heights, strict=True):
        v = verdict(d)
        y = total - (top + h - _DOT_PX / 2)      # piksel birimli eksen, yukarıdan aşağı
        text = "<br>".join(html.escape(s, quote=False) for s in lines)
        text += (f"<br><span style='color:{theme.PEWTER}'>{signed(d.mean)} "
                 f"[{signed(d.lo)}; {signed(d.hi)}] · {v}</span>")
        fig.add_annotation(x=0, xref="paper", y=total - top, yref="y", text=text, showarrow=False,
                           xanchor="left", yanchor="top", align="left", bgcolor=theme.WHITE,
                           font={"size": 12, "color": theme.CARBON})
        fig.add_trace(go.Scatter(
            x=[d.mean], y=[y], mode="markers", name=o.scenario.name, meta=o.scenario.id,
            marker={"size": 10, "color": _COLOR[v]},
            error_x={"type": "data", "symmetric": False, "array": [d.hi - d.mean], "arrayminus": [d.mean - d.lo],
                     "color": _COLOR[v], "thickness": 2, "width": 5},
            hovertemplate=f"{html.escape(o.scenario.name, quote=False)}<br>{signed(d.mean)} adet/saat<br>"
                          f"%95 aralık {signed(d.lo)} ile {signed(d.hi)}<extra></extra>"))
        top += h

    lows = [d.lo for _, d in rows] + [0.0]
    highs = [d.hi for _, d in rows] + [0.0]
    pad = max((max(highs) - min(lows)) * 0.08, 0.05)
    fig.add_vline(x=0, line={"color": theme.PEWTER, "width": 1}, layer="below")
    fig.update_layout(
        title={"text": "Verim farkı (adet/saat)", "x": 0, "xref": "paper"},
        height=total + _TOP + _BOTTOM, showlegend=False, separators=",.",
        margin={"l": 12, "r": 12, "t": _TOP, "b": _BOTTOM})
    style_figure(fig)
    fig.update_xaxes(range=[min(lows) - pad, max(highs) + pad], showgrid=True, fixedrange=True, nticks=7,
                     title_text=f"Mevcut duruma göre fark (adet/saat)<br>Mevcut yerleşim: {html.escape(layout.name, quote=False)}")
    fig.update_yaxes(range=[0, total], visible=False, fixedrange=True)
    return fig
