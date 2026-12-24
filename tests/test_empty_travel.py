"""Boş seyir: elle hesaplanmış küçük senaryolar ve demo üzerinde fiziksel tutarlılık.

Tek koridorlu düz hat: istasyonlar y=2..5, koridor y=10. Giriş/çıkış noktaları merkezdedir, bu yüzden
A -> B yolu = 6.5 (koridora çıkış) + yatay + 6.5 (iniş).
"""
from __future__ import annotations

from collections import defaultdict

import pytest

from backend.analytics.bottleneck import analyze_bottlenecks, compare_results, empty_travel_modelled
from backend.demo.demo_factory import build_demo_project
from backend.routing.engine import EmptyRouter, compute_routes, derive_flow_edges
from backend.schemas import (
    Corridor,
    CostConfig,
    EventType,
    Facility,
    Layout,
    Obstacle,
    Point,
    Product,
    Project,
    Rect,
    ResourceConfig,
    RouteStep,
    SimConfig,
    VehicleType,
    Workstation,
)
from backend.simulation.engine import run_simulation

OP, FK = VehicleType.OPERATOR, VehicleType.FORKLIFT
ET = EventType


def ws(id_: str, x: float, proc: float, **kw) -> Workstation:
    return Workstation(id=id_, name=id_, x=x, y=2, width=4, length=3, processing_time_s=proc, **kw)


def line(stations, steps, *, rate=3.6, one_way=False, resources=None, corridors=None, **cfg) -> Project:
    layout = Layout(id="L", name="hat", facility=Facility(width=100, height=20, station_access_max_m=8), workstations=stations,
                    corridors=corridors or [Corridor(id="c", points=[Point(x=0, y=10), Point(x=100, y=10)], one_way=one_way)])
    cfg.setdefault("arrival", "deterministic")
    return Project(id="P", name="p", layout=layout,
                   products=[Product(id="p", name="p", arrival_rate_per_hour=rate,
                                     route=[RouteStep(station_id=s, transport_in=v) for s, v in steps])],
                   sim_config=SimConfig(resources=resources or [], **cfg))


def sim(p: Project, **upd):
    return run_simulation(p, compute_routes(p.layout, derive_flow_edges(p)), p.sim_config.model_copy(update=upd))


def test_forklift_returns_empty_by_hand():
    """A(10 s) -> B(10 s): yatay 30 m, yol 43 m. Forklift 2 m/s, yükleme/boşaltma 5+5. Varış 1000 s'de bir, 3 parti."""
    p = line([ws("A", 5, 10), ws("B", 35, 10)], [("A", FK), ("B", FK)], duration_s=2900,
             resources=[ResourceConfig(vehicle=FK, count=1, speed_mps=2.0, load_time_s=5, unload_time_s=5)])
    r = sim(p)
    k = r.kpis
    assert k.completed == 3
    assert k.total_travel_distance_m == pytest.approx(3 * 43)
    assert k.empty_travel_distance_m == pytest.approx(2 * 43)           # ilk işte başlangıç yeri bilinmez
    assert k.avg_empty_wait_s == pytest.approx(2 * 21.5 / 3)
    assert k.avg_cycle_time_s == pytest.approx(10 + 5 + 21.5 + 5 + 10 + 2 * 21.5 / 3)
    fk = r.resources[0]
    assert fk.empty_travel_m == pytest.approx(86) and fk.empty_travel_s == pytest.approx(43)
    assert fk.busy_s == pytest.approx(3 * 31.5 + 43)                    # boş gidiş doluluğa girer
    ev = [e for e in r.events if e.type == ET.EMPTY_TRAVEL_STARTED]
    assert [(e.t, e.from_id, e.to_id, e.station_id) for e in ev] == [
        (pytest.approx(1010), "B", "A", None), (pytest.approx(2010), "B", "A", None)]
    assert [(x.from_id, x.to_id, x.leg) for x in r.empty_routes] == [("B", "A", "pickup")]


def test_operator_walks_between_two_stations_by_hand():
    """Tek operatör A ve B'de çalışır (100 s); parti A -> B'yi forkliftle gider. Operatör A'dan B'ye 43 m yürür."""
    p = line([ws("A", 5, 100, requires_operator=True), ws("B", 35, 100, requires_operator=True)], [("A", FK), ("B", FK)],
             duration_s=950, resources=[ResourceConfig(vehicle=OP, count=1, speed_mps=1.0),
                                        ResourceConfig(vehicle=FK, count=1, speed_mps=43.0, load_time_s=0, unload_time_s=0)])
    r = sim(p)
    # A: 0-100, taşıma 1 s, operatör 101'de çağrılır, 43 s yürür, B: 144-244
    started = [(e.station_id, e.t) for e in r.events if e.type == ET.PROCESS_STARTED]
    assert started == [("A", pytest.approx(0)), ("B", pytest.approx(144))]
    walk = next(e for e in r.events if e.type == ET.EMPTY_TRAVEL_STARTED)
    assert (walk.t, walk.vehicle, walk.station_id, walk.distance_m) == (pytest.approx(101), OP, "B", pytest.approx(43))
    assert r.kpis.avg_empty_wait_s == pytest.approx(43)
    assert r.empty_routes[0].leg == "work"


def test_input_output_offsets_choose_correct_terminal():
    """pickup ÇIKIŞ noktasına, work GİRİŞ noktasına gider."""
    a, b = ws("A", 5, 1), ws("B", 35, 1, input_offset=Point(x=-1, y=0), output_offset=Point(x=1, y=0))
    router = EmptyRouter(line([a, b], [("A", OP)]).layout)
    assert router.route("A", "B", OP, "pickup").distance_m == pytest.approx(6.5 + 31 + 6.5)
    assert router.route("A", "B", OP, "work").distance_m == pytest.approx(6.5 + 29 + 6.5)


def test_one_way_without_return_is_reported_not_hidden():
    p = line([ws("A", 5, 10), ws("B", 35, 10)], [("A", FK), ("B", FK)], one_way=True, duration_s=2900,
             resources=[ResourceConfig(vehicle=FK, count=1, speed_mps=2.0)])
    r = sim(p)
    assert r.kpis.empty_travel_distance_m == 0 and r.kpis.completed == 3
    note = next(n for n in r.notes if n.startswith("Boş dönüş rotası bulunamadı"))
    assert "2 görevde" in note and "B -> A" in note


def test_one_way_loop_return_is_longer_than_outbound():
    """Tek yönlü halka (x 2..80, y 10..18): gidiş doğrudan, boş dönüş halkanın geri kalanından.
    İstasyonlar halka köşelerinden uzaktır; köşeye çapraz bağlantı (stub) mümkün değildir."""
    loop = [Corridor(id="r", one_way=True, points=[Point(x=2, y=10), Point(x=80, y=10), Point(x=80, y=18), Point(x=2, y=18),
                                                   Point(x=2, y=10)])]
    p = line([ws("A", 20, 10), ws("B", 50, 10)], [("A", FK), ("B", FK)], corridors=loop, duration_s=1900,
             resources=[ResourceConfig(vehicle=FK, count=1, speed_mps=2.0)])
    r = sim(p)
    out, back = compute_routes(p.layout, derive_flow_edges(p)).routes[0], r.empty_routes[0]
    assert out.distance_m == pytest.approx(43)
    # B(52) -> sağ köşe 28, yukarı 8, sola 78, aşağı 8, A'ya (22) 20 m; iki uçta 6.5 m iniş/çıkış
    assert back.distance_m == pytest.approx(6.5 + 28 + 8 + 78 + 8 + 20 + 6.5)


def test_nearest_idle_operator_is_sent_not_the_longest_idle():
    """İki operatör t=0'da A (10 s) ve B (100 s) işine girer. B'nin partisi forkliftle t=143'te C'ye gelir; ikisi de boştadır.
    En uzun boşta olan A'daki (C'ye 73 m), en yakın olan B'deki (43 m). Boş seyir açıkken B'deki gitmeli."""
    st = [ws("A", 5, 10, requires_operator=True), ws("B", 35, 100, requires_operator=True), ws("C", 65, 10, requires_operator=True)]
    p = line(st, [("A", FK)], duration_s=900, resources=[
        ResourceConfig(vehicle=OP, count=2, speed_mps=1.0),
        ResourceConfig(vehicle=FK, count=1, speed_mps=1.0, load_time_s=0, unload_time_s=0)])
    second = Product(id="q", name="q", arrival_rate_per_hour=3.6,
                     route=[RouteStep(station_id="B", transport_in=FK), RouteStep(station_id="C", transport_in=FK)])
    p = p.model_copy(update={"products": [*p.products, second]})

    def who(flag):
        return {e.station_id: e.resource_id for e in sim(p, empty_travel=flag).events if e.type == ET.PROCESS_STARTED}

    near, fifo = who(True), who(False)
    assert near["A"] != near["B"] and near["C"] == near["B"]
    assert fifo["C"] == fifo["A"]                       # boş seyir kapalıyken konum yoktur: ilk boşalan gider
    walk = [e for e in sim(p).events if e.type == ET.EMPTY_TRAVEL_STARTED and e.vehicle == OP]
    assert [(e.t, e.from_id, e.to_id, e.distance_m) for e in walk] == [(pytest.approx(143), "B", "C", pytest.approx(43))]


def test_resource_with_known_position_beats_unknown_one():
    """Hiç çalışmamış operatörün yeri bilinmez; 'bedava' ışınlanmasın diye konumu bilinen tercih edilir."""
    st = [ws("A", 5, 10, requires_operator=True), ws("B", 35, 10, requires_operator=True)]
    p = line(st, [("A", FK), ("B", FK)], duration_s=900, resources=[
        ResourceConfig(vehicle=OP, count=2, speed_mps=1.0), ResourceConfig(vehicle=FK, count=1, speed_mps=1.0)])
    r = sim(p)
    assert len({e.resource_id for e in r.events if e.type == ET.PROCESS_STARTED}) == 1
    assert r.resources[0].empty_travel_m == pytest.approx(43)


def test_extra_idle_operators_do_not_add_walking():
    """Yakın olan seçildiği için, fazladan operatör toplam boş yürüyüşü artırmamalı (ilk boşalan kuralında artıyordu)."""
    p = build_demo_project()

    def empty(n: int) -> float:
        res = [r.model_copy(update={"count": n}) if r.vehicle == OP else r for r in p.sim_config.resources]
        return next(x.empty_travel_m for x in sim(p, resources=res, replications=5).resources if x.vehicle == OP)

    assert empty(5) <= empty(4) * 1.02


def test_unreachable_return_is_counted_over_all_replications():
    p = line([ws("A", 5, 10), ws("B", 35, 10)], [("A", FK), ("B", FK)], one_way=True, duration_s=2900, replications=3,
             resources=[ResourceConfig(vehicle=FK, count=1, speed_mps=2.0)])
    note = next(n for n in sim(p).notes if n.startswith("Boş dönüş rotası bulunamadı"))
    assert "6 görevde (tüm replikasyonlarda)" in note


def test_comparison_across_different_model_scope_makes_no_claim():
    """Eski (boş seyirsiz) koşu ile yeni koşu: fark gösterilir ama iyi/kötü ve tasarruf iddiası yoktur."""
    p = build_demo_project()
    old, new = sim(p, empty_travel=False), sim(p)
    legacy = old.model_dump(mode="json")
    legacy["config"].pop("empty_travel")                       # güncelleme öncesi veritabanı kaydı
    for k in ("empty_travel_distance_m", "avg_empty_wait_s"):
        legacy["kpis"].pop(k)
    legacy.pop("empty_routes")
    legacy = type(old).model_validate(legacy)
    assert legacy.config.empty_travel is True and not empty_travel_modelled(legacy) and empty_travel_modelled(new)
    for a, b in ((old, new), (new, legacy)):
        c = compare_results(a, b, project=p)
        assert c.comparable is False and c.savings is None and all(d.better is None for d in c.deltas)
        assert "yalnız birinde boş seyir" in c.notes[0]
    same = compare_results(new, new, project=p)
    assert same.comparable and same.savings is not None and any("Tek koşu" in n for n in same.notes)


def test_comparison_notes_different_resources():
    p = build_demo_project()
    more = [r.model_copy(update={"count": r.count + 1}) for r in p.sim_config.resources]
    c = compare_results(sim(p), sim(p, resources=more))
    assert c.comparable and any("Kaynak adetleri" in n for n in c.notes)
    assert not any("Kaynak adetleri" in n for n in compare_results(sim(p), sim(p, seed=1)).notes)


def test_disabled_flag_gives_no_empty_travel_and_says_so():
    p = build_demo_project()
    r = sim(p, empty_travel=False)
    assert r.kpis.empty_travel_distance_m == 0 and r.kpis.avg_empty_wait_s == 0 and not r.empty_routes
    assert "boş seyir" in r.not_modelled
    assert not any(e.type in (ET.EMPTY_TRAVEL_STARTED, ET.EMPTY_TRAVEL_COMPLETED) for e in r.events)
    # boş seyir öncesi doğrulanmış demo değerleri değişmemiş olmalı
    assert r.kpis.completed == 62 and r.kpis.avg_cycle_time_s == pytest.approx(6618.0, abs=0.5)


def test_demo_reference_values_with_empty_travel():
    """Demo (seed 42, 8 sa, tek koşu) için sabitlenmiş değerler: motor davranışı fark edilmeden değişmesin."""
    r = sim(build_demo_project())
    k = r.kpis
    assert k.completed == 42 and k.throughput_per_hour == pytest.approx(5.25)
    assert k.empty_travel_distance_m == pytest.approx(9209) and k.avg_cycle_time_s == pytest.approx(7971.55, abs=0.01)
    assert r.bottleneck_station_id == "drill"


def _legs(r):
    """kaynak -> [(t0, t1, nereden, nereye)] olay çiftlerinden bağımsız kurulum."""
    pairs = {ET.EMPTY_TRAVEL_STARTED: ET.EMPTY_TRAVEL_COMPLETED, ET.TRANSPORT_STARTED: ET.TRANSPORT_COMPLETED,
             ET.PROCESS_STARTED: ET.PROCESS_FINISHED}
    ends = {v: k for k, v in pairs.items()}
    op, out = {}, defaultdict(list)
    for e in r.events:
        if e.resource_id is None:
            continue
        if e.type in pairs:
            op[(e.entity_id, e.type)] = e
        elif e.type in ends:
            s = op.pop((e.entity_id, ends[e.type]))
            a, b = (e.from_id, e.to_id) if e.from_id else (e.station_id, e.station_id)
            out[e.resource_id].append((s.t, e.t, a, b, e))
    for v in out.values():
        v.sort(key=lambda x: (x[0], x[1]))
    return out


@pytest.mark.parametrize("seed", [42, 7])
def test_demo_vehicles_never_teleport_and_move_at_configured_speed(seed):
    p = build_demo_project()
    r = sim(p, seed=seed)
    speed = {c.vehicle: c.speed_mps for c in p.sim_config.resources}
    legs = _legs(r)
    assert set(legs) == {"operator-1", "operator-2", "forklift-1"}
    for v in legs.values():
        for x, y in zip(v, v[1:], strict=False):
            assert x[3] == y[2], "araç başka yerde belirdi"
            assert y[0] >= x[1] - 1e-9, "aynı anda iki iş"
        for t0, t1, _a, _b, e in v:
            if e.type == ET.EMPTY_TRAVEL_COMPLETED:
                assert t1 - t0 == pytest.approx(e.distance_m / speed[e.vehicle])


def test_empty_distance_kpi_matches_events_and_resources():
    p = build_demo_project()
    r = sim(p)
    T = p.sim_config.duration_s
    speed = {c.vehicle: c.speed_mps for c in p.sim_config.resources}
    total = sum(min(e.distance_m, (T - e.t) * speed[e.vehicle]) for e in r.events if e.type == ET.EMPTY_TRAVEL_STARTED)
    assert r.kpis.empty_travel_distance_m == pytest.approx(total)
    assert sum(x.empty_travel_m for x in r.resources) == pytest.approx(total)
    assert analyze_bottlenecks(r)["time_breakdown_s"]["empty_wait_s"] == r.kpis.avg_empty_wait_s


def test_result_converges_to_no_empty_travel_as_speed_grows():
    p = build_demo_project()
    fast = [c.model_copy(update={"speed_mps": 1e7}) for c in p.sim_config.resources]
    a, b = sim(p, resources=fast), sim(p, resources=fast, empty_travel=False)
    assert a.kpis.avg_empty_wait_s == pytest.approx(0, abs=1e-3)
    assert a.kpis.avg_processing_s == b.kpis.avg_processing_s


def test_savings_charge_empty_metres_too():
    p = line([ws("A", 5, 10), ws("B", 35, 10)], [("A", FK), ("B", FK)], duration_s=3600, rate=3,
             resources=[ResourceConfig(vehicle=FK, count=1, speed_mps=2.0)])
    p = p.model_copy(update={"cost": CostConfig(cost_per_meter={FK: 2.0})})
    r = sim(p)
    sv = compare_results(r, r, project=p).savings
    assert sv["baseline_travel_cost_per_hour"] == pytest.approx(
        2.0 * (r.kpis.total_travel_distance_m + r.kpis.empty_travel_distance_m))


def test_empty_route_respects_obstacle_and_vehicle_rules():
    lay = line([ws("A", 5, 1), ws("B", 35, 1)], [("A", FK)],
               corridors=[Corridor(id="c", points=[Point(x=0, y=10), Point(x=100, y=10)], allowed_vehicles=[OP])]).layout
    assert not EmptyRouter(lay).route("A", "B", FK, "pickup").reachable
    assert EmptyRouter(lay).route("A", "B", OP, "pickup").reachable
    blocked = lay.model_copy(update={"obstacles": [Obstacle(id="o", rect=Rect(x=0, y=5.5, w=100, h=1))]})
    assert not EmptyRouter(blocked).route("A", "B", OP, "pickup").reachable
