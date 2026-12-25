"""Makine arızaları: elle hesaplanan küçük hatlar, uzun dönem teorisi ve demo üzerinde tutarlılık.

Elle hesaplanan testlerde arıza anları sabitlenir (`plan`): anahtar (kaçıncı parti, kaçıncı adım), değer
[(o ana kadar çalışılan süre, tamir süresi)].
"""
from __future__ import annotations

from collections import defaultdict

import pytest
from pydantic import ValidationError
from scipy import stats as sp_stats

from backend.analytics.bottleneck import analyze_bottlenecks
from backend.demo.demo_factory import build_demo_project
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import (
    EventType,
    MachineFailure,
    Product,
    ResourceConfig,
    RouteStep,
    SimResult,
    VehicleType,
)
from backend.simulation import engine
from backend.simulation.engine import run_simulation
from tests.test_empty_travel import line, sim, ws

OP, FK = VehicleType.OPERATOR, VehicleType.FORKLIFT
ET = EventType
HOUR = 3600.0
ANY = MachineFailure(mtbf_s=HOUR, mttr_s=600)


@pytest.fixture
def plan(monkeypatch):
    """Arıza anlarını sabitler; değer girilmeyen istasyonda motor bu işlevi hiç çağırmaz."""
    fixed: dict[tuple[int, int], list[tuple[float, float]]] = {}
    monkeypatch.setattr(engine, "_draw_failures", lambda key, u, work_s, f: fixed.get((key[3], key[4]), []))
    return fixed


def log(r: SimResult, entity: str) -> list[tuple[float, str]]:
    return [(pytest.approx(e.t), e.type.value) for e in r.events if e.entity_id == entity]


def station(r: SimResult, sid: str):
    return next(s for s in r.stations if s.station_id == sid)


def demo(**failures: MachineFailure):
    p = build_demo_project()
    return p.model_copy(update={"sim_config": p.sim_config.model_copy(update={"failures": failures})})


# ------------------------------------------------------------------ elle hesap
def test_failure_stops_the_part_and_is_counted_apart_from_work(plan):
    """İşlem 100 s; ilk parti 40 s çalışınca makine bozulur, tamir 30 s. Partiler 0, 1000 ve 2000. saniyede gelir."""
    plan[1, 0] = [(40, 30)]
    r = sim(line([ws("A", 5, 100)], [("A", FK)], duration_s=2500, failures={"A": ANY}))
    assert log(r, "p-00001") == [(0, "entity_created"), (0, "queue_entered"), (0, "process_started"), (40, "machine_failed"),
                                 (70, "machine_repaired"), (70, "process_resumed"), (130, "process_finished"),
                                 (130, "entity_completed")]
    k, a = r.kpis, station(r, "A")
    assert k.completed == 3 and k.avg_cycle_time_s == pytest.approx((130 + 100 + 100) / 3)
    assert k.avg_processing_s == pytest.approx(100) and k.avg_repair_wait_s == pytest.approx(10)
    assert a.utilization == pytest.approx(300 / 2500) and a.down_share == pytest.approx(30 / 2500) and a.failures == 1
    assert a.avg_process_s == pytest.approx(100)                     # tamir işlem süresi sayılmaz


def test_a_machine_can_fail_twice_on_one_part_and_during_setup(plan):
    """Hazırlık 40 + işlem 60 = 100 s çalışma; 10. ve 90. çalışma saniyesinde iki arıza (5 s ve 20 s)."""
    plan[1, 0] = [(10, 5), (90, 20)]
    r = sim(line([ws("A", 5, 60, setup_time_s=40)], [("A", FK)], duration_s=900, failures={"A": ANY}))
    times = [(t, kind) for t, kind in log(r, "p-00001") if kind.startswith(("machine", "process"))]
    assert times == [(0, "process_started"), (10, "machine_failed"), (15, "machine_repaired"), (15, "process_resumed"),
                     (95, "machine_failed"), (115, "machine_repaired"), (115, "process_resumed"), (125, "process_finished")]
    a = station(r, "A")
    assert (a.failures, a.avg_setup_s, a.avg_process_s) == (2, pytest.approx(40), pytest.approx(60))
    assert r.kpis.avg_cycle_time_s == pytest.approx(125) and r.kpis.avg_repair_wait_s == pytest.approx(25)


def two_operator_jobs(**kw):
    """Tek operatör; A ve B ayrı ürünlerin tek adımı, ikisi de operatör ister. A ile B arası 43 m = 43 s yürüyüş."""
    p = line([ws("A", 5, 100, requires_operator=True), ws("B", 35, 50, requires_operator=True)], [("A", OP)],
             duration_s=900, resources=[ResourceConfig(vehicle=OP, count=1, speed_mps=1.0)], failures={"A": ANY}, **kw)
    other = Product(id="q", name="q", arrival_rate_per_hour=3.6, route=[RouteStep(station_id="B", transport_in=OP)])
    return p.model_copy(update={"products": [*p.products, other]})


def test_operator_works_elsewhere_during_the_repair_and_walks_back(plan):
    """A 40. saniyede bozulur, tamir 200 s. Operatör B'ye yürür (83), çalışır (133), tamir bitince (240) geri yürür (283)."""
    plan[1, 0] = [(40, 200)]
    r = sim(two_operator_jobs())
    assert [(t, kind) for t, kind in log(r, "p-00001")][2:] == [
        (0, "process_started"), (40, "machine_failed"), (240, "machine_repaired"), (240, "empty_travel_started"),
        (283, "empty_travel_completed"), (283, "process_resumed"), (343, "process_finished"), (343, "entity_completed")]
    assert [(e.t, e.type.value) for e in r.events if e.entity_id == "q-00001" and e.type in (ET.PROCESS_STARTED, ET.PROCESS_FINISHED)
            ] == [(pytest.approx(83), "process_started"), (pytest.approx(133), "process_finished")]
    who = {e.type: e.resource_id for e in r.events if e.entity_id == "p-00001"}
    assert who[ET.MACHINE_FAILED] == who[ET.PROCESS_RESUMED] == "operator-1" and who[ET.MACHINE_REPAIRED] is None
    k = r.kpis
    assert k.avg_cycle_time_s == pytest.approx((343 + 133) / 2)
    assert k.avg_repair_wait_s == pytest.approx(200 / 2)
    assert k.avg_empty_wait_s == pytest.approx((43 + 43) / 2) and k.avg_resource_wait_s == pytest.approx(40 / 2)
    assert r.resources[0].busy_s == pytest.approx(40 + 43 + 50 + 43 + 60)      # tamir boyunca A'da tutulmaz
    a = station(r, "A")
    assert a.utilization == pytest.approx(100 / 900) and a.down_share == pytest.approx(200 / 900)


def test_part_waits_for_the_operator_after_the_repair(plan):
    """Tamir 50. saniyede biter ama operatör 133. saniyeye kadar B'dedir: bekleme kaynak bekleme sayılır, arıza değil."""
    plan[1, 0] = [(40, 10)]
    r = sim(two_operator_jobs())
    assert (pytest.approx(133 + 43), "process_resumed") in log(r, "p-00001")
    k = r.kpis
    assert k.avg_repair_wait_s == pytest.approx(10 / 2)
    assert k.avg_resource_wait_s == pytest.approx((40 + 83) / 2) and k.avg_empty_wait_s == pytest.approx(43)
    assert station(r, "A").down_share == pytest.approx(10 / 900)


def test_other_machine_of_the_station_keeps_working(plan):
    """2 makine, işlem 100 s, 50 s'de bir parti. 1. partinin makinesi 20. saniyede bozulur (500 s): diğerleri tek makineden geçer."""
    plan[1, 0] = [(20, 500)]
    r = sim(line([ws("A", 5, 100, capacity=2)], [("A", FK)], rate=72, duration_s=360, failures={"A": ANY}))
    started = {e.entity_id: e.t for e in r.events if e.type == ET.PROCESS_STARTED}
    assert {k: started[k] for k in sorted(started)[:4]} == pytest.approx({"p-00001": 0, "p-00002": 50, "p-00003": 150, "p-00004": 250})
    a = station(r, "A")
    assert a.down_share == pytest.approx(340 / (2 * 360)) and a.failures == 1
    assert a.utilization == pytest.approx((20 + 100 + 100 + 100 + 10) / (2 * 360))


def test_only_the_measured_window_counts(plan):
    """Isınma 50 s, süre 100 s. Arıza 40-70: pencereye 20 s düşer; arıza pencereden önce başladığı için sayılmaz."""
    plan[1, 0] = [(40, 30)]
    a = station(sim(line([ws("A", 5, 200)], [("A", FK)], duration_s=100, warmup_s=50, failures={"A": ANY})), "A")
    assert a.down_share == pytest.approx(20 / 50) and a.utilization == pytest.approx(30 / 50) and a.failures == 0
    plan[1, 0] = [(60, 1000)]                                        # tamir süre sonunda hâlâ sürüyor
    a = station(sim(line([ws("A", 5, 200)], [("A", FK)], duration_s=100, warmup_s=50, failures={"A": ANY})), "A")
    assert a.down_share == pytest.approx(40 / 50) and a.utilization == pytest.approx(10 / 50) and a.failures == 1


# ------------------------------------------------------------------ rastgele arızalar
def test_long_run_matches_theory():
    """Hiç boş kalmayan makine: çalışma payı MTBF/(MTBF+MTTR). Arıza aralığı çalışma süresi üzerinden, tamir süresi de üsteldir."""
    p = line([ws("A", 5, 0.7 * HOUR, setup_time_s=0.3 * HOUR)], [("A", FK)], rate=2, duration_s=15_000 * HOUR,
             failures={"A": MachineFailure(mtbf_s=4 * HOUR, mttr_s=HOUR)})
    p = p.model_copy(update={"products": [p.products[0].model_copy(update={"max_wip": 2})]})
    r = sim(p)
    a = station(r, "A")
    assert len(r.events) < engine.MAX_EVENTS
    assert a.utilization == pytest.approx(0.8, rel=0.02) and a.down_share == pytest.approx(0.2, rel=0.07)
    assert a.utilization + a.down_share == pytest.approx(1.0, abs=1e-3)
    assert a.failures == pytest.approx(15_000 * 0.8 / 4, rel=0.06)
    worked, since, failed, gaps, repairs = 0.0, 0.0, 0.0, [], []
    for e in r.events:
        if e.type in (ET.PROCESS_STARTED, ET.PROCESS_RESUMED):
            since = e.t
            if e.type == ET.PROCESS_RESUMED:
                repairs.append(e.t - failed)
        elif e.type in (ET.PROCESS_FINISHED, ET.MACHINE_FAILED):
            worked += e.t - since
            if e.type == ET.MACHINE_FAILED:
                gaps.append(worked)
                worked, failed = 0.0, e.t
    assert sp_stats.kstest(gaps, "expon", args=(0, 4 * HOUR)).pvalue > 0.01     # partiler arasında kesintisiz sayılır
    assert sp_stats.kstest(repairs, "expon", args=(0, HOUR)).pvalue > 0.01


def test_failures_do_not_overlap_between_seeds_or_stations():
    """Farklı tekrar, ürün, parti ve adım farklı arıza görür (aynı akış yeniden kullanılmaz)."""
    f = MachineFailure(mtbf_s=600, mttr_s=600)
    draws = {tuple(engine._draw_failures([s, 3, p, n, i], 0.5, HOUR, f)) for s in (1, 2) for p in (0, 1) for n in (1, 2) for i in (0, 1)}
    assert len(draws) == 16 and all(draws)


def faults(r: SimResult) -> dict[tuple[str, str], list[tuple[float, float]]]:
    """(parti, istasyon) -> [(arızaya kadar çalışılan süre, tamir süresi)], yalnız biten işler; olay logundan."""
    out: dict = defaultdict(list)
    done, since, failed, worked = set(), {}, {}, defaultdict(float)
    for e in r.events:
        k = (e.entity_id, e.station_id)
        if e.type in (ET.PROCESS_STARTED, ET.PROCESS_RESUMED):
            since[k] = e.t
        elif e.type == ET.MACHINE_FAILED:
            worked[k] += e.t - since[k]
            failed[k] = e.t
        elif e.type == ET.MACHINE_REPAIRED:
            out[k].append((worked[k], e.t - failed[k]))
        elif e.type == ET.PROCESS_FINISHED:
            done.add(k)
            out.setdefault(k, [])
    return {k: v for k, v in out.items() if k in done}


def test_the_same_part_meets_the_same_failure_in_every_scenario():
    p = demo(cut=MachineFailure(mtbf_s=1200, mttr_s=600), asm=MachineFailure(mtbf_s=1800, mttr_s=900))
    more_operators = p.sim_config.model_copy(update={"processing_variability": "triangular", "resources": [
        r.model_copy(update={"count": r.count + 1}) for r in p.sim_config.resources]})
    base = faults(sim(p, processing_variability="triangular"))
    lay = p.layout
    swapped = {"cut": lay.station("asm"), "asm": lay.station("cut")}
    moved = [w.model_copy(update={"x": swapped[w.id].x, "y": swapped[w.id].y}) if w.id in swapped else w for w in lay.workstations]
    twice = [w.model_copy(update={"capacity": 2}) if w.id == "cut" else w for w in lay.workstations]
    more_values = demo(**p.sim_config.failures, drill=MachineFailure(mtbf_s=1500, mttr_s=700))
    others = [run_simulation(p, compute_routes(lay, derive_flow_edges(p)), more_operators),
              sim(more_values, processing_variability="triangular")]
    for stations in (moved, twice):
        q = p.model_copy(update={"layout": lay.model_copy(update={"workstations": stations})})
        others.append(sim(q, processing_variability="triangular"))
    assert sum(len(v) for v in base.values()) >= 8
    for other in map(faults, others):
        common = {k for k in base.keys() & other.keys() if k[1] != "drill"}          # Drilling'e değer girmek ötekileri değiştirmez
        assert len(common) > 100
        for k in common:
            assert len(base[k]) == len(other[k])
            for x, y in zip(base[k], other[k], strict=True):
                assert x == pytest.approx(y)


def test_rejected_arrivals_do_not_change_who_meets_a_failure():
    """Kaynak artınca daha az varış reddedilir; kabul edilen aynı parti yine aynı arızayı yaşar."""
    p = demo(cut=MachineFailure(mtbf_s=1200, mttr_s=600))
    p = p.model_copy(update={"products": [p.products[0].model_copy(update={"max_wip": 6})]})
    more = [r.model_copy(update={"count": r.count + 1}) for r in p.sim_config.resources]
    few, many = faults(sim(p)), faults(sim(p, resources=more))
    common = few.keys() & many.keys()
    assert few.keys() != many.keys() and len(common) > 60 and sum(len(few[k]) for k in common) >= 5
    for k in common:
        assert [pytest.approx(x) for x in few[k]] == many[k]


def test_shorter_repairs_keep_the_same_failures():
    """Tamir süresini yarıya indirmek arızaların yerini değiştirmez; yalnız süreleri yarıya iner."""
    slow = faults(sim(demo(cut=MachineFailure(mtbf_s=HOUR, mttr_s=600))))
    fast = faults(sim(demo(cut=MachineFailure(mtbf_s=HOUR, mttr_s=300))))
    hit = [k for k in slow.keys() & fast.keys() if slow[k]]
    assert len(hit) >= 3
    for k in hit:
        assert [(w, t / 2) for w, t in slow[k]] == [pytest.approx(x) for x in fast[k]]


# ------------------------------------------------------------------ değer girilmediğinde ve kısmi girişte
def test_without_values_nothing_changes():
    """Boş girdi ve pratikte hiç olmayan arıza, olay olay aynı koşuyu verir; "arıza" modellenmeyenlerde kalır."""
    none, never = sim(demo()), sim(demo(cut=MachineFailure(mtbf_s=1e15, mttr_s=600)))
    assert none.events == never.events and none.kpis == never.kpis
    assert none.not_modelled[0] == "arıza" and not any("rıza" in n for n in none.notes)
    assert none.kpis.avg_repair_wait_s == 0 and all(s.failures == s.down_share == 0 for s in none.stations)
    many = sim(demo(), replications=3)
    assert "avg_repair_wait_s" not in many.ci95 and "avg_cycle_time_s" in many.ci95


def test_result_says_which_stations_can_fail_and_what_is_left_out():
    r = sim(demo(cut=MachineFailure(mtbf_s=7.5 * HOUR, mttr_s=1800), drill=MachineFailure(mtbf_s=40 * HOUR, mttr_s=2700)))
    assert "arıza" not in r.not_modelled
    assert {"trafik çakışması", "vardiya", "araç arızası", "planlı bakım", "bakım ekibi sayısı"} <= set(r.not_modelled)
    note = next(n for n in r.notes if n.startswith("Makine arızaları"))
    assert "Cutting 7,5 saatte bir, tamir 30 dakika" in note and "Drilling 40 saatte bir, tamir 45 dakika" in note
    assert "Diğer istasyonlar hiç bozulmaz" in note
    assert r.config.failures["cut"].mttr_s == 1800                    # sonuç hangi değerlerle çalıştığını saklar
    assert SimResult.model_validate_json(r.model_dump_json()) == r


def test_values_for_a_missing_station_are_reported_not_hidden():
    r = sim(demo(yok=ANY))
    assert r.not_modelled[0] == "arıza"
    assert any("yok" in n and "yerleşimde bulunmayan" in n for n in r.notes)
    r = sim(demo(yok=ANY, cut=ANY))
    assert "arıza" not in r.not_modelled and any("yerleşimde bulunmayan" in n for n in r.notes)


@pytest.mark.parametrize("bad", [{"mtbf_s": 0, "mttr_s": 60}, {"mtbf_s": 59, "mttr_s": 60}, {"mtbf_s": 3600, "mttr_s": 0},
                                 {"mtbf_s": -1, "mttr_s": 60}, {"mtbf_s": 3600}, {"mttr_s": 60}, {"mtbf_s": float("inf"), "mttr_s": 60},
                                 {"mtbf_s": 3600, "mttr_s": float("nan")}])
def test_incomplete_or_meaningless_values_are_rejected(bad):
    with pytest.raises(ValidationError):
        MachineFailure.model_validate(bad)


# ------------------------------------------------------------------ demo: bütün istasyonlar bozulurken tutarlılık
ALL = {w.id: MachineFailure(mtbf_s=1.5 * HOUR, mttr_s=900) for w in build_demo_project().layout.workstations}


@pytest.mark.parametrize("upd", [{}, {"processing_variability": "triangular", "seed": 7}, {"empty_travel": False}, {"warmup_s": 3600.0}])
def test_demo_with_failures_everywhere_stays_consistent(upd):
    p = demo(**ALL)
    r = sim(p, **upd)
    k = r.kpis
    parts = (k.avg_processing_s, k.avg_setup_s, k.avg_transport_s, k.avg_loadunload_s, k.avg_resource_wait_s, k.avg_empty_wait_s,
             k.avg_queue_s, k.avg_repair_wait_s)
    assert k.completed > 0 and k.avg_repair_wait_s > 0 and sum(parts) == pytest.approx(k.avg_cycle_time_s, rel=1e-9)
    cap = {w.id: w.capacity for w in p.layout.workstations}
    inside, held = defaultdict(int), set()
    for e in r.events:
        if e.type == ET.PROCESS_STARTED:
            inside[e.station_id] += 1
            assert inside[e.station_id] <= cap[e.station_id]          # bozulan makine yerini boşaltmaz
        elif e.type == ET.PROCESS_FINISHED:
            inside[e.station_id] -= 1
        if e.resource_id is None:
            continue
        if e.type in (ET.EMPTY_TRAVEL_STARTED, ET.PROCESS_STARTED, ET.PROCESS_RESUMED, ET.TRANSPORT_STARTED):
            assert e.resource_id not in held, f"{e.resource_id} iki yerde"
            held.add(e.resource_id)
        else:
            held.discard(e.resource_id)
    lo, hi = r.config.warmup_s, r.config.duration_s
    for s in r.stations:                                              # istatistikler olay logundan yeniden hesaplanır
        work = down = 0.0
        since: dict[str, float] = {}
        n = 0
        for e in [*(e for e in r.events if e.station_id == s.station_id), None]:
            if e is None:
                ends = [(eid, hi) for eid in list(since)]
            elif e.type in (ET.PROCESS_STARTED, ET.PROCESS_RESUMED, ET.MACHINE_FAILED, ET.MACHINE_REPAIRED, ET.PROCESS_FINISHED):
                ends = [(e.entity_id, e.t)]
            else:
                continue
            for eid, t in ends:
                state = since.pop(eid, None)
                if state is not None:
                    kind, t0 = state
                    span = max(0.0, min(t, hi) - max(t0, lo))
                    work, down = (work + span, down) if kind == "work" else (work, down + span)
            if e is not None and e.type in (ET.PROCESS_STARTED, ET.PROCESS_RESUMED):
                since[e.entity_id] = ("work", e.t)
            elif e is not None and e.type == ET.MACHINE_FAILED:
                since[e.entity_id] = ("down", e.t)
                n += e.t >= lo
        whole = cap[s.station_id] * (hi - lo)
        assert s.utilization == pytest.approx(work / whole) and s.down_share == pytest.approx(down / whole) and s.failures == n


def test_replications_average_the_failure_count_without_rounding():
    p = demo(cut=MachineFailure(mtbf_s=6 * HOUR, mttr_s=600))
    single = [station(sim(p, seed=42 + i), "cut") for i in range(4)]
    mean = station(sim(p, replications=4), "cut")
    assert mean.failures == pytest.approx(sum(s.failures for s in single) / 4) and mean.failures % 1 != 0
    assert mean.down_share == pytest.approx(sum(s.down_share for s in single) / 4)
    r = sim(p, replications=4)
    assert r.ci95["avg_repair_wait_s"].mean == pytest.approx(r.kpis.avg_repair_wait_s) and r.kpis.avg_repair_wait_s > 0


# ------------------------------------------------------------------ darboğaz
def test_bottleneck_counts_the_time_a_machine_is_down(plan):
    """A daha az çalışır ama sürekli bozuktur; boş kapasitesi olmayan odur. B daha çok çalışır, hiç bozulmaz."""
    plan.update({(n, 0): [(10, 300)] for n in range(1, 40)})
    p = line([ws("A", 5, 100), ws("B", 35, 150)], [("A", FK), ("B", FK)], rate=9, duration_s=4 * HOUR,
             resources=[ResourceConfig(vehicle=FK, count=2, speed_mps=50.0, load_time_s=0, unload_time_s=0)], failures={"A": ANY})
    r = sim(p)
    a, b = station(r, "A"), station(r, "B")
    assert a.utilization < b.utilization and a.utilization + a.down_share > 0.95
    bn = analyze_bottlenecks(r)
    assert r.bottleneck_station_id == "A" == bn["ranking"][0]["station_id"] and bn["ranking"][0]["saturated"]
    assert bn["ranking"][0]["down_share"] == a.down_share
    assert f"arızada %{a.down_share * 100:.1f}" in bn["findings"][0]
    assert bn["time_breakdown_s"]["repair_wait_s"] == r.kpis.avg_repair_wait_s > 0
    assert sum(bn["time_breakdown_s"].values()) == pytest.approx(r.kpis.avg_cycle_time_s)
    clean = analyze_bottlenecks(sim(p, failures={}))
    assert "repair_wait_s" not in clean["time_breakdown_s"] and "arıza" not in " ".join(clean["findings"])


def test_downtime_counts_like_work_in_the_bottleneck_score():
    """Bekleme ve kuyruk eşitken: B daha çok çalışır, A çalıştığı ve bozuk durduğu süreyle birlikte daha doludur."""
    r = sim(demo(cut=ANY))
    base = {"avg_wait_so_far_s": 60.0, "max_queue_len": 2}
    a = r.stations[0].model_copy(update={**base, "utilization": 0.3, "down_share": 0.4})
    b = r.stations[1].model_copy(update={**base, "utilization": 0.5, "down_share": 0.0})
    [first, second] = analyze_bottlenecks(r.model_copy(update={"stations": [b, a]}))["ranking"]
    assert first["station_id"] == a.station_id and not first["saturated"]
    assert first["score"] - second["score"] == pytest.approx(0.5 * (0.7 - 0.5))
    # Arızasız koşuda puan eskisi gibi avg_queue_wait_s ile hesaplanır; hâlâ kuyrukta bekleyenler onu değiştirmez.
    a, b = (s.model_copy(update={"down_share": 0.0, "avg_queue_wait_s": w}) for s, w in ((a, 60.0), (b, 30.0)))
    clean = sim(demo()).model_copy(update={"stations": [a, b.model_copy(update={"avg_wait_so_far_s": 9000.0})]})
    [first, second] = analyze_bottlenecks(clean)["ranking"]
    assert first["station_id"] == a.station_id
    assert first["score"] - second["score"] == pytest.approx(0.5 * (0.3 - 0.5) + 0.3 * (1 - 0.5))


def test_wait_so_far_includes_parts_still_in_the_queue(plan):
    """Partiler 0, 1000 ve 2000. saniyede gelir; makine ilk partide bozulur ve süre bitene (2900) kadar düzelmez."""
    plan[1, 0] = [(40, 10 * HOUR)]
    r = sim(line([ws("A", 5, 100)], [("A", FK)], duration_s=2900, failures={"A": ANY}), replications=1)
    a = station(r, "A")
    assert a.avg_queue_wait_s == 0                                                        # yalnız işlenmeye başlayan ilk parti
    assert a.avg_wait_so_far_s == pytest.approx((0 + 1900 + 900) / 3)
    calm = station(sim(line([ws("A", 5, 100)], [("A", FK)], duration_s=2900)), "A")
    assert calm.avg_wait_so_far_s == calm.avg_queue_wait_s == 0                           # kuyrukta kimse kalmadıysa ikisi aynı


@pytest.mark.parametrize("room", [None, 3], ids=["sınırsız kuyruk", "3 kişilik kuyruk"])
def test_a_breakdown_that_stops_the_line_is_the_bottleneck(plan, room):
    """Drilling 10. partide bozulur ve vardiya boyunca düzelmez. Önünde bekleyenler hiç işlenmediği için ortalama kuyruk
    beklemesine girmez; öteki istasyonların beklemesi daha uzun görünse de darboğaz odur."""
    plan[10, 2] = [(60, 20 * HOUR)]
    p = demo(drill=ANY)
    p.layout.station("drill").queue_capacity = room                                       # dar kuyrukta bekleyenler Cutting'de birikir
    r = sim(p)
    drill, cut = station(r, "drill"), station(r, "cut")
    assert drill.down_share > 0.8 and drill.avg_queue_wait_s < cut.avg_queue_wait_s
    assert (drill.max_queue_len > 3 * cut.max_queue_len) if room is None else (cut.max_queue_len > 10 * drill.max_queue_len)
    assert r.bottleneck_station_id == "drill"
    ranking = analyze_bottlenecks(r)["ranking"]
    assert [x["score"] for x in ranking] == sorted((x["score"] for x in ranking), reverse=True)         # tablo puana göre sıralı kalır


def test_a_machine_that_is_almost_always_broken_is_the_bottleneck(plan):
    """Zamanının %5'inden az çalışan istasyon normalde darboğaz sayılmaz; hattı durduran bozuk makine ise sayılır."""
    plan.update({(n, 0): [(10, 6 * HOUR)] for n in range(1, 40)})
    p = line([ws("A", 5, 100), ws("B", 35, 150)], [("A", FK), ("B", FK)], rate=6, duration_s=8 * HOUR,
             resources=[ResourceConfig(vehicle=FK, count=2, speed_mps=50.0, load_time_s=0, unload_time_s=0)], failures={"A": ANY})
    r = sim(p)
    a = station(r, "A")
    assert a.utilization < 0.05 and a.down_share > 0.9
    assert r.bottleneck_station_id == "A" and analyze_bottlenecks(r)["findings"][0].startswith("Darboğaz adayı: A (")
    idle = r.model_copy(update={"stations": [s.model_copy(update={"utilization": 0.02, "down_share": 0.0}) for s in r.stations]})
    assert analyze_bottlenecks(idle)["bottleneck_station_id"] is None                     # yalnız boş duran hat için kural aynı
