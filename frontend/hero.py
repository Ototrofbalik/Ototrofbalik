"""[Frontend] Dashboard kahramanı: gerçek Layout'tan izometrik fabrika (SVG) ve hesaplanmış tek satır durum.

SAF modül: Streamlit yok, dosya/ağ yok. Tesis, koridor, engel ve istasyon konum/ayak izleri layout'tan gelir;
istasyon gövdeleri yalnız TÜRÜ anlatan sade kütlelerdir (ölçülü makine modeli değildir). Araç/insan figürü
çizilmez: konumları modellenmiyor.
"""
from __future__ import annotations

import html
import math
from dataclasses import dataclass, field

from backend import theme
from backend.analytics.bottleneck import SATURATED_UTIL, analyze_bottlenecks
from backend.analytics.heatmaps import station_time_utilization
from backend.schemas import Layout, SimResult, StationKind, Workstation
from frontend.labels import VEHICLE

_AZ, _EL = math.radians(30), math.radians(33)   # bakış: ön yüz (güney) ve sağ yüz (doğu) görünür
_CA, _SA, _SE, _CE = math.cos(_AZ), math.sin(_AZ), math.sin(_EL), math.cos(_EL)
_CANVAS_W, _CANVAS_H = 1150.0, 540.0
_MAX_NAME = 24
_FULL = 0.99


def _mix(a: str, b: str, t: float) -> str:
    """İki tema renginin karışımı (t=0 -> a, t=1 -> b)."""
    pa, pb = (int(a[i:i + 2], 16) for i in (1, 3, 5)), (int(b[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(pa, pb, strict=True))


# (üst, ön, yan) yüz tonları
_W, _A, _S, _F, _C, _B = theme.WHITE, theme.ASH, theme.SILVER, theme.FOG, theme.CARBON, theme.BLUE
_TONES = {
    "body": (_mix(_W, _A, 0.25), _mix(_A, _S, 0.75), _mix(_S, _F, 0.5)),
    "soft": (_W, _mix(_A, _S, 0.35), _mix(_S, _F, 0.15)),
    "dark": (_mix(_S, _F, 0.6), _mix(_F, _C, 0.35), _mix(_F, _C, 0.6)),
    "post": (_S, _mix(_S, _F, 0.7), _mix(_F, _C, 0.2)),
}
_TONES_BN = {
    "body": (_mix(_W, _B, 0.42), _mix(_W, _B, 0.85), _mix(_B, _C, 0.22)),
    "soft": (_mix(_W, _B, 0.22), _mix(_W, _B, 0.55), _mix(_W, _B, 0.85)),
    "dark": (_mix(_B, _C, 0.15), _mix(_B, _C, 0.35), _mix(_B, _C, 0.55)),
}
_FLOOR = _mix(_W, _A, 0.85)
_FLOOR_FRONT, _FLOOR_SIDE = _mix(_A, _S, 0.55), _mix(_A, _S, 1.0)
_CORRIDOR = _mix(_A, _S, 0.5)
_PAD = _mix(_A, _S, 0.3)
_PAD_BN = _mix(_W, _B, 0.22)


def _proj(x: float, y: float, z: float = 0.0) -> tuple[float, float]:
    return x * _CA + y * _SA, -(y * _CA - x * _SA) * _SE - z * _CE


@dataclass
class _Box:
    """Eksenlere paralel kütle (metre). decals: ön yüzde (u0, z0, u1, z1) oranlı koyu panel."""
    x0: float
    y0: float
    x1: float
    y1: float
    z0: float
    z1: float
    tone: str = "body"
    decal: tuple[float, float, float, float] | None = None

    def faces(self) -> list[tuple[int, list[tuple[float, float, float]]]]:
        x0, y0, x1, y1, z0, z1 = self.x0, self.y0, self.x1, self.y1, self.z0, self.z1
        return [
            (0, [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]),
            (1, [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)]),
            (2, [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)]),
        ]


@dataclass
class _Group:
    """Bir istasyon veya engel: kendi içinde arkadan öne sıralı kütleler."""
    rect: tuple[float, float, float, float]          # x0, y0, x1, y1
    boxes: list[_Box] = field(default_factory=list)

    def screen(self) -> tuple[float, float, float, float]:
        pts = [_proj(*p) for b in self.boxes for _, f in b.faces() for p in f]
        us, vs = [p[0] for p in pts], [p[1] for p in pts]
        return min(us), min(vs), max(us), max(vs)


# --------------------------------------------------------------------------- istasyon kütleleri
def _station_boxes(ws: Workstation) -> list[_Box]:
    f = ws.footprint()
    m = min(f.w, f.h) * 0.06
    x, y, w, h = f.x + m, f.y + m, f.w - 2 * m, f.h - 2 * m
    k = 1.25 * min(1.0, max(0.25, min(f.w, f.h) / 3.0))  # küçük ayak izlerinde yükseklik de küçülür

    def box(a: float, b: float, c: float, d: float, z0: float, z1: float, tone: str = "body", **kw) -> _Box:
        return _Box(x + a * w, y + b * h, x + c * w, y + d * h, z0 * k, z1 * k, tone, **kw)

    def legs(a: float, b: float, c: float, d: float, top: float) -> list[_Box]:
        t = 0.05
        return [box(px, py, px + t, py + t * 1.4, 0, top, "dark")
                for px, py in ((a, d - t * 1.4), (c - t, d - t * 1.4), (a, b), (c - t, b))]

    def units(build) -> list[_Box]:
        """Kapasite > 1 ise (en çok 3) yan yana paralel üniteler."""
        n = min(ws.capacity, 3)
        gap = 0.08 if n > 1 else 0.0
        uw = (1 - gap * (n - 1)) / n
        return [b for i in range(n) for b in build(i * (uw + gap), uw)]

    kind = ws.kind
    if kind == StationKind.MACHINE:
        return units(lambda a, uw: [
            box(a, 0.1, a + uw, 1.0, 0, 0.25, "dark"),
            box(a, 0.1, a + uw, 1.0, 0.25, 1.1),
            box(a + 0.04 * uw, 0.3, a + 0.6 * uw, 0.96, 1.1, 2.3, "soft", decal=(0.14, 0.22, 0.86, 0.78)),
            box(a + 0.72 * uw, 0.4, a + 0.9 * uw, 0.7, 1.1, 1.5, "dark"),
            box(a + 0.7 * uw, 0.0, a + 0.92 * uw, 0.1, 0.55, 1.45, "soft", decal=(0.2, 0.45, 0.8, 0.85)),
        ])
    if kind == StationKind.ASSEMBLY:
        return units(lambda a, uw: [
            box(a, 0.88, a + uw, 0.94, 0, 2.0, "soft"),
            *legs(a, 0.12, a + uw, 0.82, 0.85),
            box(a, 0.12, a + uw, 0.82, 0.85, 1.05),
            box(a + 0.12 * uw, 0.48, a + 0.42 * uw, 0.74, 1.05, 1.55, "dark"),
            box(a + 0.55 * uw, 0.28, a + 0.86 * uw, 0.62, 1.05, 1.3, "soft"),
        ])
    if kind == StationKind.QUALITY:
        return [
            *legs(0.05, 0.15, 0.95, 0.85, 0.85),
            box(0.05, 0.15, 0.95, 0.85, 0.85, 1.02),
            box(0.3, 0.66, 0.36, 0.72, 1.02, 1.35, "dark"),
            box(0.14, 0.6, 0.54, 0.66, 1.3, 2.15, "dark", decal=(0.07, 0.1, 0.93, 0.9)),
            box(0.66, 0.35, 0.85, 0.62, 1.02, 1.3, "soft"),
        ]
    if kind == StationKind.PACKAGING:
        return [
            box(0.62, 0.62, 0.95, 0.98, 0, 0.65, "soft"),
            box(0.66, 0.65, 0.92, 0.94, 0.65, 1.2),
            box(0.08, 0.64, 0.46, 0.98, 0, 0.6),
            *legs(0.0, 0.08, 1.0, 0.48, 0.6),
            box(0.0, 0.08, 1.0, 0.48, 0.6, 0.82, "dark"),
            box(0.12, 0.14, 0.32, 0.42, 0.82, 1.3, "soft"),
            box(0.5, 0.16, 0.72, 0.4, 0.82, 1.2, "soft"),
        ]
    if kind == StationKind.RAW_MATERIAL:
        out: list[_Box] = []
        for a, b, height in ((0.02, 0.53, 1.6), (0.53, 0.53, 1.05), (0.02, 0.02, 0.7), (0.53, 0.02, 1.25)):
            out.append(box(a, b, a + 0.45, b + 0.45, 0, 0.18, "dark"))
            z = 0.18
            while z < height - 0.05:                    # üst üste levha/kütük katları
                top = min(z + 0.42, height)
                out.append(box(a + 0.03, b + 0.03, a + 0.42, b + 0.42, z, top - 0.05))
                z = top
        return out
    if kind in (StationKind.SHIPPING, StationKind.WAREHOUSE):
        front = kind == StationKind.WAREHOUSE
        b0 = 0.05 if front else 0.56
        rack = [
            box(0.0, 0.95, 0.04, 1.0, 0, 2.3, "dark"), box(0.96, 0.95, 1.0, 1.0, 0, 2.3, "dark"),
            box(0.08, b0 + 0.04, 0.44, 0.94, 0, 0.75, "soft"), box(0.54, b0 + 0.04, 0.9, 0.94, 0, 0.6, "soft"),
            box(0.0, b0, 1.0, 1.0, 1.0, 1.12),
            box(0.14, b0 + 0.04, 0.4, 0.94, 1.12, 1.75, "soft"), box(0.5, b0 + 0.04, 0.82, 0.94, 1.12, 1.9, "soft"),
            box(0.0, b0, 1.0, 1.0, 2.18, 2.3),
            box(0.0, b0, 0.04, b0 + 0.05, 0, 2.3, "dark"), box(0.96, b0, 1.0, b0 + 0.05, 0, 2.3, "dark"),
        ]
        if front:
            return rack
        return [*rack,
                box(0.06, 0.04, 0.46, 0.42, 0, 0.16, "dark"), box(0.09, 0.07, 0.43, 0.39, 0.16, 0.95),
                box(0.56, 0.04, 0.96, 0.42, 0, 0.16, "dark"), box(0.59, 0.07, 0.93, 0.39, 0.16, 0.65)]
    return [  # OPERATOR_AREA ve ileride eklenecek türler: alçak platform + bank
        box(0.0, 0.0, 1.0, 1.0, 0, 0.14, "soft"),
        box(0.12, 0.62, 0.88, 0.84, 0.14, 0.6),
    ]


def _order(groups: list[_Group]) -> list[int]:
    """Arkadan öne çizim sırası. Yalnız ekranda yatayda kesişen çiftler kısıtlanır (ayrık ayak izlerinde döngüsüz).
    Çakışan (geçersiz) layout'ta merkez derinliğine düşülür."""
    n = len(groups)
    boxes = [g.screen() for g in groups]

    def depth(i: int) -> float:
        x0, y0, x1, y1 = groups[i].rect
        return (y0 + y1) / 2 * _CA - (x0 + x1) / 2 * _SA

    def behind(a: int, b: int) -> bool:
        ax0, ay0, ax1, _ = groups[a].rect
        bx0, _, bx1, by1 = groups[b].rect
        return ay0 >= by1 - 1e-9 or ax1 <= bx0 + 1e-9

    after: list[set[int]] = [set() for _ in range(n)]
    indeg = [0] * n
    for i in range(n):
        for j in range(i + 1, n):
            if boxes[i][2] <= boxes[j][0] or boxes[j][2] <= boxes[i][0]:
                continue
            ij, ji = behind(i, j), behind(j, i)
            first, second = (i, j) if (ij and not ji) or (ij == ji and depth(i) >= depth(j)) else (j, i)
            after[first].add(second)
            indeg[second] += 1
    out: list[int] = []
    left = set(range(n))
    while left:
        ready = [i for i in left if indeg[i] == 0] or list(left)
        i = max(ready, key=depth)
        out.append(i)
        left.remove(i)
        for j in after[i]:
            indeg[j] -= 1
    return out


# --------------------------------------------------------------------------- etiket yerleşimi
Rect4 = tuple[float, float, float, float]


def _overlap(a: Rect4, b: Rect4) -> float:
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _place(anchors: list[Rect4], sizes: list[tuple[float, float]], order: list[int]) -> list[Rect4]:
    """Her istasyon için etiket dikdörtgeni. Etiketler birbiriyle ASLA çakışmaz; başka istasyonu örtmek cezalıdır."""
    placed: dict[int, Rect4] = {}
    for i in order:
        u0, v0, u1, v1 = anchors[i]
        w, h = sizes[i]
        cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
        cands: list[tuple[float, Rect4]] = []
        for level in range(14):
            d = level * (h + 4)
            for bias, x, y in (
                (0, cu - w / 2, v0 - h - 6 - d), (14, cu - w / 2, v1 + 6 + d),
                (24, u1 + 8, cv - h / 2 - d), (24, u0 - w - 8, cv - h / 2 - d),
                (10, cu - w * 0.82, v0 - h - 4 - d), (10, cu - w * 0.18, v0 - h - 4 - d),
                (30, cu - w - 4, v0 - h - 6 - d), (30, cu + 4, v0 - h - 6 - d),
            ):
                cands.append((bias + d * 1.6, (x, y, x + w, y + h)))
        best, best_cost = None, math.inf
        for bias, r in cands:
            if any(_overlap((r[0] - 3, r[1] - 3, r[2] + 3, r[3] + 3), p) for p in placed.values()):
                continue
            cost = bias + sum(_overlap(r, a) for j, a in enumerate(anchors) if j != i) * 0.025
            cost += _overlap(r, anchors[i]) * 0.02
            if cost < best_cost:
                best, best_cost = r, cost
        if best is None:  # 40+ istasyonda bile: mevcut en üst etiketin üstüne
            top = min(p[1] for p in placed.values())
            best = (cu - w / 2, top - h - 4, cu + w / 2, top - 4)
        placed[i] = best
    return [placed[i] for i in range(len(anchors))]


# --------------------------------------------------------------------------- SVG
def _clean(text: str) -> str:
    return "".join(c for c in text if c >= " " and not "\ud800" <= c <= "\udfff" and c not in "\ufffe\uffff")


def _esc(text: str) -> str:
    return html.escape(_clean(text), quote=True)


def isometric_svg(layout: Layout, bottleneck_id: str | None = None) -> str:
    """Layout'un izometrik SVG'si. Darboğaz yalnız `bottleneck_id` layout'taki bir istasyonsa işaretlenir.

    Geniş ekranda istasyon adları, dar ekranda (<= 640 px) layout sırasındaki numaralar görünür
    (ad-numara listesi için bkz. `station_legend`).
    """
    fac = layout.facility
    stations = layout.workstations
    bn = bottleneck_id if any(s.id == bottleneck_id for s in stations) else None

    corners = [_proj(x, y, 0) for x in (0.0, fac.width) for y in (0.0, fac.height)]
    span_u = max(p[0] for p in corners) - min(p[0] for p in corners)
    span_v = max(p[1] for p in corners) - min(p[1] for p in corners) + 3.0 * _CE
    s = min(_CANVAS_W / span_u, _CANVAS_H / span_v)
    xs: list[float] = []
    ys: list[float] = []

    def pt(x: float, y: float, z: float = 0.0) -> str:
        u, v = _proj(x, y, z)
        xs.append(u * s)
        ys.append(v * s)
        return f"{u * s:.1f},{v * s:.1f}"

    def poly(points, fill: str, extra: str = "") -> str:
        return f'<polygon points="{" ".join(pt(*p) for p in points)}" fill="{fill}"{extra}/>'

    def flat(x0: float, y0: float, x1: float, y1: float, fill: str, extra: str = "") -> str:
        return poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], fill, extra)

    out: list[str] = []
    # zemin plakası (beyaz üzerinde yüzen ince döşeme)
    t = -min(fac.width, fac.height) * 0.028
    W, H = fac.width, fac.height
    out.append(poly([(0, 0, t), (W, 0, t), (W, 0, 0), (0, 0, 0)], _FLOOR_FRONT))
    out.append(poly([(W, 0, t), (W, H, t), (W, H, 0), (W, 0, 0)], _FLOOR_SIDE))
    out.append(flat(0, 0, W, H, _FLOOR))

    def cx(v: float) -> float:
        return min(max(v, 0.0), W)

    def cy(v: float) -> float:
        return min(max(v, 0.0), H)

    out.append('<g class="ff-corridors">')
    for c in layout.corridors:
        half = c.width / 2
        for i, (a, b) in enumerate(zip(c.points, c.points[1:], strict=False)):
            dx, dy = b.x - a.x, b.y - a.y
            ln = math.hypot(dx, dy)
            if ln == 0:
                continue
            dx, dy = dx / ln, dy / ln
            e0 = half if i > 0 else 0.0                       # yalnız iç dirseklerde uzat
            e1 = half if i < len(c.points) - 2 else 0.0
            ax, ay, bx, by = a.x - dx * e0, a.y - dy * e0, b.x + dx * e1, b.y + dy * e1
            nx, ny = -dy * half, dx * half
            out.append(poly([(cx(px), cy(py)) for px, py in
                             ((ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny))],
                            _CORRIDOR))
    out.append("</g>")

    groups: list[_Group] = []
    keys: list[str | None] = []
    for ws in stations:
        f = ws.footprint()
        is_bn = ws.id == bn
        out.append(flat(f.x, f.y, f.x + f.w, f.y + f.h, _PAD_BN if is_bn else _PAD,
                        f' stroke="{_B}" stroke-width="1.5"' if is_bn else ""))
        groups.append(_Group((f.x, f.y, f.x + f.w, f.y + f.h), _station_boxes(ws)))
        keys.append(ws.id)
    for ob in layout.obstacles:
        r = ob.rect
        if ob.kind == "restricted":
            out.append(flat(r.x, r.y, r.x + r.w, r.y + r.h, _PAD, f' stroke="{_F}" stroke-dasharray="6 5"'))
            continue
        if ob.kind == "column":   # taban ayak izi kadar, gövde ortada daha ince
            ix, iy = r.w * 0.2, r.h * 0.2
            solid = [_Box(r.x, r.y, r.x + r.w, r.y + r.h, 0, 0.25, "dark"),
                     _Box(r.x + ix, r.y + iy, r.x + r.w - ix, r.y + r.h - iy, 0.25, 3.2, "post")]
        else:
            solid = [_Box(r.x, r.y, r.x + r.w, r.y + r.h, 0, 1.2, "body")]
        groups.append(_Group((r.x, r.y, r.x + r.w, r.y + r.h), solid))
        keys.append(None)

    for i in _order(groups):
        sid = keys[i]
        tones = _TONES_BN if sid is not None and sid == bn else _TONES
        cls = "ff-obstacle" if sid is None else ("ff-station ff-bottleneck" if sid == bn else "ff-station")
        out.append(f'<g class="{cls}">')
        for box in groups[i].boxes:
            colors = tones[box.tone]
            for face, pts in box.faces():
                # aynı renkte ince kontur: komşu yüzler arasındaki kıl çizgisi boşlukları kapanır
                out.append(poly(pts, colors[face], f' stroke="{colors[face]}" stroke-width="0.6"'))
            if box.decal:
                a, z0, b, z1 = box.decal
                wd, ht = box.x1 - box.x0, box.z1 - box.z0
                out.append(poly([(box.x0 + a * wd, box.y0, box.z0 + z0 * ht), (box.x0 + b * wd, box.y0, box.z0 + z0 * ht),
                                 (box.x0 + b * wd, box.y0, box.z0 + z1 * ht), (box.x0 + a * wd, box.y0, box.z0 + z1 * ht)],
                                _mix(_B, _C, 0.5) if tones is _TONES_BN else _mix(_F, _C, 0.55)))
        out.append("</g>")

    n = len(stations)
    anchors: list[Rect4] = []
    for g in groups[:n]:
        u0, v0, u1, v1 = g.screen()
        anchors.append((u0 * s, v0 * s, u1 * s, v1 * s))
    # darboğaz önce, sonra arkadan öne
    prio = sorted(range(n), key=lambda i: (stations[i].id != bn, anchors[i][1]))

    fs = 17.0 if n <= 14 else 13.0
    texts = []
    for ws in stations:
        name = _clean(ws.name)
        short = name if len(name) <= _MAX_NAME else name[: _MAX_NAME - 1] + "…"
        texts.append(f"Darboğaz: {short}" if ws.id == bn else short)
    sizes = [(len(tx) * fs * 0.56 + fs, fs * 1.7) for tx in texts]

    def labels(cls: str, rects: list[Rect4], shown: list[str], size: float, round_: bool) -> str:
        parts = [f'<g class="{cls}">']
        for i, (r, tx) in enumerate(zip(rects, shown, strict=True)):
            ws = stations[i]
            is_bn = ws.id == bn
            u0, v0, u1, v1 = anchors[i]
            mu, mv = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
            top = ((u0 + u1) / 2, v0 + (v1 - v0) * 0.12)
            gap = math.hypot(max(u0 - mu, 0, mu - u1), max(v0 - mv, 0, mv - v1))
            if gap > size * 1.8:
                parts.append(f'<line x1="{mu:.1f}" y1="{mv:.1f}" x2="{top[0]:.1f}" y2="{top[1]:.1f}" '
                             f'stroke="{_B if is_bn else _F}" stroke-width="1"/>')
            rx = (r[3] - r[1]) / 2 if round_ else theme.RADIUS_PX
            if is_bn or round_:
                parts.append(f'<rect x="{r[0]:.1f}" y="{r[1]:.1f}" width="{r[2] - r[0]:.1f}" height="{r[3] - r[1]:.1f}" '
                             f'rx="{rx:.1f}" fill="{_B if is_bn else _W}"/>')
            halo = "" if is_bn or round_ else f' stroke="{_W}" stroke-width="5" stroke-linejoin="round" paint-order="stroke"'
            parts.append(f'<text x="{mu:.1f}" y="{mv + size * 0.35:.1f}" font-size="{size:g}" text-anchor="middle" '
                         f'font-weight="{500 if is_bn else 400}" fill="{_W if is_bn else _C}"{halo}>{_esc(tx)}'
                         f'<title>{_esc(ws.name)}</title></text>')
            xs.extend((r[0], r[2]))
            ys.extend((r[1], r[3]))
        parts.append("</g>")
        return "".join(parts)

    wide = labels("ff-names", _place(anchors, sizes, prio), texts, fs, False) if n else ""
    d = 52.0 if n <= 14 else 36.0
    numbers = [str(i + 1) for i in range(n)]
    narrow = labels("ff-numbers", _place(anchors, [(d, d)] * n, prio), numbers, d * 0.64, True) if n else ""

    pad = 6.0
    vb = (min(xs) - pad, min(ys) - pad, max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad)
    aria = f"{fac.name}, izometrik yerleşim görünümü: {W:g} × {H:g} m, {n} istasyon"
    if bn:
        aria += f", darboğaz {layout.station(bn).name}"
    font = theme.FONT.replace('"', "'")
    css = (f".ff-iso text{{font-family:{font}}}.ff-iso .ff-numbers{{display:none}}"
           "@media (max-width:640px){.ff-iso .ff-names{display:none}.ff-iso .ff-numbers{display:inline}}")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" class="ff-iso" viewBox="{vb[0]:.1f} {vb[1]:.1f} {vb[2]:.1f} {vb[3]:.1f}" '
            f'width="100%" preserveAspectRatio="xMidYMid meet" style="display:block;width:100%;height:auto;max-height:max(280px,calc(100vh - 460px))" '
            f'role="img" aria-label="{_esc(aria)}"><style>{css}</style>{"".join(out)}{wide}{narrow}</svg>')


def station_legend(layout: Layout) -> str:
    """Dar ekranda numaraların karşılığı (düz HTML; adlar kaçışlı)."""
    return " · ".join(f"{i} {_esc(w.name)}" for i, w in enumerate(layout.workstations, 1))


# --------------------------------------------------------------------------- durum cümlesi
def bottleneck_id(sim: SimResult | None) -> str | None:
    return analyze_bottlenecks(sim)["bottleneck_station_id"] if sim is not None else None


def status_sentence(layout: Layout, sim: SimResult | None) -> str:
    """Kahramanın altındaki tek satır. Yalnız hesaplanmış simülasyon verisinden; sim yoksa ne yapılacağını söyler."""
    if sim is None:
        return "Henüz simülasyon yok. Darboğazı görmek için Run Simulation çalıştırın."
    bid = bottleneck_id(sim)
    if bid is None:
        return "Simülasyonda belirgin bir darboğaz yok."
    name = next((w.name for w in layout.workstations if w.id == bid), bid)
    st = next(s for s in sim.stations if s.station_id == bid)
    down = f", arızada %{st.down_share * 100:.0f}" if st.down_share else ""
    # "N. saatten sonra tam dolu": yalnız olay logu tek replikasyonu ve ısınmasız pencereyi temsil ediyorsa.
    if sim.events and sim.config.replications == 1 and sim.config.warmup_s == 0:
        grid = station_time_utilization(sim, layout, 3600.0)
        if bid in grid.station_ids:
            row = grid.values[grid.station_ids.index(bid)]
            start = len(row)
            while start and row[start - 1] is not None and row[start - 1] >= _FULL:
                start -= 1
            if len(row) - start >= 2:
                when = "baştan sona" if start == 0 else f"{start}. saatten sonra"
                return f"Darboğaz {name}, {when} tam dolu.{_saturated_pools(sim)}"
    return f"Darboğaz {name}, kullanım %{st.utilization * 100:.0f}{down}.{_saturated_pools(sim)}"


def _saturated_pools(sim: SimResult) -> str:
    """Doygun operatör/araç havuzu asıl kısıt olabilir: istasyon darboğazının yanında söylenir."""
    return "".join(f" {VEHICLE[r.vehicle]} doluluğu %{r.utilization * 100:.0f}." for r in sim.resources
                   if r.utilization >= SATURATED_UTIL)
