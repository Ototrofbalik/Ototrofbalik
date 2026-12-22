"""[Layout&Routing Engineer] Spaghetti Chart (Plotly).

Renk = araç tipi, çizgi kalınlığı = frekans (hareket/saat, doğrusal min-max), ok = yön, rozet = hareket sırası.
Ortak koridordaki rotalar yalnız GÖRSEL olarak paralel şeritlere ofsetlenir (Route/FlowMetrics nesnelerine yazılmaz;
hover ve metrikler gerçek mesafeyi kullanır). Koridorlar metre cinsinden dikdörtgen dolgu olarak çizilir.
Figür genişliği bilinmez (arayüzde ~340-1200 px): konumlar piksel kaydırmasıyla ve eksen alanına bağlı verilir;
etiket/rozet/ok çakışmaları dar genişliğe karşılık gelen bir referans ölçekle (px/m) hesaplanır.
Not: Route frekans taşımaz; frekans FlowMetrics.cells (from,to) hücresinden okunur. Aynı (from,to) çiftinde
birden fazla araç varsa hücre toplamı her araç çizgisine yazılır (hover'da belirtilir).
"""
from __future__ import annotations

import math
import textwrap
from collections import Counter

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from backend import theme
from backend.schemas import FlowMetrics, Layout, Route, RouteSet, ValidationIssue, VehicleType

VEHICLE_COLOR = {v: theme.VEHICLE[v.value] for v in VehicleType}
VEHICLE_LABEL = {
    VehicleType.OPERATOR: "Operatör",
    VehicleType.FORKLIFT: "Forklift",
    VehicleType.AGV: "AGV",
}
_RED = theme.ALERT
_WIDTH_SAMPLE_COLOR = theme.PEWTER   # VEHICLE_COLOR içinde OLMAMALI (sahte lejant izleri rota sayılmasın)
_AGV_DASH = "longdashdot"            # renge ek ayrım; "dash" (yaklaşık) ve "dot" (0 frekans) ile çakışmaz
TITLE_SIZE = 17

W_MIN, W_MAX, W_SINGLE = 2.0, 9.0, 5.0
MAX_BADGES = 30
MAX_TABLE_ROWS = 12
_BADGE_T = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.15, 0.85)
# Referans ölçek için varsayılan çizim alanı genişliği (px): ~340 px figür; renk çubuklu ısı haritası daha dar.
_REF_PLOT_PX, _REF_HEAT_PX = 270, 200
_BADGE_HALF_PX = 10
_LABEL_CHAR_PX, _LABEL_LINE_PX = 5.6, 13
_Pt = tuple[float, float]
_Box = tuple[float, float, float, float]


# --------------------------------------------------------------------------- ortak görünüm
def rgba(color: str, alpha: float) -> str:
    """Tema renginin (#RRGGBB) saydam hali."""
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alpha})"


def style_figure(fig: go.Figure) -> go.Figure:
    """Tüm figürlerin ortak görünümü (docs/design_system.md). Yalnız görünüm: veriye ve yerleşime dokunmaz."""
    fig.update_layout(
        font={"family": theme.FONT_FIGURE, "color": theme.GRAPHITE},
        paper_bgcolor=theme.WHITE, plot_bgcolor=theme.WHITE,
        title_font={"family": theme.FONT_FIGURE, "size": TITLE_SIZE, "color": theme.CARBON},
        hoverlabel={"bgcolor": theme.WHITE, "bordercolor": theme.SILVER,
                    "font": {"family": theme.FONT_FIGURE, "color": theme.CARBON}})
    axis = {"showline": False, "zeroline": False, "ticks": "", "gridcolor": theme.CLOUD,
            "tickfont": {"color": theme.PEWTER}, "title_font": {"color": theme.PEWTER}}
    fig.update_xaxes(**axis)
    fig.update_yaxes(**axis)
    return fig


# --------------------------------------------------------------------------- yardımcılar
def _sp(row: int | None, col: int | None) -> dict:
    return {"row": row, "col": col} if row is not None else {}


def _key(a: _Pt, b: _Pt) -> tuple[_Pt, _Pt]:
    ra, rb = (round(a[0], 3), round(a[1], 3)), (round(b[0], 3), round(b[1], 3))
    return (ra, rb) if ra <= rb else (rb, ra)


def _pt_seg_dist(p: _Pt, a: _Pt, b: _Pt) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _seg_hits_box(a: _Pt, b: _Pt, box: _Box) -> bool:
    """Liang-Barsky: [a,b] doğru parçası kutuyla (x0,y0,x1,y1) kesişiyor mu?"""
    x0, y0, x1, y1 = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return False
            t0 = max(t0, t)
        else:
            if t < t0:
                return False
            t1 = min(t1, t)
    return True


def _in_box(p: _Pt, box: _Box, pad: float = 0.0) -> bool:
    return box[0] - pad <= p[0] <= box[2] + pad and box[1] - pad <= p[1] <= box[3] + pad


# --------------------------------------------------------------------------- paralel ofset (yalnız görsel)
def _split_paths(paths: list[list[_Pt]]) -> list[list[_Pt]]:
    """Tüm rotaların düğüm kümesiyle segmentleri böler (ortak ara noktalar; paylaşım yuvarlamayla kaçmasın)."""
    nodes = sorted({(round(p[0], 3), round(p[1], 3)) for path in paths for p in path})
    out: list[list[_Pt]] = []
    for path in paths:
        res: list[_Pt] = []
        for a, b in zip(path, path[1:], strict=False):
            if not res:
                res.append(a)
            dx, dy = b[0] - a[0], b[1] - a[1]
            ll = dx * dx + dy * dy
            if ll < 1e-12:
                continue
            xl, xh = min(a[0], b[0]) - 1e-6, max(a[0], b[0]) + 1e-6
            yl, yh = min(a[1], b[1]) - 1e-6, max(a[1], b[1]) + 1e-6
            mids = []
            for n in nodes:
                if not (xl <= n[0] <= xh and yl <= n[1] <= yh):
                    continue
                t = ((n[0] - a[0]) * dx + (n[1] - a[1]) * dy) / ll
                if 1e-6 < t < 1 - 1e-6 and _pt_seg_dist(n, a, b) < 1e-6:
                    mids.append((t, n))
            mids.sort()
            res.extend(n for _, n in mids)
            res.append(b)
        out.append(res if res else list(path))
    return out


def _segments(path: list[_Pt]):
    for a, b in zip(path, path[1:], strict=False):
        if math.dist(a, b) > 1e-9:
            yield a, b


def _level_runs(segs: list[tuple]) -> list[tuple]:
    """Aynı yönde devam eden segmentlere tek ofset verir: en çok paylaşılan (eşitse en uzun) segmentinki.
    Böylece ortak parçadan tek kullanıcılı parçaya geçerken basamak oluşmaz."""
    runs: list[list[tuple]] = []
    for sg in segs:
        if runs:
            u0, u1 = runs[-1][-1][2], sg[2]
            if abs(u0[0] * u1[1] - u0[1] * u1[0]) < 1e-9 and u0[0] * u1[0] + u0[1] * u1[1] > 0:
                runs[-1].append(sg)
                continue
        runs.append([sg])
    out: list[tuple] = []
    for run in runs:
        best = max(run, key=lambda g: g[5])
        out += [(g[0], g[1], g[2], best[3], best[4]) for g in run]
    return out


def _offset_paths(routes_shown: list[Route], layout: Layout) -> dict[int, list[_Pt]]:
    """Rota başına görsel ofsetli polyline (yalnız network modu). Route nesnelerine DOKUNMAZ."""
    raw = {i: [(p.x, p.y) for p in r.points] for i, r in enumerate(routes_shown)}
    if not routes_shown or any(r.mode != "network" for r in routes_shown):
        return raw
    idxs = list(raw)
    split = dict(zip(idxs, _split_paths([raw[i] for i in idxs]), strict=True))
    seg_users: dict[tuple, list[int]] = {}
    for i in idxs:
        for a, b in _segments(split[i]):
            k = _key(a, b)
            if k[0] == k[1]:
                continue
            users = seg_users.setdefault(k, [])
            if i not in users:
                users.append(i)
    # --- şerit atama: rota başına tek, açgözlü renklendirme
    neigh: dict[int, set[int]] = {i: set() for i in idxs}
    for users in seg_users.values():
        for u in users:
            neigh[u].update(v for v in users if v != u)
    order = sorted(idxs, key=lambda i: (-len(raw[i]), routes_shown[i].vehicle.value,
                                       routes_shown[i].from_id, routes_shown[i].to_id))
    lane: dict[int, int] = {}
    for i in order:
        used = {lane[j] for j in neigh[i] if j in lane}
        lane[i] = next(n for n in range(len(idxs) + 1) if n not in used)
    # --- segment bağlamı (koridor / istasyon kolu) ve şerit kümeleri
    corr_segs = [(c.id, c.width, [(p.x, p.y) for p in c.points]) for c in layout.corridors]

    def ctx_of(k: tuple[_Pt, _Pt]) -> tuple[tuple, float]:
        best = None
        for cid, w, pts in corr_segs:
            for a, b in zip(pts, pts[1:], strict=False):
                if _pt_seg_dist(k[0], a, b) < 1e-3 and _pt_seg_dist(k[1], a, b) < 1e-3:
                    if best is None or w > best[1]:
                        best = (("c", cid), w)
        return best if best else (("a", k), 1.0)

    seg_ctx = {k: ctx_of(k) for k in seg_users}
    ctx_lanes: dict[tuple, set[int]] = {}
    for k, users in seg_users.items():
        ctx_lanes.setdefault(seg_ctx[k][0], set()).update(lane[u] for u in users)

    def seg_d(k: tuple[_Pt, _Pt], i: int) -> float:
        if len(seg_users[k]) <= 1:
            return 0.0
        ctx, w = seg_ctx[k]
        ls = sorted(ctx_lanes[ctx])
        n = len(ls)
        s = min(0.5, 0.8 * w / n)
        return (ls.index(lane[i]) - (n - 1) / 2) * s

    out: dict[int, list[_Pt]] = {}
    for i in idxs:
        segs = []   # (a, b, u, normal, d)
        for a, b in _segments(split[i]):
            k = _key(a, b)
            ln = math.dist(a, b)
            u = ((b[0] - a[0]) / ln, (b[1] - a[1]) / ln)
            cx, cy = k[1][0] - k[0][0], k[1][1] - k[0][1]
            cl = math.hypot(cx, cy)
            segs.append((a, b, u, (-cy / cl, cx / cl), seg_d(k, i), (len(seg_users[k]), ln)))   # normal: kanonik solu
        if not segs:
            out[i] = raw[i]
            continue
        segs = _level_runs(segs)
        pts: list[_Pt] = [raw[i][0]]
        n0, d0 = segs[0][3], segs[0][4]
        if abs(d0) > 1e-9:      # uç noktalar gerçek kalır; kayma yalnız uçta kısa bir dik parça
            pts.append((raw[i][0][0] + n0[0] * d0, raw[i][0][1] + n0[1] * d0))
        for s0, s1 in zip(segs, segs[1:], strict=False):
            _a0, p, u0, n0, d0 = s0
            _a1, _b1, u1, n1, d1 = s1
            q0 = (p[0] + n0[0] * d0, p[1] + n0[1] * d0)
            q1 = (p[0] + n1[0] * d1, p[1] + n1[1] * d1)
            cr = u0[0] * u1[1] - u0[1] * u1[0]
            if abs(cr) < 1e-9:      # paralel: aynı d ise tek nokta, değilse basamak
                pts.extend([q0] if abs(d0 - d1) < 1e-9 else [q0, q1])
                continue
            t = ((q1[0] - q0[0]) * u1[1] - (q1[1] - q0[1]) * u1[0]) / cr
            m = (q0[0] + t * u0[0], q0[1] + t * u0[1])
            if math.dist(m, p) > 3 * max(abs(d0), abs(d1), 1e-9):
                pts.extend([q0, q1])    # bevel (miter patlaması)
            else:
                pts.append(m)
        n1, d1 = segs[-1][3], segs[-1][4]
        if abs(d1) > 1e-9:
            pts.append((raw[i][-1][0] + n1[0] * d1, raw[i][-1][1] + n1[1] * d1))
        pts.append(raw[i][-1])
        out[i] = pts
    return out


def _cum(path: list[_Pt]) -> list[float]:
    c = [0.0]
    for a, b in zip(path, path[1:], strict=False):
        c.append(c[-1] + math.dist(a, b))
    return c


def _at(path: list[_Pt], cum: list[float], s: float) -> tuple[float, float, float]:
    """Yay uzunluğu s noktasında (x, y, ok açısı[derece, 'up' referansı, saat yönü])."""
    s = max(0.0, min(cum[-1], s))
    j = 0
    while j < len(path) - 2 and cum[j + 1] < s - 1e-12:
        j += 1
    a, b = path[j], path[j + 1]
    seg = cum[j + 1] - cum[j]
    t = 0.0 if seg < 1e-12 else (s - cum[j]) / seg
    dx, dy = b[0] - a[0], b[1] - a[1]
    return a[0] + dx * t, a[1] + dy * t, math.degrees(math.atan2(dx, dy))


# --------------------------------------------------------------------------- metin yardımcıları
def _short(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def _layout_label(name: str, n: int) -> str:
    """Uzun layout adında ayırt edici son parçayı ('... — Yerel arama') tutar ve kısaltır."""
    return _short(name.rsplit(" — ", 1)[-1], n)


def _wrap(text: str, width: int) -> str:
    return "<br>".join(textwrap.wrap(text, width)) or text


def _title(lines: list[str]) -> tuple[dict, int]:
    """Sol üstte, figür (container) köşesine piksel dolgusuyla bağlı başlık ve gereken üst boşluk."""
    text = "<br>".join(lines)
    n = text.count("<br>") + 1
    return ({"text": text, "font": {"size": TITLE_SIZE, "color": theme.CARBON}, "x": 0, "xref": "container",
             "xanchor": "left", "y": 1, "yref": "container", "yanchor": "top", "pad": {"l": 8, "t": 20}},
            34 + 22 * n)


# --------------------------------------------------------------------------- taban çizim
def _ref_ppm(layout: Layout, plot_px: int = _REF_PLOT_PX) -> float:
    return plot_px / (layout.facility.width + 2)


def _plot_height(layout: Layout) -> int:
    fac = layout.facility
    return max(240, min(420, round(420 * (fac.height + 2) / (fac.width + 2))))


def _label_variants(name: str) -> list[str]:
    """Uzundan kısaya: tam ad, sonra iki satır ve baş harfler ya da ilk dört harf. Tam ad hover'dadır."""
    words = name.split()
    out = [name]
    if len(words) > 1:
        cut = min(range(1, len(words)), key=lambda k: max(len(" ".join(words[:k])), len(" ".join(words[k:]))))
        out.append(" ".join(words[:cut]) + "<br>" + " ".join(words[cut:]))
        out.append("".join(w[0] for w in words[:4]).upper())
    else:
        if len(name) > 5:
            out.append(name[:4] + ".")
    return out


def _overlap(a: _Box, b: _Box) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _label_boxes(layout: Layout, paths: list[list[_Pt]] | None, ppm: float | None = None) -> dict[str, dict]:
    """İstasyon etiketi yerleşimi (referans ölçekte metre kutuları). Öncelik: üst/alt (rota geçişi az olan),
    sonra yan/iç; diğer etiket ve istasyonlarla çakışırsa daha kısa metin denenir."""
    ppm = ppm or _ref_ppm(layout)
    fac = layout.facility
    feet = {s.id: (f.x, f.y, f.x2, f.y2) for s in layout.workstations for f in [s.footprint()]}
    obstacles = [(o.rect.x, o.rect.y, o.rect.x2, o.rect.y2) for o in layout.obstacles]
    res: dict[str, dict] = {}

    def crossings(box: _Box) -> int:
        return sum(_seg_hits_box(a, b, box) for path in paths or [] for a, b in zip(path, path[1:], strict=False))

    for s in layout.workstations:
        r, c = s.footprint(), s.center()
        chosen = None
        crossed: dict | None = None      # çakışmasız ama rota üstünde kalan ilk (en uzun metinli) aday
        fallback: tuple[float, dict] | None = None
        for text in _label_variants(s.name):
            parts = text.split("<br>")
            w = (max(len(t) for t in parts) * _LABEL_CHAR_PX + 8) / ppm
            h = (len(parts) * _LABEL_LINE_PX + 4) / ppm
            gap = 2 / ppm
            cands = [
                ((c.x - w / 2, r.y2 + gap, c.x + w / 2, r.y2 + gap + h),
                 {"x": c.x, "y": r.y2, "yanchor": "bottom", "yshift": 2}),
                ((c.x - w / 2, r.y - gap - h, c.x + w / 2, r.y - gap),
                 {"x": c.x, "y": r.y, "yanchor": "top", "yshift": -2}),
                ((r.x2 + gap, c.y - h / 2, r.x2 + gap + w, c.y + h / 2),
                 {"x": r.x2, "y": c.y, "xanchor": "left", "xshift": 2}),
                ((r.x - gap - w, c.y - h / 2, r.x - gap, c.y + h / 2),
                 {"x": r.x, "y": c.y, "xanchor": "right", "xshift": -2}),
                ((c.x - w / 2, c.y - h / 2, c.x + w / 2, c.y + h / 2), {"x": c.x, "y": c.y}),
            ]
            free: list[tuple[int, int, int, dict]] = []
            for rank, (box, pos) in enumerate(cands):
                area = w * h
                out_area = area - _overlap(box, (-2.0, -1.0, fac.width + 2.0, fac.height + 2.5))
                bad = out_area + sum(_overlap(box, v["box"]) for v in res.values())
                bad += sum(_overlap(box, f) for sid, f in feet.items() if sid != s.id)
                bad += sum(_overlap(box, o) for o in obstacles)
                entry = {"box": box, "pos": pos, "text": text}
                if bad < 1e-9:
                    free.append((0 if rank < 2 else 1, crossings(box), rank, entry))
                if fallback is None or bad / area < fallback[0]:
                    fallback = (bad / area, entry)
            if free:
                best = min(free, key=lambda t: (t[1] > 0, *t[:3]))
                if best[1] == 0:
                    chosen = best[3]
                    break
                crossed = crossed or best[3]
        res[s.id] = chosen or crossed or fallback[1]
    return res


def _draw_base(fig: go.Figure, layout: Layout, row: int | None = None, col: int | None = None,
               bad_ids: set[str] | None = None, paths: list[list[_Pt]] | None = None,
               ppm: float | None = None, corridor_fill: str = theme.ASH) -> dict[str, dict]:
    bad_ids = bad_ids or set()
    sp = _sp(row, col)
    fac = layout.facility
    fig.add_shape(type="rect", x0=0, y0=0, x1=fac.width, y1=fac.height,
                  line={"color": theme.CARBON, "width": 1}, fillcolor=rgba(theme.WHITE, 0), layer="below", **sp)
    for c in layout.corridors:
        bad = c.id in bad_ids
        xs: list[float | None] = []
        ys: list[float | None] = []
        h = c.width / 2
        for a, b in zip(c.points, c.points[1:], strict=False):
            ln = math.hypot(b.x - a.x, b.y - a.y)
            if ln < 1e-9:
                continue
            ux, uy = (b.x - a.x) / ln, (b.y - a.y) / ln
            nx, ny = -uy, ux
            p0 = (a.x - ux * h, a.y - uy * h)
            p1 = (b.x + ux * h, b.y + uy * h)
            corners = [(p0[0] + nx * h, p0[1] + ny * h), (p1[0] + nx * h, p1[1] + ny * h),
                       (p1[0] - nx * h, p1[1] - ny * h), (p0[0] - nx * h, p0[1] - ny * h)]
            corners.append(corners[0])
            xs += [q[0] for q in corners] + [None]
            ys += [q[1] for q in corners] + [None]
        fig.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines", fill="toself", line={"width": 0},
            fillcolor=rgba(_RED, 0.30) if bad else corridor_fill, hoveron="fills",
            hoverinfo="text", text=f"Koridor {c.id} ({c.width:g} m{', tek yön' if c.one_way else ''})",
            showlegend=False), **sp)
    for o in layout.obstacles:
        r, bad = o.rect, o.id in bad_ids
        fig.add_shape(type="rect", x0=r.x, y0=r.y, x1=r.x2, y1=r.y2,
                      line={"color": _RED if bad else theme.PEWTER, "width": 2 if bad else 1},
                      fillcolor=rgba(_RED, 0.45) if bad else theme.PEWTER, **sp)
    for s in layout.workstations:
        r, bad = s.footprint(), s.id in bad_ids
        fig.add_shape(type="rect", x0=r.x, y0=r.y, x1=r.x2, y1=r.y2, layer="below",
                      line={"color": _RED if bad else theme.PEWTER, "width": 3 if bad else 1},
                      fillcolor=rgba(_RED, 0.25) if bad else theme.WHITE, **sp)
    labels = _label_boxes(layout, paths, ppm)
    for s in layout.workstations:
        bad = s.id in bad_ids
        fig.add_annotation(
            text=labels[s.id]["text"], hovertext=s.name, showarrow=False, bgcolor=rgba(theme.WHITE, 0.85),
            borderpad=1, font={"size": 10, "color": _RED if bad else theme.CARBON},
            name=f"station:{s.id}", **labels[s.id]["pos"], **sp)
    return labels


def _style_axes(fig: go.Figure, layout: Layout, row: int | None = None, col: int | None = None,
                size: tuple[float, float] | None = None) -> None:
    """1:1 ölçek; iki eksen de 'domain' ile daralır (aralık tesis sınırlarında kalır). Izgara kapalı:
    Plotly ızgarayı istasyon dolgularının üstüne çiziyor. size verilirse aralık o (genişlik, yükseklik) olur."""
    width, height = size or (layout.facility.width, layout.facility.height)
    sp = _sp(row, col)
    n = max(row or 1, col or 1)
    fig.update_xaxes(range=[-1, width + 1], title_text="x (m)", constrain="domain",
                     showgrid=False, zeroline=False, **sp)
    fig.update_yaxes(range=[-1, height + 1], title_text="y (m)", scaleanchor="x" if n == 1 else f"x{n}",
                     scaleratio=1, constrain="domain", showgrid=False, zeroline=False, **sp)


def _cell_moves(metrics: FlowMetrics) -> dict[tuple[str, str], float]:
    return {(c.from_id, c.to_id): c.moves_per_hour for c in metrics.cells}


def _shown(routes: RouteSet, vehicles: set[VehicleType] | None) -> list[tuple[int, Route]]:
    """(hareket no, rota): numara filtreden bağımsız, RouteSet içindeki sıraya göre 1'den başlar."""
    return [(i + 1, r) for i, r in enumerate(routes.routes)
            if r.reachable and len(r.points) >= 2 and (vehicles is None or r.vehicle in vehicles)]


def _freq_range(shown: list[tuple[int, Route]], moves: dict[tuple[str, str], float]) -> tuple[float, float] | None:
    fs = [moves.get((r.from_id, r.to_id), 0.0) for _, r in shown]
    return (min(fs), max(fs)) if fs else None


def _width(freq: float, fmin: float, fmax: float) -> float:
    """Doğrusal min-max kalınlık (px); frekanslar eşitse W_SINGLE, frekans 0 ise W_MIN."""
    if freq <= 0:
        return W_MIN
    if fmax - fmin < 1e-9:
        return W_SINGLE
    return W_MIN + (W_MAX - W_MIN) * (freq - fmin) / (fmax - fmin)


def _pick_badge(path: list[_Pt], cum: list[float], placed: list[_Pt], stations: list[_Box],
                labels: list[_Box], sep: float, half: float) -> float:
    """Rozet konumu. Etiket kutusuna binmemek zorunlu koşul; istasyon dışı ve diğer rozetlerden uzaklık
    yer darsa sırayla gevşetilir. Hiç boş yer yoksa etiketlerle en az örtüşen nokta seçilir."""
    total = cum[-1]
    ts = _BADGE_T + tuple(k / 100 for k in range(5, 96))
    pts = [(t * total, _at(path, cum, t * total)[:2]) for t in ts]
    for min_sep, avoid_stations in ((sep, True), (0.75 * sep, True), (0.75 * sep, False), (0.0, False)):
        for s, q in pts:
            if (all(math.dist(q, o) >= min_sep for o in placed)
                    and not any(_in_box(q, b, half) for b in labels)
                    and not (avoid_stations and any(_in_box(q, b, half) for b in stations))):
                return s
    return min(pts, key=lambda p: sum(_overlap((p[1][0] - half, p[1][1] - half, p[1][0] + half, p[1][1] + half), b)
                                      for b in labels))[0]


def _arrow_positions(path: list[_Pt], cum: list[float], stations: list[_Box], badges: list[_Pt],
                     labels: list[_Box], clear: float) -> list[float]:
    """Ok konumları (yay uzunluğu): yalnız istasyon ayak izleri DIŞINDA; köşe, rozet ve etiketten uzak.
    Yer darsa rozet/köşe koşulu gevşetilir, ayak izi koşulu asla."""
    total = cum[-1]
    step = min(0.2, total / 40)
    outside = []
    for k in range(int(total / step) + 1):
        s = k * step
        x, y, _ = _at(path, cum, s)
        if not any(_in_box((x, y), b, 0.2) for b in stations):
            outside.append((s, (x, y)))
    if not outside:
        return []
    length = len(outside) * step
    n = max(1, min(8, int(length / 4)))
    for factor, corner, pad in ((1.0, 1.2, 0.35), (0.75, 0.9, 0.3), (0.75, 0.4, 0.2), (0.5, 0.2, 0.0),
                                (0.0, 0.0, None)):
        cands = [s for s, q in outside
                 if all(abs(s - v) >= corner for v in cum)
                 and all(math.dist(q, b) >= clear * factor for b in badges)
                 and not (pad is not None and any(_in_box(q, b, pad * clear) for b in labels))]
        if cands:
            break
    else:
        return []
    out: list[float] = []
    for k in range(n):
        target = outside[min(len(outside) - 1, int((k + 0.5) * len(outside) / n))][0]
        s = min(cands, key=lambda c: abs(c - target))
        if all(abs(s - o) >= 3.0 for o in out):
            out.append(s)
    return sorted(out)


def _draw_routes(fig: go.Figure, routes: RouteSet, metrics: FlowMetrics, vehicles: set[VehicleType] | None,
                 row: int | None = None, col: int | None = None, legend: bool = True,
                 scale: tuple[float, float] | None = None, layout: Layout | None = None,
                 paths: dict[int, list[_Pt]] | None = None, labels: dict[str, dict] | None = None,
                 seen: set[VehicleType] | None = None, ppm: float | None = None) -> int:
    """Rota izleri (rota başına 1 çizgi + 1 ok izi), hareket rozetleri (annotation) ve kalınlık lejantı."""
    sp = _sp(row, col)
    moves = _cell_moves(metrics)
    shown = _shown(routes, vehicles)
    if not shown:
        return 0
    if paths is None:
        paths = (_offset_paths([r for _, r in shown], layout) if layout is not None
                 else {i: [(p.x, p.y) for p in r.points] for i, (_, r) in enumerate(shown)})
    fmin, fmax = scale if scale is not None else _freq_range(shown, moves)
    pair_vehicles = Counter((r.from_id, r.to_id) for r in routes.routes)
    seen = seen if seen is not None else set()
    badge_ids = {id(r) for _, r in sorted(
        shown, key=lambda nr: -(moves.get((nr[1].from_id, nr[1].to_id), 0.0) * nr[1].distance_m))[:MAX_BADGES]}
    ppm = ppm or (_ref_ppm(layout) if layout is not None else 8.0)
    sep = 20 / ppm       # rozet/ok merkezleri arası en az ~20 px (referans ölçekte)
    stations = [(f.x, f.y, f.x2, f.y2) for s in (layout.workstations if layout is not None else [])
                for f in [s.footprint()]]
    label_boxes = [v["box"] for v in (labels or {}).values()]
    # önce tüm rozetler yerleşir, sonra oklar hepsinden kaçar
    placed: list[_Pt] = []
    badge_at: dict[int, _Pt] = {}
    for i, (_, r) in enumerate(shown):
        cum = _cum(paths[i])
        if id(r) in badge_ids and cum[-1] > 0:
            x, y, _a = _at(paths[i], cum, _pick_badge(paths[i], cum, placed, stations, label_boxes, sep,
                                                      _BADGE_HALF_PX / ppm))
            badge_at[i] = (x, y)
            placed.append((x, y))
    for i, (no, r) in enumerate(shown):
        f = moves.get((r.from_id, r.to_id), 0.0)
        color = VEHICLE_COLOR[r.vehicle]
        note = " (hücre toplamı; aynı çiftte birden fazla araç)" if pair_vehicles[(r.from_id, r.to_id)] > 1 else ""
        hover = (f"{r.from_id} → {r.to_id}<br>{VEHICLE_LABEL[r.vehicle]}<br>{f:g} hareket/sa{note}"
                 f"<br>{r.distance_m:.1f} m ({r.mode})<br>{f * r.distance_m:.0f} m/sa")
        first = r.vehicle not in seen
        seen.add(r.vehicle)
        w = _width(f, fmin, fmax)
        dash = ("dash" if r.mode != "network" else "dot" if f <= 0
                else _AGV_DASH if r.vehicle == VehicleType.AGV else "solid")
        path = paths[i]
        fig.add_trace(go.Scatter(
            x=[q[0] for q in path], y=[q[1] for q in path], mode="lines",
            line={"color": color, "width": w, "dash": dash},
            opacity=0.9, name=VEHICLE_LABEL[r.vehicle], legendgroup=r.vehicle.value,
            showlegend=bool(first and legend), hoverinfo="text", text=hover), **sp)
        cum = _cum(path)
        total = cum[-1]
        if i in badge_at:
            bx, by = badge_at[i]
            fig.add_annotation(
                x=bx, y=by, text=f"{no}", showarrow=False, bgcolor=theme.WHITE, bordercolor=color,
                borderwidth=2, borderpad=1, name=f"move:{no}",
                font={"size": 11, "color": theme.PEWTER if color == theme.FOG else color},
                hovertext=f"{no} · {r.from_id}→{r.to_id} · {f:g}/sa · {r.distance_m:.0f} m", **sp)
        if total > 1e-9:
            sel = _arrow_positions(path, cum, stations, placed, label_boxes, sep)
            pts = [_at(path, cum, s) for s in sel]
            fig.add_trace(go.Scatter(
                x=[p[0] for p in pts], y=[p[1] for p in pts], mode="markers",
                marker={"symbol": "arrow", "size": min(15.0, max(10.0, 7 + 0.8 * w)), "color": color,
                        "angleref": "up", "angle": [p[2] for p in pts], "line": {"color": theme.WHITE, "width": 1}},
                hoverinfo="skip", showlegend=False), **sp)
    if legend:
        samples = ([(W_SINGLE, f"Tüm hareketler {fmax:g}/sa (eşit kalınlık)")] if fmax - fmin < 1e-9
                   else [(W_MIN, f"İnce = {fmin:g}/sa"), (W_MAX, f"Kalın = {fmax:g}/sa")])
        for wd, name in samples:
            fig.add_trace(go.Scatter(
                x=[None], y=[None], mode="lines", line={"color": _WIDTH_SAMPLE_COLOR, "width": wd},
                name=name, legendgroup="width", hoverinfo="skip", showlegend=True), **sp)
    return len(shown)


def _move_table(shown: list[tuple[int, Route]], moves: dict[tuple[str, str], float]) -> tuple[str, int]:
    lines = []
    for no, r in shown[:MAX_TABLE_ROWS]:
        f = moves.get((r.from_id, r.to_id), 0.0)
        lines.append(f"{no} · {_short(r.from_id, 8)}→{_short(r.to_id, 8)} · {VEHICLE_LABEL[r.vehicle]} · {f:g}/sa · "
                     f"{r.distance_m:.0f} m · {f * r.distance_m:.0f} m/sa")
    if len(shown) > MAX_TABLE_ROWS:
        lines.append(f"+{len(shown) - MAX_TABLE_ROWS} hareket daha (hover)")
    return "<br>".join(lines), len(lines)


def _draw_panel(fig: go.Figure, layout: Layout, routes: RouteSet, metrics: FlowMetrics,
                vehicles: set[VehicleType] | None, row: int | None = None, col: int | None = None,
                legend: bool = True, scale: tuple[float, float] | None = None,
                seen: set[VehicleType] | None = None, ppm: float | None = None) -> int:
    shown = _shown(routes, vehicles)
    paths = _offset_paths([r for _, r in shown], layout)
    labels = _draw_base(fig, layout, row, col, paths=list(paths.values()), ppm=ppm)
    return _draw_routes(fig, routes, metrics, vehicles, row, col, legend, scale, layout, paths, labels, seen, ppm)


def _key_lines(mode: str, agv: bool = False) -> list[str]:
    lines = ["Renk = araç · Kalınlık = hareket/sa", "Ok = yön · No = hareket sırası"]
    if agv and mode == "network":
        lines.append("Çizgi-nokta = AGV")
    if mode != "network":
        lines.append("Kesikli = yaklaşık (koridor yolu değil)")
    return lines


def _has_agv(shown: list[tuple[int, Route]]) -> bool:
    return any(r.vehicle == VehicleType.AGV for _, r in shown)


def _legend(mode: str = "network", titled: bool = True, agv: bool = False) -> dict:
    legend = {"orientation": "h", "yref": "container", "y": 0, "yanchor": "bottom", "x": 0, "xref": "container",
              "xanchor": "left", "font": {"size": 11}}
    if titled:
        legend["title"] = {"text": "<br>".join(_key_lines(mode, agv)), "side": "top", "font": {"size": 11}}
    return legend


# --------------------------------------------------------------------------- public API
def spaghetti_figure(layout: Layout, routes: RouteSet, metrics: FlowMetrics,
                     vehicles: set[VehicleType] | None = None, title: str = "") -> go.Figure:
    """Layout + istasyonlar + engeller + yönlü rota çizgileri (araç rengi, frekansla kalınlık, ok, hareket no)."""
    fig = go.Figure()
    _draw_panel(fig, layout, routes, metrics, vehicles)
    _style_axes(fig, layout)
    shown = _shown(routes, vehicles)
    lines = [f"Spaghetti Chart — D_total {metrics.total_distance_m_per_hour:.0f} m/sa",
             f"<sup>{_short(layout.name, 48)}</sup>"]
    if title:
        lines = [_wrap(title, 36)]
    elif routes.mode != "network":
        lines.append(f"<sup>{routes.mode}: gerçek koridor yolu DEĞİL</sup>")
    title_cfg, top = _title(lines)
    table_px = 0
    if shown:
        text, nlines = _move_table(shown, _cell_moves(metrics))
        key = _key_lines(routes.mode, _has_agv(shown))
        text += "<br><br>" + "<br>".join(key)
        nlines += 1 + len(key)
        # x ekseninin (daralmış olsa da) altına piksel kaydırmasıyla bağlı
        fig.add_annotation(text=text, xref="paper", yref="y domain", x=0, y=0, xshift=-40, yshift=-42,
                           xanchor="left", yanchor="top", align="left", showarrow=False,
                           font={"size": 10, "color": theme.GRAPHITE}, name="move_table")
        table_px = 13 * nlines
    bottom = 42 + table_px + 40      # eksen başlığı + tablo/açıklama + (dar ekranda iki satır) lejant
    fig.update_layout(title=title_cfg, legend=_legend(routes.mode, titled=not shown),
                      height=top + _plot_height(layout) + bottom,
                      margin={"l": 50, "r": 12, "t": top, "b": bottom})
    return style_figure(fig)


def heatmap_figure(layout: Layout, routes: RouteSet, metrics: FlowMetrics) -> go.Figure:
    """Izgara hücresi başına geçen hareket/saat (her rota hücreye en fazla bir kez sayılır)."""
    g = layout.facility.grid
    nx_, ny_ = math.ceil(layout.facility.width / g), math.ceil(layout.facility.height / g)
    z = [[0.0] * nx_ for _ in range(ny_)]
    moves = _cell_moves(metrics)
    for r in routes.routes:
        if not r.reachable or len(r.points) < 2:
            continue
        f = moves.get((r.from_id, r.to_id), 0.0)
        cells: set[tuple[int, int]] = set()
        for a, b in zip(r.points, r.points[1:], strict=False):
            n = max(1, int(math.dist((a.x, a.y), (b.x, b.y)) / (g / 4)))
            for k in range(n + 1):
                x = a.x + (b.x - a.x) * k / n
                y = a.y + (b.y - a.y) * k / n
                i, j = min(int(x // g), nx_ - 1), min(int(y // g), ny_ - 1)
                if 0 <= i < nx_ and 0 <= j < ny_:
                    cells.add((i, j))
        for i, j in cells:
            z[j][i] += f
    zz = [[v if v > 0 else None for v in row] for row in z]
    fig = go.Figure()
    real = [[(p.x, p.y) for p in r.points] for r in routes.routes if r.reachable and len(r.points) >= 2]
    fig.add_trace(go.Heatmap(
        z=zz, x=[(i + 0.5) * g for i in range(nx_)], y=[(j + 0.5) * g for j in range(ny_)],
        colorscale=theme.SEQ_BLUE, zmin=0, zmax=max((v for r_ in z for v in r_), default=0) or 1, hoverongaps=False,
        colorbar={"title": {"text": "hareket/sa", "side": "right"}, "thickness": 10, "len": 0.85, "xpad": 4, "outlinewidth": 0},
        hovertemplate="x=%{x:.1f} m, y=%{y:.1f} m<br>%{z:g} hareket/sa<extra></extra>"))
    # Plotly heatmap'i çizgi izlerinin altında çizer: koridor dolgusu saydam olmalı, yoksa yoğun hücreler örtülür
    _draw_base(fig, layout, paths=real, ppm=_ref_ppm(layout, _REF_HEAT_PX),   # renk çubuğu yer kaplar
               corridor_fill=rgba(theme.CARBON, 0.05))
    _style_axes(fig, layout)
    title_cfg, top = _title(["Akış yoğunluğu ısı haritası",
                             f"<sup>{_short(layout.name, 40)} ({routes.mode})</sup>"])
    fig.update_layout(title=title_cfg, showlegend=False, margin={"l": 50, "r": 12, "t": top, "b": 50})
    return style_figure(fig)


def before_after_figure(before: tuple[Layout, RouteSet, FlowMetrics], after: tuple[Layout, RouteSet, FlowMetrics]) -> go.Figure:
    """Önce (üstte) / sonra (altta): her panel tekli figür genişliğinde, ortak 1:1 tesis ölçeği ve kalınlık ölçeği."""
    b_l, b_r, b_m = before
    a_l, a_r, a_m = after
    panels = ((b_l, b_r, b_m), (a_l, a_r, a_m))
    d0, d1 = b_m.total_distance_m_per_hour, a_m.total_distance_m_per_hour
    delta = f"{(d1 - d0) / d0 * 100:+.1f}%" if d0 > 0 else "n/a"
    heads = [("Önce", d0, "", b_l.name), ("Sonra", d1, f" ({delta})", a_l.name)]
    size = (max(b_l.facility.width, a_l.facility.width), max(b_l.facility.height, a_l.facility.height))
    plot_h = max(_plot_height(b_l), _plot_height(a_l))
    gap = 88          # üst panelin x ekseni + alt panelin iki satırlık başlığı
    title_cfg, top = _title(["Önce / Sonra — taşıma mesafesi", "karşılaştırması"])
    top += 36         # ilk panel başlığı
    bottom = 145      # x ekseni + lejant
    fig = make_subplots(rows=2, cols=1, vertical_spacing=gap / (2 * plot_h + gap),
                        subplot_titles=[f"{h} · {d:.0f} m/sa" for h, d, _, _ in heads])
    for row, (head, dist, change, name) in enumerate(heads, start=1):
        suffix = "" if row == 1 else "2"
        fig.layout.annotations[row - 1].update(
            text=f"{head} · {dist:.0f} m/sa{change}<br><sup>{_layout_label(name, 32)}</sup>",
            hovertext=name, xref=f"x{suffix} domain", yref=f"y{suffix} domain", x=0.5, y=1, yshift=3,
            yanchor="bottom", font={"size": 13, "color": theme.CARBON}, name=f"panel:{row}")
    ranges = [rg for rg in (_freq_range(_shown(rs, None), _cell_moves(mt)) for _, rs, mt in panels) if rg is not None]
    scale = (min(rg[0] for rg in ranges), max(rg[1] for rg in ranges)) if ranges else None
    seen: set[VehicleType] = set()
    for row, (lay, rs, mt) in enumerate(panels, start=1):
        _draw_panel(fig, lay, rs, mt, None, row, 1, legend=row == 1, scale=scale, seen=seen)
        _style_axes(fig, lay, row, 1, size)
    # dar ekranda 1:1 ölçek paneli kısaltır: boşluk başlıkla çizim arasında değil, panelin altında kalsın
    fig.update_yaxes(constraintoward="top")
    agv = any(_has_agv(_shown(rs, None)) for _, rs, _ in panels)
    fig.update_layout(title=title_cfg, legend=_legend(agv=agv),
                      height=top + 2 * plot_h + gap + bottom, margin={"l": 50, "r": 12, "t": top, "b": bottom})
    return style_figure(fig)


def layout_figure(layout: Layout, issues: list[ValidationIssue] | None = None) -> go.Figure:
    """Yalnız layout görünümü; çakışmalar kırmızı. issues None ise validate_layout ile hesaplanır."""
    if issues is None:
        from backend.layout.validation import validate_layout
        issues = validate_layout(layout).issues
    bad = {i for iss in issues for i in iss.entity_ids}
    fig = go.Figure()
    _draw_base(fig, layout, bad_ids=bad)
    _style_axes(fig, layout)
    n = len(issues)
    title_cfg, top = _title(["Layout" + (f" — {n} sorun (kırmızı)" if n else " — sorun yok"),
                             f"<sup>{_short(layout.name, 48)}</sup>"])
    fig.update_layout(title=title_cfg, showlegend=False,
                      height=top + _plot_height(layout) + 50, margin={"l": 50, "r": 12, "t": top, "b": 50})
    return style_figure(fig)
