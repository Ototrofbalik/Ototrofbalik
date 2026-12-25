"""Arızalı koşunun zaman görünümleri: saatlik ısı haritaları ve dijital ikiz. Çalışma ve arıza süresi karışmaz, sayılar motorla aynıdır."""
from __future__ import annotations

from collections import defaultdict

import pytest

from backend.analytics.heatmap_figures import time_grid_figure
from backend.analytics.heatmaps import station_time_down, station_time_queue, station_time_utilization
from backend.demo.demo_factory import build_demo_project
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import EventType, MachineFailure, ResourceConfig
from backend.simulation import engine
from backend.twin import build as twin_build
from backend.twin import build_twin_data
from backend.twin.render import render_twin_html
from backend.twin.schema import SEG_DOWN, SEG_PROCESS, SEG_RESUME, VSEG_WORK
from tests.test_empty_travel import FK, OP, line, sim, ws
from tests.test_heatmaps import _weighted
from tests.test_twin_browser import _run, need_browser  # noqa: F401

ET = EventType
HOUR = 3600.0
OFTEN = MachineFailure(mtbf_s=HOUR, mttr_s=900)


@pytest.fixture
def plan(monkeypatch):
    fixed: dict[tuple[int, int], list[tuple[float, float]]] = {}
    monkeypatch.setattr(engine, "_draw_failures", lambda key, u, work_s, f: fixed.get((key[3], key[4]), []))
    return fixed


def twin(p, r, **kw):
    return build_twin_data(p.layout, compute_routes(p.layout, derive_flow_edges(p)), r, products=p.products, **kw)


@pytest.fixture(scope="module", params=[0.0, 2 * HOUR], ids=["isinmasiz", "2 saat isinma"])
def broken(request):
    p = build_demo_project()
    p.sim_config.failures = {"cut": OFTEN, "drill": OFTEN, "asm": OFTEN}
    p.sim_config.warmup_s = request.param
    r = sim(p)
    assert sum(s.failures for s in r.stations) > 5
    return p, r


# ------------------------------------------------------------------ ısı haritaları
def test_hourly_maps_split_work_and_repair_by_hand(plan):
    """İşlem 100 s; ilk parti 40 s çalışınca bozulur (40-70 tamir), 130'da biter. 50 saniyelik dilimler."""
    plan[1, 0] = [(40, 30)]
    p = line([ws("A", 5, 100)], [("A", FK)], duration_s=200, failures={"A": OFTEN})
    r = sim(p)
    util, down = station_time_utilization(r, p.layout, 50), station_time_down(r, p.layout, 50)
    assert util.values == [pytest.approx([0.8, 0.6, 0.6, 0])] and down.values == [pytest.approx([0.2, 0.4, 0, 0])]
    assert (down.metric, down.unit) == ("down", "oran (0–1)") and "arıza" in " ".join(down.notes).lower()
    assert "arızada" in util.notes[0]                                    # tanım artık arızayı dışarıda bıraktığını söyler


def test_queue_map_keeps_waiting_parts_during_a_repair(plan):
    """Makine 100-600 arası bozuk; 360. saniyede gelen ikinci parti tamirin bitmesini kuyrukta bekler."""
    plan[1, 0] = [(100, 500)]
    p = line([ws("A", 5, 200)], [("A", FK)], rate=10, duration_s=1000, failures={"A": OFTEN})
    r = sim(p)
    assert station_time_queue(r, p.layout, 1000).values[0][0] == pytest.approx((700 - 360) / 1000 + (900 - 720) / 1000)


@pytest.mark.parametrize("bin_s", [1800.0, HOUR, 2 * HOUR])              # ısınma dilim sınırına denk gelir
def test_hourly_maps_match_the_station_statistics(broken, bin_s):
    p, r = broken
    w0 = r.config.warmup_s
    stats = {s.station_id: s for s in r.stations}
    util, down = station_time_utilization(r, p.layout, bin_s), station_time_down(r, p.layout, bin_s)
    working = dict(zip(util.station_ids, util.values, strict=True))
    for sid, row in working.items():
        assert _weighted(row, util, w0) == pytest.approx(stats[sid].utilization, abs=1e-9), sid
    assert down.station_ids == [w.id for w in p.layout.workstations if w.id in r.config.failures]        # diğerleri bilinmez, 0 yazılmaz
    for sid, row in zip(down.station_ids, down.values, strict=True):
        assert _weighted(row, down, w0) == pytest.approx(stats[sid].down_share, abs=1e-9), sid
        assert all(u + d <= 1 + 1e-9 for u, d in zip(working[sid], row, strict=True))


def test_down_map_reads_as_percent():
    p = build_demo_project()
    p.sim_config.failures = {"drill": OFTEN}
    g = station_time_down(sim(p), p.layout)
    fig = time_grid_figure(g, "Saatlik arıza")
    h = fig.data[0]
    i = g.station_ids.index("drill")
    j = max(range(len(g.values[i])), key=lambda k: g.values[i][k])
    assert (h.zmin, h.zmax) == (0, 1) and f"%{round(g.values[i][j] * 100)}" in h.text[i][j]
    assert h.customdata[i][j][2] == f"%{g.values[i][j] * 100:.1f}" and "Arızada geçen süre" in h.hovertemplate
    assert "oran" not in h.colorbar.title.text


# ------------------------------------------------------------------ dijital ikiz
def _chain(d, entity: str) -> list[tuple[int, float, float]]:
    e = d.entities.id.index(entity)
    s = d.segs
    return [(s.kind[i], s.t0[i], s.t1[i]) for i in range(len(s.kind)) if s.ent[i] == e and s.t1[i] > s.t0[i]]


def test_twin_shows_repair_and_waiting_for_the_operator_by_hand(plan):
    """Tek operatör A ve B'ye bakar. A 0-40 çalışır, 40-70 bozuktur; operatör bu arada B'nin partisine gider ve
    B bitene kadar dönemez: A'daki parti tamirden sonra operatörü bekler."""
    plan[1, 0] = [(40, 30)]
    p = line([ws("A", 5, 100, requires_operator=True), ws("B", 35, 200, requires_operator=True)], [("A", FK)],
             resources=[ResourceConfig(vehicle=OP, count=1, speed_mps=1.0)], duration_s=900, empty_travel=False,
             failures={"A": OFTEN})
    second = p.products[0].model_copy(update={"id": "q", "name": "q", "route": [
        p.products[0].route[0].model_copy(update={"station_id": "B"})]})
    p = p.model_copy(update={"products": [p.products[0], second]})
    r = sim(p)
    d = twin(p, r)
    assert _chain(d, "p-00001") == [(SEG_PROCESS, 0, 40), (SEG_DOWN, 40, 70), (SEG_RESUME, 70, 240), (SEG_PROCESS, 240, 300)]
    work = [(d.vsegs.t0[i], d.vsegs.t1[i], d.scene.stations[d.vsegs.ref[i]].id)
            for i in range(len(d.vsegs.kind)) if d.vsegs.kind[i] == VSEG_WORK]
    assert work == [(0, 40, "A"), (40, 240, "B"), (240, 300, "A")]           # operatör tamir boyunca A'da görünmez
    assert d.series["down_A"] == [[0, 40, 70], [0, 1, 0]] and d.meta.failures is True
    assert all(c.ok for c in d.consistency.values()), d.consistency


def test_twin_agrees_with_the_simulation(broken, monkeypatch):
    monkeypatch.setattr(twin_build, "ROUND", 9)
    p, r = broken
    d = twin(p, r)
    bad = {k: v for k, v in d.consistency.items() if v.ok is not True}
    assert not bad, bad
    stats = {s.station_id: s for s in r.stations}
    assert {k for k in d.consistency if k.startswith("down_")} == {"down_cut", "down_drill", "down_asm"}
    assert all(d.consistency[f"down_{i}"].sim == stats[i].down_share for i in ("cut", "drill", "asm"))
    s = d.segs
    down = sorted((d.entities.id[s.ent[i]], s.t0[i], s.t1[i]) for i in range(len(s.kind)) if s.kind[i] == SEG_DOWN)
    failed, pairs = {}, []
    for e in r.events:
        if e.type == ET.MACHINE_FAILED:
            failed[e.entity_id] = e.t
        elif e.type == ET.MACHINE_REPAIRED:
            pairs.append((e.entity_id, failed.pop(e.entity_id), e.t))
    pairs += [(k, t, r.config.duration_s) for k, t in failed.items()]
    assert [x[0] for x in down] == [x[0] for x in sorted(pairs)]
    assert [x[1:] for x in down] == [pytest.approx(x[1:]) for x in sorted(pairs)]


def test_twin_chains_have_no_gap_and_operators_never_overlap(broken):
    p, r = broken
    d = twin(p, r)
    per_ent, per_veh, repair = defaultdict(list), defaultdict(list), defaultdict(list)
    for i in range(len(d.segs.kind)):
        per_ent[d.segs.ent[i]].append((d.segs.t0[i], d.segs.t1[i]))
        if d.segs.kind[i] in (SEG_DOWN, SEG_RESUME):
            repair[d.segs.ent[i]].append((d.segs.t0[i], d.segs.t1[i]))
    assert all(a[1] == b[0] for rows in per_ent.values() for a, b in zip(rows, rows[1:], strict=False))
    for i in range(len(d.vsegs.kind)):
        row = d.vsegs.t0[i], d.vsegs.t1[i]
        per_veh[d.vsegs.veh[i]].append(row)
        if d.vsegs.kind[i] == VSEG_WORK:                                     # operatör bozuk makinede çalışıyor görünmez
            assert all(min(row[1], b) <= max(row[0], a) for a, b in repair[d.vsegs.ent[i]])
    assert all(a[1] <= b[0] + 1e-9 for rows in per_veh.values() for a, b in zip(sorted(rows), sorted(rows)[1:], strict=False))
    assert d.meta.teleport_count == 0


def test_twin_cut_during_a_repair_ends_there(plan):
    plan[1, 0] = [(40, 300)]
    p = line([ws("A", 5, 100)], [("A", FK)], duration_s=900, failures={"A": OFTEN})
    r = sim(p)
    d = twin(p, r, window_s=200)
    assert _chain(d, "p-00001") == [(SEG_PROCESS, 0, 40), (SEG_DOWN, 40, 200)]
    assert d.consistency["down_A"].ok is None                                # kırpılan pencere karşılaştırılmaz


def test_twin_without_failure_values_says_so():
    p = build_demo_project()
    d = twin(p, sim(p))
    assert d.meta.failures is False and "arıza" in d.meta.not_modelled
    assert not {SEG_DOWN, SEG_RESUME} & set(d.segs.kind) and not [k for k in [*d.series, *d.consistency] if k.startswith("down_")]


def test_player_shows_the_broken_machine(need_browser, tmp_path):  # noqa: F811
    p = build_demo_project()
    p.sim_config.failures = {"drill": OFTEN, "asm": OFTEN, "qc": OFTEN}
    d = twin(p, sim(p))
    s, ids = d.segs, [x.id for x in d.scene.stations]

    def middle(kind: int, sid: str) -> int:
        """İstasyondaki en uzun bölümün ortası."""
        a, b = max(((s.t0[i], s.t1[i]) for i in range(len(s.kind)) if s.kind[i] == kind and ids[s.ref[i]] == sid),
                   key=lambda x: x[1] - x[0])
        assert b - a > 10, (kind, sid)
        return round((a + b) / 2)

    drill, asm, wait = middle(SEG_DOWN, "drill"), middle(SEG_DOWN, "asm"), middle(SEG_RESUME, "qc")
    res = _run(render_twin_html(d, "Arıza"), tmp_path, 1400, 900, f"{drill},{asm},{wait},1")
    assert res["errors"] == []

    def state(t: int, sid: str) -> str:
        return res["states"][str(t)]["stations"][sid]["state"]

    assert state(drill, "drill") == "arızalı" and state(asm, "asm") in ("1/2 arızalı", "2/2 arızalı")
    assert state(wait, "qc") == "operatör bekliyor" and state(1, "drill") == "boş"
    assert "arızalı" in res["legend"] and "Drilling arızada" in res["cons"]["text"]
    assert "Modellenmeyen: trafik" in res["band"] and "araç arızası" in res["band"]


def test_player_keeps_failure_in_the_not_modelled_band(need_browser, tmp_path):  # noqa: F811
    p = build_demo_project()
    res = _run(render_twin_html(twin(p, sim(p)), "Arızasız"), tmp_path, 1400, 900, "100")
    assert res["errors"] == [] and "Modellenmeyen: arıza" in res["band"] and "arızalı" not in res["legend"]
