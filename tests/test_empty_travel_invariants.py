"""Rastgele üretilmiş küçük tesislerde fiziksel değişmezler (tohumlu, tekrarlanabilir).

Her tesiste: hiçbir kaynak ışınlanmaz veya aynı anda iki iş yapmaz; boş seyir süresi = mesafe / hız; zaman ayrışımı çevrim
süresine, olaylardan kurulan meşgul süre motorun meşgul süresine eşittir; Digital Twin aynı sonucu verir.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict

import pytest

from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import (
    Corridor,
    EventType,
    Facility,
    Layout,
    Point,
    Product,
    Project,
    ResourceConfig,
    RouteStep,
    SimConfig,
    VehicleType,
    Workstation,
)
from backend.simulation.engine import RouteUnavailableError, run_simulation
from backend.twin.build import build_twin_data

ET = EventType
PAIR = {ET.EMPTY_TRAVEL_STARTED: ET.EMPTY_TRAVEL_COMPLETED, ET.TRANSPORT_STARTED: ET.TRANSPORT_COMPLETED,
        ET.PROCESS_STARTED: ET.PROCESS_FINISHED}
START_OF = {b: a for a, b in PAIR.items()}
NETWORKS = {
    "iki yönlü": [Corridor(id="m", points=[Point(x=1, y=10), Point(x=55, y=10)])],
    "tek yönlü halka": [Corridor(id="l", one_way=True, points=[Point(x=1, y=9), Point(x=55, y=9), Point(x=55, y=11.5),
                                                               Point(x=1, y=11.5), Point(x=1, y=9)])],
    "dönüşsüz tek yön": [Corridor(id="o", one_way=True, points=[Point(x=1, y=10), Point(x=55, y=10)])],
}


def random_project(rng: random.Random, network: str) -> Project:
    n = rng.randint(2, 8)
    stations = [Workstation(
        id=f"s{i}", name=f"S{i}", x=3 + (i // 2) * 9, y=3 if i % 2 == 0 else 14, width=4, length=3,
        processing_time_s=rng.choice([20, 60, 120, 300]), setup_time_s=rng.choice([0, 0, 15]),
        capacity=rng.choice([1, 1, 2, 3]), queue_capacity=rng.choice([None, None, None, 3]),
        requires_operator=rng.random() < 0.5, input_offset=Point(x=rng.choice([-1, 0]), y=0),
        output_offset=Point(x=rng.choice([1, 0]), y=0)) for i in range(n)]
    products = []
    for k in range(rng.randint(1, 3)):
        seq = [rng.randrange(n) for _ in range(rng.randint(1, 6))]
        if network == "dönüşsüz tek yön":
            seq = sorted(seq, key=lambda i: i // 2)            # yüklü akış yalnız ileri yönde mümkün
        products.append(Product(
            id=f"p{k}", name=f"P{k}", arrival_rate_per_hour=rng.choice([3, 8, 20]), batch_size=rng.choice([1, 1, 4]),
            max_wip=rng.choice([None, None, 15]),
            route=[RouteStep(station_id=f"s{i}", transport_in=rng.choice(list(VehicleType))) for i in seq]))
    return Project(
        id="P", name="P", products=products,
        layout=Layout(id="L", name="L", facility=Facility(width=60, height=22, station_access_max_m=9),
                      workstations=stations, corridors=NETWORKS[network]),
        sim_config=SimConfig(
            duration_s=rng.choice([7200, 14400]), warmup_s=rng.choice([0, 0, 1800]), seed=rng.randint(1, 999),
            arrival=rng.choice(["poisson", "deterministic"]), processing_variability=rng.choice(["deterministic", "triangular"]),
            resources=[ResourceConfig(vehicle=v, count=rng.randint(1, 4), speed_mps=rng.choice([0.8, 1.2, 2.5]),
                                      load_time_s=rng.choice([0, 5, 15]), unload_time_s=rng.choice([0, 5, 15]))
                       for v in VehicleType]))


def timeline(sim):
    """kaynak -> sıralı [(t0, t1, nereden, nereye, başlangıç olayı, bitti mi)]; motorun iç durumunu kullanmaz."""
    open_, out = {}, defaultdict(list)

    def add(s, t1, done):
        a, b = (s.from_id, s.to_id) if s.from_id else (s.station_id, s.station_id)
        out[s.resource_id].append((s.t, t1, a, b, s, done))

    for e in sim.events:
        if e.resource_id is None:
            continue
        if e.type in PAIR:
            open_[(e.entity_id, e.type)] = e
        else:
            add(open_.pop((e.entity_id, START_OF[e.type])), e.t, True)
    for s in open_.values():
        add(s, sim.config.duration_s, False)
    for v in out.values():
        v.sort(key=lambda x: (x[0], x[1]))
    return out


def check(p: Project, sim) -> bool:
    k, cfg = sim.kpis, p.sim_config
    speed = {r.vehicle: r.speed_mps for r in cfg.resources}
    lost = any(n.startswith("Boş dönüş rotası bulunamadı") for n in sim.notes)
    if k.completed:
        parts = (k.avg_processing_s + k.avg_setup_s + k.avg_transport_s + k.avg_loadunload_s + k.avg_resource_wait_s
                 + k.avg_empty_wait_s + k.avg_queue_s)
        assert parts == pytest.approx(k.avg_cycle_time_s, rel=1e-9)
    busy = defaultdict(float)
    for rid, legs in timeline(sim).items():
        for x, y in zip(legs, legs[1:], strict=False):
            assert y[0] >= x[1] - 1e-6, f"{rid} aynı anda iki işte"
            assert lost or x[3] == y[2], f"{rid} ışınlandı ({x[3]} -> {y[2]})"
        for t0, t1, _a, _b, e, done in legs:
            busy[rid.rsplit("-", 1)[0]] += max(0.0, min(t1, cfg.duration_s) - max(t0, cfg.warmup_s))
            if done and e.type == ET.EMPTY_TRAVEL_STARTED:
                assert math.isclose(t1 - t0, e.distance_m / speed[e.vehicle], rel_tol=1e-9, abs_tol=1e-6)
    for r in sim.resources:
        assert r.busy_s == pytest.approx(busy[r.vehicle.value], rel=1e-6, abs=1e-3)
    return lost


@pytest.mark.parametrize("network", list(NETWORKS))
def test_invariants_hold_on_random_facilities(network):
    moved = lost_any = 0
    for case in range(25):
        p = random_project(random.Random(f"{network}-{case}"), network)
        routes = compute_routes(p.layout, derive_flow_edges(p))
        try:
            sim = run_simulation(p, routes)
        except RouteUnavailableError:
            assert network == "dönüşsüz tek yön"               # yüklü rota yoksa simülasyon açık hatayla durur
            continue
        lost = check(p, sim)
        twin = build_twin_data(p.layout, routes, sim, products=p.products)
        assert [k for k, c in twin.consistency.items() if c.ok is False] == []
        assert lost or twin.meta.teleport_count == 0
        moved += sim.kpis.empty_travel_distance_m > 0
        lost_any += lost
    assert moved >= 10
    assert (lost_any > 0) == (network == "dönüşsüz tek yön")
