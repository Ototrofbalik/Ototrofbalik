"""Arızalı koşuların karşılaştırılması: senaryo deneyi, iki koşu farkı, optimizasyon, maliyet notu ve eski kayıtlar."""
from __future__ import annotations

import json
from statistics import mean, stdev

import pytest

from backend.analytics.bottleneck import compare_results, scope_mismatch
from backend.analytics.scenario_costs import scenario_costs
from backend.demo.demo_factory import build_demo_project
from backend.optimization.engine import optimize_layout
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import (
    CostConfig,
    MachineFailure,
    OptimizationConfig,
    ScenarioExperimentConfig,
    SimResult,
    VehicleType,
)
from backend.simulation.engine import run_simulation
from backend.simulation.experiments import _machine_on_top, make_scenario, run_scenario_experiment
from tests.test_empty_travel import sim

OP = VehicleType.OPERATOR
HOUR = 3600.0
OFTEN = MachineFailure(mtbf_s=4 * HOUR, mttr_s=HOUR)
REPAIR = "avg_repair_wait_s"


def project(**failures: MachineFailure):
    p = build_demo_project()
    return p.model_copy(update={"sim_config": p.sim_config.model_copy(update={"failures": failures})})


def experiment(p, combos, reps=8):
    scs = [make_scenario(p, f"s{i}", v, m) for i, (v, m) in enumerate(combos, 1)]
    return run_scenario_experiment(p, compute_routes(p.layout, derive_flow_edges(p)),
                                   ScenarioExperimentConfig(scenarios=scs, replications=reps))


@pytest.fixture(scope="module")
def exp():
    return experiment(project(cut=OFTEN, drill=OFTEN), [({OP: 1}, {}), ({}, {"drill": 1}), ({OP: 1}, {"drill": 1}), ({OP: 2}, {}),
                                                        ({OP: 1}, {"pack": 1})])


# ------------------------------------------------------------------ senaryo deneyi
def test_added_machine_fails_like_the_others(exp):
    """Deney sonucu, elle kurulan iki makineli proje ile birebir aynı; ek makine de aynı arıza değerleriyle çalışır."""
    p = project(cut=OFTEN, drill=OFTEN)
    lay = p.layout.model_copy(update={"workstations": [
        w.model_copy(update={"capacity": 2}) if w.id == "drill" else w for w in p.layout.workstations]})
    r = sim(p.model_copy(update={"layout": lay}), replications=8, processing_variability="triangular(±%20)")
    assert exp.outcomes[1].kpis == r.kpis and exp.outcomes[1].sim.stations == r.stations
    assert next(s for s in r.stations if s.station_id == "drill").failures > 0
    assert exp.baseline.sim.config.failures == {"cut": OFTEN, "drill": OFTEN}


def test_bottleneck_is_the_station_with_the_least_capacity_left(exp):
    """Arıza payı düşülünce saatte işlenebilen parti: Drilling 3600 / 320 x 0,8 = 9, Cutting 3600 / 255 x 0,8 = 11,3 (varış 11).
    Cutting hattın başında olduğu için daha çok parti görür ve daha dolu durur; kapasitesi yetmeyen Drilling'dir."""
    b = {s.station_id: s for s in exp.baseline.sim.stations}
    assert b["cut"].utilization + b["cut"].down_share > b["drill"].utilization + b["drill"].down_share
    assert exp.baseline.sim.bottleneck_station_id == "drill"


def test_repair_waiting_is_compared_only_when_failures_are_modelled(exp):
    assert all(o.delta(REPAIR) is not None for o in exp.outcomes) and exp.baseline.kpis.avg_repair_wait_s > 0
    clean = experiment(project(), [({OP: 1}, {})], reps=2)
    assert clean.outcomes[0].delta(REPAIR) is None and len(clean.outcomes[0].deltas) == len(exp.outcomes[0].deltas) - 1


def test_findings_name_the_station_that_is_down_most(exp):
    worst = max(exp.baseline.sim.stations, key=lambda s: s.down_share)
    name = {"cut": "Cutting", "drill": "Drilling"}[worst.station_id]
    line = next(f for f in exp.findings if "arızalı" in f)
    share, count = (f"{x:.1f}".replace(".", ",") for x in (worst.down_share * 100, worst.failures))
    assert name in line and f"%{share}" in line and f"ortalama {count} arıza" in line


def test_finding_gives_the_machine_its_own_contribution(exp):
    """Operatörün üstüne eklenen makinenin katkısı, iki senaryonun aynı tekrarlarının farkından gelir."""
    a, b = ([k.throughput_per_hour for k in exp.outcomes[i].sim.replication_kpis] for i in (0, 2))
    d = [y - x for x, y in zip(a, b, strict=True)]
    half = 2.364624 * stdev(d) / len(d) ** 0.5                                   # t(0.975; 7)
    line = next(f for f in exp.findings if f.startswith("+1 operatör varken"))
    assert "+1 makine (Drilling)" in line
    for x in (mean(d), mean(d) - half, mean(d) + half):
        assert f"{x:+.2f}".replace(".", ",") in line
    assert "+1 operatör varken +1 makine (Packaging) verime anlamlı ek katkı sağlamıyor." in exp.findings
    one, _, both, two, _ = exp.outcomes
    assert _machine_on_top({"drill": "Drilling"}, [two, one, both]) == [line]                  # daha verimli başka senaryo değil, aynı ekleme
    assert _machine_on_top({}, [two, both]) == []
    swapped = [one.model_copy(update={"sim": both.sim}), both.model_copy(update={"sim": one.sim})]          # makine verimi düşürseydi
    loss, lo, hi = (f"{x:.2f}".replace(".", ",") for x in (mean(d), -mean(d) - half, -mean(d) + half))
    assert _machine_on_top({"drill": "Drilling"}, swapped) == [
        f"+1 operatör varken +1 makine (Drilling) verimi {loss} adet/saat düşürüyor (%95 aralık {lo} ile {hi})."]


def test_long_intervals_without_any_failure_are_said_so():
    e = experiment(project(cut=MachineFailure(mtbf_s=1e9, mttr_s=60)), [({OP: 1}, {})], reps=2)
    assert any("hiç arıza olmadı" in f for f in e.findings)
    assert not any("rıza" in f for f in experiment(project(), [({OP: 1}, {})], reps=2).findings)


def test_notes_state_values_and_assumptions(exp):
    text = " ".join(exp.notes)
    assert "Cutting 4 saatte bir, tamir 60 dakika" in text and "aynı parti her senaryoda aynı arızayı yaşar" in text
    assert "eklenen makine de aynı değerlerle bozulur" in text
    assert "Modellenmeyenler: trafik çakışması, vardiya, araç arızası" in text
    clean = " ".join(experiment(project(), [({OP: 1}, {})], reps=2).notes)
    assert "Modellenmeyenler: arıza" in clean and "aynı arızayı" not in clean


def test_cost_notes_say_repairs_are_not_priced(exp):
    cost = CostConfig(margin_per_unit=150, labor_cost_per_hour=250, machine_price={"drill": 1e6})
    p = project(cut=OFTEN, drill=OFTEN).model_copy(update={"cost": cost})
    line = "Tamir ve yedek parça gideri hesaba katılmaz."
    assert line in scenario_costs(exp, p).notes
    q = project().model_copy(update={"cost": cost})
    assert line not in scenario_costs(experiment(q, [({OP: 1}, {})], reps=2), q).notes


# ------------------------------------------------------------------ iki koşu
def test_runs_with_different_failure_values_make_no_claim():
    p = project().model_copy(update={"cost": CostConfig(cost_per_meter={OP: 1.0})})
    clean, failing = sim(p), sim(p, failures={"cut": OFTEN})
    other = sim(p, failures={"cut": OFTEN.model_copy(update={"mttr_s": 60.0})})
    for a, b in ((clean, failing), (failing, clean), (failing, other)):
        c = compare_results(a, b, project=p)
        assert scope_mismatch(a, b) == c.mismatch == "koşuların makine arızası değerleri farklı"
        assert not c.comparable and c.savings is None and all(d.better is None for d in c.deltas)
        assert c.notes[0].startswith("Koşuların makine arızası değerleri farklı:")
        assert REPAIR in {d.name for d in c.deltas}
    same = compare_results(failing, sim(p, failures={"cut": OFTEN}), project=p)
    assert same.comparable and same.mismatch is None and same.savings is not None
    assert REPAIR in {d.name for d in same.deltas} and REPAIR not in {d.name for d in compare_results(clean, clean).deltas}


def test_empty_travel_mismatch_is_still_reported_first():
    p = project()
    c = compare_results(sim(p, empty_travel=False), sim(p, failures={"cut": OFTEN}))
    assert c.mismatch == "koşulardan yalnız birinde boş seyir modellendi" and c.notes[0].startswith("Koşulardan yalnız birinde boş seyir")


# ------------------------------------------------------------------ optimizasyon ve eski kayıtlar
def test_layout_alternatives_run_with_the_same_failures():
    p = project(cut=OFTEN)
    o = optimize_layout(p, OptimizationConfig(iterations=60, seed=7))
    base = run_simulation(p, compute_routes(p.layout, derive_flow_edges(p)))
    assert o.baseline_sim.kpis == base.kpis
    for a in o.alternatives:
        assert a.sim.config.failures == {"cut": OFTEN} and compare_results(base, a.sim).comparable


def test_record_from_before_failures_opens_as_not_modelled():
    new = sim(project())
    old = json.loads(new.model_dump_json())
    old["config"].pop("failures")
    old["kpis"].pop(REPAIR)
    for s in old["stations"]:
        s.pop("failures")
        s.pop("down_share")
    old = SimResult.model_validate(old)
    assert old == new and compare_results(old, new).comparable
    assert compare_results(old, sim(project(cut=OFTEN))).comparable is False
