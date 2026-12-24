"""İzometrik kahraman SVG'si ve durum cümlesi: yalnız layout/simülasyon verisinden üretilir."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import pytest

from backend import services
from backend.database.session import configure_database
from backend.demo.demo_factory import build_demo_layout, build_demo_project
from backend.schemas import Facility, Layout, StationKind, Workstation
from frontend import hero

NS = "{http://www.w3.org/2000/svg}"


def _parse(svg: str) -> ET.Element:
    return ET.fromstring(svg)


def _names(root: ET.Element) -> list[str]:
    group = next(g for g in root.iter(f"{NS}g") if g.get("class") == "ff-names")
    return [t.text for t in group.iter(f"{NS}text")]


def _grid_layout(n: int) -> Layout:
    kinds = list(StationKind)
    return Layout(id="g", name="g", facility=Facility(width=60, height=40), corridors=[], workstations=[
        Workstation(id=f"s{i}", name=f"İstasyon {i}", kind=kinds[i % len(kinds)], x=1 + (i % 8) * 7.0,
                    y=1 + (i // 8) * 7.0, width=4, length=3) for i in range(n)])


def _label_rects(root: ET.Element) -> list[tuple[float, float, float, float]]:
    """Etiket metin kutuları (yerleştiricinin kullandığı tahmini genişlikle)."""
    group = next(g for g in root.iter(f"{NS}g") if g.get("class") == "ff-names")
    out = []
    for t in group.iter(f"{NS}text"):
        fs, x, y = float(t.get("font-size")), float(t.get("x")), float(t.get("y"))
        half = len(t.text) * fs * 0.5 / 2
        out.append((x - half, y - fs * 0.8, x + half, y + fs * 0.2))
    return out


def test_valid_svg_with_every_station_name_and_accessible_label():
    layout = build_demo_layout()
    root = _parse(hero.isometric_svg(layout))
    assert root.tag == f"{NS}svg" and root.get("role") == "img" and root.get("width") == "100%"
    assert "7 istasyon" in root.get("aria-label")
    assert sorted(_names(root)) == sorted(w.name for w in layout.workstations)


@pytest.mark.parametrize("kind", list(StationKind))
def test_every_station_kind_draws(kind):
    base = build_demo_layout()
    ws = base.workstations[0].model_copy(update={"kind": kind, "capacity": 5})
    root = _parse(hero.isometric_svg(base.model_copy(update={"workstations": [ws]})))
    group = next(g for g in root.iter(f"{NS}g") if g.get("class") == "ff-station")
    assert len(list(group.iter(f"{NS}polygon"))) >= 6


def test_user_text_is_escaped():
    layout = build_demo_layout()
    evil = '<script>alert(1)</script>"&\x00'
    ws = layout.workstations[0].model_copy(update={"name": evil})
    layout = layout.model_copy(update={
        "workstations": [ws, *layout.workstations[1:]],
        "facility": layout.facility.model_copy(update={"name": '"><img src=x onerror=alert(1)>'})})
    svg = hero.isometric_svg(layout, ws.id)
    _parse(svg)
    assert "<script" not in svg and "<img" not in svg
    assert "<script" not in hero.station_legend(layout)


def test_bottleneck_marked_only_when_given():
    layout = build_demo_layout()
    for bid in (None, "yok-boyle-istasyon"):
        svg = hero.isometric_svg(layout, bid)
        assert "Darboğaz" not in svg and "ff-bottleneck" not in svg
    svg = hero.isometric_svg(layout, "drill")
    assert "Darboğaz: Drilling" in _names(_parse(svg))
    assert svg.count("ff-bottleneck") == 1
    assert "#B3261E" not in svg.upper()      # kahramanda kırmızı alarm yok


@pytest.mark.parametrize("n", [1, 40])
def test_one_and_forty_stations_labels_do_not_overlap(n):
    root = _parse(hero.isometric_svg(_grid_layout(n), "s0"))
    assert len(_names(root)) == n
    rects = _label_rects(root)
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
    x0, y0, w, h = map(float, root.get("viewBox").split())
    assert all(x0 <= r[0] and r[2] <= x0 + w and y0 <= r[1] and r[3] <= y0 + h for r in rects)


def test_no_external_resources_gradients_or_filters():
    svg = hero.isometric_svg(build_demo_layout(), "drill")
    body = svg.replace('xmlns="http://www.w3.org/2000/svg"', "")
    assert not re.search(r"http|url\(|href|@import|gradient|<filter|filter=|shadow|<image", body, re.I)


def test_geometry_comes_from_layout():
    layout = build_demo_layout()
    base = hero.isometric_svg(layout)
    assert base == hero.isometric_svg(layout)          # saf/deterministik
    moved = [w.model_copy(update={"x": w.x + 2}) if w.id == "drill" else w for w in layout.workstations]
    assert hero.isometric_svg(layout.model_copy(update={"workstations": moved})) != base
    bare = layout.model_copy(update={"corridors": [], "obstacles": []})
    svg = hero.isometric_svg(bare)
    assert "ff-obstacle" in base and "ff-obstacle" not in svg
    assert len(svg) < len(base)


def test_status_sentence_uses_only_simulation_data():
    configure_database("sqlite:///:memory:")
    layout = build_demo_project().layout
    assert hero.status_sentence(layout, None).startswith("Henüz simülasyon yok")
    assert hero.bottleneck_id(None) is None
    project = services.ensure_demo_project()
    _, sim = services.run_simulation_for(project.id, None)
    assert hero.bottleneck_id(sim) == "drill"
    # operatör havuzu da doygunsa (>= %85) söylenir; doygun olmayan forklift söylenmez
    ops = next(r.utilization for r in sim.resources if r.vehicle.value == "operator")
    assert ops >= 0.85 > next(r.utilization for r in sim.resources if r.vehicle.value == "forklift")
    tail = f" Operatör doluluğu %{ops * 100:.0f}."
    assert hero.status_sentence(project.layout, sim) == "Darboğaz Drilling, 2. saatten sonra tam dolu." + tail
    # ısınma/çoklu replikasyonda saat iddiası yapılmaz: genel kullanım oranı yazılır
    multi = sim.model_copy(update={"config": sim.config.model_copy(update={"replications": 3})})
    util = next(s.utilization for s in sim.stations if s.station_id == "drill")
    assert hero.status_sentence(project.layout, multi) == f"Darboğaz Drilling, kullanım %{util * 100:.0f}." + tail
    relaxed = sim.model_copy(update={"resources": [r.model_copy(update={"utilization": 0.5}) for r in sim.resources]})
    assert hero.status_sentence(project.layout, relaxed) == "Darboğaz Drilling, 2. saatten sonra tam dolu."
