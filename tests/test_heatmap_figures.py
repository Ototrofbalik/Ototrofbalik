"""Isı haritası figür testleri: elle kurulmuş TimeGrid / FromToMatrix ile (hesap fonksiyonlarından bağımsız)."""
from __future__ import annotations

import os
import re

import pytest

from backend import theme
from backend.analytics import heatmap_figures as hf
from backend.analytics.heatmap_figures import from_to_figure, time_grid_compare_figure, time_grid_figure
from backend.analytics.heatmaps import FromToMatrix, TimeGrid

NAMES = ["Kesim", "Büküm", "Kaynak", "Boya", "Montaj", "Test", "Paketleme"]


def make_grid(metric="utilization", n_st=7, n_bins=8, last=None, **kw) -> TimeGrid:
    edges = [3600.0 * j for j in range(n_bins + 1)]
    if last is not None:
        edges[-1] = edges[-2] + last
    vals = [[round(((i * 7 + j * 3) % 10) / 10 + 0.05, 2) for j in range(n_bins)] for i in range(n_st)]
    if metric != "utilization":
        vals = [[v * 6 for v in r] for r in vals]
    return TimeGrid(metric=metric, unit="oran (0–1)" if metric == "utilization" else "adet", layout_id="L",
                    station_ids=[f"S{i}" for i in range(n_st)], station_names=NAMES[:n_st],
                    bin_edges_s=edges, values=vals, **kw)


def make_ft(mode="network", n=7) -> FromToMatrix:
    mv = [[0.0] * n for _ in range(n)]
    dist: list[list[float | None]] = [[None] * n for _ in range(n)]
    for i in range(n - 1):
        mv[i][i + 1] = 12.5 + i * 3
        dist[i][i + 1] = 18.0 + i * 4.5
    mv[5][2] = 4.0
    dist[5][2] = 40.0
    mt = [[(mv[i][j] * dist[i][j]) if dist[i][j] else 0.0 for j in range(n)] for i in range(n)]
    return FromToMatrix(layout_id="L", mode=mode, station_ids=[f"S{i}" for i in range(n)], station_names=NAMES[:n],
                        moves_per_hour=mv, distance_m=dist, metres_per_hour=mt,
                        total_metres_per_hour=sum(map(sum, mt)))


def _hm(fig, k=0):
    return [t for t in fig.data if t.type == "heatmap"][k]


def _plain(cell: str) -> str:
    """Hücre yazısı kontrast rengi için <span> içindedir; görünen metni döndürür."""
    return re.sub(r"<[^>]+>", "", cell)


def _texts(fig):
    return " ".join(str(a.text) for a in fig.layout.annotations) + " " + str(fig.layout.title.text)


def test_util_exact_values_and_scale():
    g = make_grid()
    fig = time_grid_figure(g)
    h = _hm(fig)
    assert [list(r) for r in h.z] == g.values
    assert (h.zmin, h.zmax) == (0.0, 1.0)
    assert _plain(h.text[0][0]) == f"%{round(g.values[0][0] * 100)}"
    assert h.customdata[0][0][2] == f"%{g.values[0][0] * 100:.1f}"      # yüzdenin yanına "oran (0–1)" yazılmaz
    assert list(h.x) == list(range(8)) and fig.layout.xaxis.ticktext[0] == "00:00–01:00"
    assert list(fig.layout.yaxis.ticktext) == NAMES
    assert fig.layout.yaxis.range[0] > fig.layout.yaxis.range[1]  # ilk istasyon üstte


def test_queue_scale_and_text():
    g = make_grid("avg_queue")
    h = _hm(time_grid_figure(g))
    assert h.zmin == 0 and h.zmax == max(v for r in g.values for v in r)
    assert _plain(h.text[1][1]) == f"{g.values[1][1]:.1f}"
    gm = make_grid("max_queue")
    assert _plain(_hm(time_grid_figure(gm)).text[1][1]) == str(round(gm.values[1][1]))
    assert _hm(time_grid_figure(g, zmax=99.0)).zmax == 99.0


def test_warmup_truncated_notes_visible():
    g = make_grid(warmup_s=7200.0, truncated=True, notes=["Kuyruk tanımı: X→Y"])
    fig = time_grid_figure(g)
    assert len(fig.layout.shapes) == 2  # bitişi <= warmup olan 2 dilim
    t = _texts(fig)
    assert "ısınma" in t and "UYARI" in t and "Kuyruk tanımı" in t
    clean = time_grid_figure(make_grid())
    assert len(clean.layout.shapes) == 0 and "UYARI" not in _texts(clean)


def test_short_last_bin_label():
    g = make_grid(n_bins=3, last=1800.0)
    assert list(time_grid_figure(g).layout.xaxis.ticktext)[-1] == "02:00–02:30"


def test_degenerate_grids():
    one = make_grid(n_st=1, n_bins=1)
    assert len(_hm(time_grid_figure(one)).z) == 1
    empty = TimeGrid(metric="utilization", unit="oran (0–1)", layout_id="L", station_ids=[], station_names=[],
                     bin_edges_s=[0.0], values=[])
    assert "veri yok" in _texts(time_grid_figure(empty)).lower()
    assert time_grid_compare_figure(empty, empty) is not None


def test_compare_common_scale_and_union_rows():
    a = make_grid("avg_queue", n_st=3)
    b = make_grid("avg_queue", n_st=5)
    b = b.model_copy(update={"values": [[v * 2 for v in r] for r in b.values]})
    fig = time_grid_compare_figure(a, b)
    h0, h1 = _hm(fig, 0), _hm(fig, 1)
    gmax = max(v for r in b.values for v in r)
    assert (h0.zmin, h0.zmax) == (h1.zmin, h1.zmax) == (0.0, gmax)
    assert len(h0.z) == len(h1.z) == 5
    assert all(v is None for v in h0.z[4])  # before'da olmayan istasyon boş
    assert [list(r) for r in h1.z] == b.values
    assert sum(1 for t in fig.data if t.showscale) == 1
    assert [x.text for x in fig.layout.annotations[:2]] == ["Önce", "Sonra"]
    u = time_grid_compare_figure(make_grid(), make_grid())
    assert (_hm(u, 0).zmax, _hm(u, 1).zmax) == (1.0, 1.0)


def test_compare_truncated_warning():
    fig = time_grid_compare_figure(make_grid(truncated=True), make_grid())
    assert "UYARI" in _texts(fig)


@pytest.mark.parametrize("value", ["moves", "metres", "distance"])
def test_from_to_values_and_blanks(value):
    m = make_ft()
    fig = from_to_figure(m, value)
    h = _hm(fig)
    src = {"moves": m.moves_per_hour, "metres": m.metres_per_hour, "distance": m.distance_m}[value]
    for i in range(7):
        for j in range(7):
            s = src[i][j]
            if s in (None, 0):
                assert h.z[i][j] is None and h.text[i][j] == ""
            else:
                assert h.z[i][j] == s and h.text[i][j] != ""
    assert fig.layout.xaxis.title.text == "Hedef" and fig.layout.yaxis.title.text == "Kaynak"
    assert fig.layout.yaxis.range[0] > fig.layout.yaxis.range[1]
    assert f"{m.total_metres_per_hour:.1f}" in _texts(fig)
    assert "yaklaşık" not in _texts(fig)


def test_from_to_non_network_warning_and_edge_cases():
    assert "yaklaşık" in _texts(from_to_figure(make_ft("manhattan")))
    with pytest.raises(ValueError):
        from_to_figure(make_ft(), "bogus")
    one = FromToMatrix(layout_id="L", mode="network", station_ids=["S0"], station_names=["A"], moves_per_hour=[[0.0]],
                       distance_m=[[None]], metres_per_hour=[[0.0]], total_metres_per_hour=0.0)
    assert _hm(from_to_figure(one)).z[0][0] is None
    none = one.model_copy(update={"station_ids": [], "station_names": [], "moves_per_hour": []})
    assert from_to_figure(none) is not None


def test_png_export(tmp_path):
    pytest.importorskip("kaleido")
    out = os.environ.get("HEATMAP_PNG_DIR") or str(tmp_path)
    os.makedirs(out, exist_ok=True)
    figs = {
        "util": time_grid_figure(make_grid(warmup_s=3600.0, notes=["Kullanım = işlem meşguliyeti / (kapasite × dilim)."])),
        "queue_trunc": time_grid_figure(make_grid("avg_queue", last=1800.0, truncated=True)),
        "compare": time_grid_compare_figure(make_grid("avg_queue", n_st=6), make_grid("avg_queue")),
        "ft_moves": from_to_figure(make_ft()),
        "ft_dist": from_to_figure(make_ft("euclidean"), "distance"),
    }
    for name, f in figs.items():
        p = os.path.join(out, f"{name}.png")
        f.write_image(p, width=1200, height=700, scale=2)
        assert os.path.getsize(p) > 5000


def test_compare_stacked_shared_axis_and_short_titles():
    long = "Alternatif 2: Yerel arama — kullanıcı ağırlıkları w(mesafe=1, yürüyüş=0.5, yakınlık=0.2, alan=0)"
    fig = time_grid_compare_figure(make_grid(), make_grid(), ("Mevcut", long))
    assert fig.layout.yaxis.domain[0] > fig.layout.yaxis2.domain[1]   # alt alta
    assert list(fig.layout.xaxis.domain) == list(fig.layout.xaxis2.domain)
    assert list(fig.layout.xaxis2.ticktext)[0] == "00:00–01:00"
    assert list(fig.layout.yaxis2.ticktext) == NAMES
    assert [a.text for a in fig.layout.annotations[:2]] == ["Mevcut", "Alternatif 2: Yerel arama"]
    assert "ağırlıkları" not in fig.layout.title.text
    assert fig.layout.height > time_grid_figure(make_grid()).layout.height


def test_footnotes_are_wrapped_for_narrow_widths():
    g = make_grid(notes=["Çok uzun bir açıklama notu. " * 20])
    for fig in (time_grid_figure(g), time_grid_compare_figure(g, g), from_to_figure(make_ft())):
        note = next(a for a in fig.layout.annotations if a.yref == "paper" and a.yshift)
        assert max(len(line) for line in note.text.split("<br>")) <= 100
        assert -note.yshift + 15 * (note.text.count("<br>") + 1) <= fig.layout.margin.b


def _wcag(a: str, b: str) -> float:
    def lum(c):
        v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, bl = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v)
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("scale", [hf._UTIL_SCALE, hf._QUEUE_SCALE, hf._FT_SCALE])
def test_cell_text_contrast_over_whole_scale(scale):
    for k in range(1001):
        bg = "#" + "".join(f"{round(c):02X}" for c in hf._scale_color(scale, k / 1000))
        fg = hf._text_color(scale, k / 1000)
        assert fg in (theme.WHITE, theme.CARBON)
        assert _wcag(fg, bg) >= 4.5, (k / 1000, fg, bg)


def test_scales_keep_theme_anchors():
    for derived, base in ((hf._UTIL_SCALE, theme.SEQ_BLUE), (hf._QUEUE_SCALE, theme.SEQ_GRAY)):
        assert all(list(stop) in derived for stop in base)


def test_cell_text_color_is_applied():
    h = _hm(time_grid_figure(make_grid()))
    for zrow, trow in zip(h.z, h.text, strict=True):
        for v, t in zip(zrow, trow, strict=True):
            assert t.startswith(f"<span style='fill:{hf._text_color(hf._UTIL_SCALE, v)}'>")
