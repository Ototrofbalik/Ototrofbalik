"""Yeni yerleşim senaryosu: bağımsız simülasyonla birebirlik, yan yana farkların el hesabı, hata yolları, servis/API/araç."""
from __future__ import annotations

from math import sqrt
from statistics import mean, stdev

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from scipy.stats import t as student_t

from backend import services
from backend.analytics.number_format import signed
from backend.database import configure_database
from backend.demo.demo_factory import build_demo_project
from backend.optimization.engine import optimize_layout
from backend.routing.engine import compute_flow_metrics, compute_routes, derive_flow_edges
from backend.schemas import OptimizationConfig, ResourceScenario, ScenarioExperimentConfig, VehicleType
from backend.simulation import experiments
from backend.simulation.engine import SimulationError, run_simulation
from backend.simulation.experiments import (
    layout_effect,
    run_scenario_experiment,
    scenario_name,
    suggest_scenarios,
)

OP = VehicleType.OPERATOR
QUICK = OptimizationConfig(iterations=20, simulate_alternatives=False)
REPS = 8


@pytest.fixture(scope="module")
def demo():
    p = build_demo_project()
    return p, compute_routes(p.layout, derive_flow_edges(p))


@pytest.fixture(scope="module")
def best(demo):
    o = optimize_layout(demo[0], QUICK)
    return next(a for a in o.alternatives if a.id == o.best_alternative_id)


def sc(i, best=None, v=None, m=None) -> ResourceScenario:
    return ResourceScenario(id=i, name=i, vehicle_delta=v or {}, station_capacity_delta=m or {},
                            layout=best.layout if best else None, layout_label=best.short_name if best else None)


@pytest.fixture(scope="module")
def exp(demo, best):
    p, routes = demo
    return run_scenario_experiment(p, routes, ScenarioExperimentConfig(replications=REPS, scenarios=[
        sc("op", v={OP: 1}), sc("lay", best), sc("op+lay", best, v={OP: 1}), sc("fk", v={VehicleType.FORKLIFT: 1})]))


def _interval(a, b):
    """b - a: replikasyon çiftlerinden elle ortalama ve %95 aralık."""
    d = [y.throughput_per_hour - x.throughput_per_hour for x, y in zip(a.sim.replication_kpis, b.sim.replication_kpis, strict=True)]
    half = student_t.ppf(0.975, len(d) - 1) * stdev(d) / sqrt(len(d))
    return mean(d), mean(d) - half, mean(d) + half


def _by_id(exp):
    return {o.scenario.id: o for o in exp.outcomes}


def test_outcome_equals_independent_simulation_on_the_new_layout(demo, best, exp):
    p, _ = demo
    cfg = p.sim_config.model_copy(update={"replications": REPS, "processing_variability": "triangular(±%20)"})
    new = p.model_copy(update={"layout": best.layout})
    routes = compute_routes(best.layout, derive_flow_edges(p))
    o = _by_id(exp)
    assert o["lay"].sim.layout_id == best.layout.id and o["lay"].kpis == run_simulation(new, routes, cfg).kpis
    three = cfg.model_copy(update={"resources": [
        r.model_copy(update={"count": 3}) if r.vehicle == OP else r for r in cfg.resources]})
    assert o["op+lay"].kpis == run_simulation(new, routes, three).kpis          # ikisi birlikte uygulanır
    assert exp.layout_id == p.layout.id == o["op"].sim.layout_id                # mevcut durum değişmez


def test_layout_change_comes_from_flow_metrics(demo, best, exp):
    p, routes = demo
    edges = derive_flow_edges(p)
    d0 = compute_flow_metrics(p.layout, edges, routes, p).total_distance_m_per_hour
    d1 = compute_flow_metrics(best.layout, edges, compute_routes(best.layout, edges), p).total_distance_m_per_hour
    o = _by_id(exp)
    for i in ("lay", "op+lay"):
        c = o[i].layout_change
        assert (c.baseline_distance_m_per_hour, c.distance_m_per_hour) == (d0, d1)
        assert c.moved_station_ids == sorted(best.moved_station_ids)
    assert o["op"].layout_change is None and o["fk"].layout_change is None
    line = next(f for f in exp.findings if "yüklü taşıma mesafesini" in f)
    assert f"%{(d0 - d1) / d0 * 100:.0f} azaltıyor" in line and f"{len(best.moved_station_ids)} istasyon" in line


def test_side_by_side_sentences_match_hand_calculation(exp, best):
    """Kullanıcının sorusu: operatör mü, yeni yerleşim mi, ikisi birden mi? Fark, iki senaryonun aynı seed'li çiftlerinden."""
    o = _by_id(exp)
    m, lo, hi = _interval(o["lay"], o["op"])
    assert lo > 0
    assert (f"op seçeneği, lay seçeneğine göre saatte {signed(m)[1:]} adet daha fazla üretiyor "
            f"(%95 aralık {signed(lo)} ile {signed(hi)}).") in exp.findings
    m, lo, hi = _interval(o["op"], o["op+lay"])
    line = next(f for f in exp.findings if f.startswith("op varken yeni yerleşimin"))
    if lo > 0 or hi < 0:
        assert line == f"op varken yeni yerleşimin ({best.short_name}) ek katkısı {signed(m)} adet/saat (%95 aralık {signed(lo)} ile {signed(hi)})."
    else:
        assert line == f"op varken yeni yerleşimin ({best.short_name}) verime anlamlı ek katkısı yok."


def test_pairing_ignores_zero_entries_and_removals(exp, best):
    """{operatör: 1, forklift: 0} ile {operatör: 1} aynı eklemedir; adet azaltma 'ekleme' diye karşılaştırılmaz."""
    o = _by_id(exp)
    zero = o["op+lay"].model_copy(update={"scenario": sc("op+lay", best, v={OP: 1, VehicleType.FORKLIFT: 0})})
    assert experiments._layout_findings([zero, o["op"], o["lay"]]) == experiments._layout_findings([o["op+lay"], o["op"], o["lay"]])
    less = o["op"].model_copy(update={"scenario": sc("eksi-bir", v={OP: -1})})
    assert not any("eksi-bir" in f for f in experiments._layout_findings([o["lay"], less]))


def test_uncertain_first_place_does_not_hide_a_clear_gain(exp):
    """Ortalaması en yüksek senaryo belirsizse "hiçbiri artırmadı" denmez; anlamlı artıranların en iyisi yazılır."""
    o = _by_id(exp)

    def with_gain(out, gain, half):
        d = out.delta("throughput_per_hour").model_copy(update={
            "mean": gain, "lo": gain - half, "hi": gain + half, "significant": half < gain})
        return out.model_copy(update={"deltas": [d]})

    unsure, clear = with_gain(o["fk"], 0.5, 0.6), with_gain(o["op"], 0.4, 0.1)
    assert experiments._top([unsure, clear]) == "Verimi anlamlı artıran en iyi seçenek: op (+0,40 adet/saat, %95 aralık +0,30 ile +0,50)."
    assert experiments._top([clear, unsure]).startswith("Verimi en çok artıran: op (")
    assert experiments._top([unsure]).startswith("Denenen senaryoların hiçbiri")


def test_layout_is_not_called_a_smaller_change_than_adding_people(exp):
    """7 istasyon taşımak, 'daha az değişiklik' diye önerilmez; önerilen seçenek en iyinin parçası olmalı."""
    o = _by_id(exp)

    def with_gain(out, gain):
        d = out.delta("throughput_per_hour").model_copy(update={"mean": gain, "lo": gain - .1, "hi": gain + .1, "significant": True})
        return out.model_copy(update={"deltas": [d]})

    two = with_gain(o["op"].model_copy(update={"scenario": sc("op+drill", v={OP: 1}, m={"drill": 1})}), 4.0)
    assert experiments._leaner([two, with_gain(o["lay"], 3.9)]) == []
    both = with_gain(o["op+lay"], 4.0)
    assert experiments._leaner([both, with_gain(o["op"], 3.9)])[0].startswith("Daha az değişiklikle: op tek başına")


def test_notes_say_the_table_is_output_only(demo, exp):
    assert any("yalnız üretimi gösterir" in n and "istasyon taşıma" in n for n in exp.notes)
    p, routes = demo
    plain = run_scenario_experiment(p, routes, ScenarioExperimentConfig(replications=2, scenarios=[sc("op", v={OP: 1})]))
    assert not any("yeni yerleşim" in f for f in plain.findings)


def test_layout_effect_belongs_to_exactly_that_layout(best, exp):
    assert layout_effect(exp, best.layout) == _by_id(exp)["lay"].delta("throughput_per_hour")
    st = best.layout.workstations
    moved = best.layout.model_copy(update={"workstations": [st[0].model_copy(update={"x": st[0].x + 0.5}), *st[1:]]})
    assert layout_effect(exp, moved) is None                                    # aynı kimlik, başka yerleşim: eski sonuç sayılmaz


def test_bad_layouts_are_rejected_before_any_run(demo, best, monkeypatch):
    p, routes = demo
    monkeypatch.setattr(experiments, "run_simulation", lambda *a, **k: pytest.fail("koşu başlamamalı"))
    st = best.layout.workstations

    def layout(ws):
        return best.model_copy(update={"layout": best.layout.model_copy(update={"workstations": ws})})

    overlap = layout([st[0], st[1].model_copy(update={"x": st[0].x, "y": st[0].y, "rotation": st[0].rotation}), *st[2:]])
    capacity = layout([st[0].model_copy(update={"capacity": st[0].capacity + 1}), *st[1:]])
    missing = layout(st[1:])
    for alt, msg in ((overlap, "yerleşim geçersiz"), (capacity, "konumu dışında"), (missing, "konumu dışında")):
        with pytest.raises(SimulationError, match=f"Senaryo 'x'.*{msg}"):
            run_scenario_experiment(p, routes, ScenarioExperimentConfig(scenarios=[sc("x", alt)]))
    with pytest.raises(ValidationError):
        ResourceScenario(id="a", name="a")                                      # hiçbir değişiklik yok


def test_optimizer_only_moves_stations(demo, best):
    """Etkinin yerleşime yazılabilmesinin koşulu: gerçek optimizer çıktısı istasyonların yalnız yerini değiştirir."""
    run_scenario_experiment(*demo, ScenarioExperimentConfig(replications=2, scenarios=[sc("x", best)]))


def test_suggestions_and_names(demo, best):
    p, routes = demo
    n = best.short_name
    assert n.startswith("Alternatif ") and ":" not in n
    assert scenario_name(p, {}, {}, n) == f"Yeni yerleşim ({n})"
    assert scenario_name(p, {OP: 1}, {"drill": 1}, n) == f"+1 operatör, +1 makine (Drilling), yeni yerleşim ({n})"
    sim = run_simulation(p, routes)
    without, with_ = suggest_scenarios(p, sim), suggest_scenarios(p, sim, best)
    assert with_[:len(without)] == without
    assert [s.name for s in with_[len(without):]] == [f"Yeni yerleşim ({n})", f"+1 operatör, yeni yerleşim ({n})"]
    assert all(s.layout == best.layout for s in with_[len(without):])
    assert [s.name for s in suggest_scenarios(p, None, best)][-1] == f"Yeni yerleşim ({n})"


# ------------------------------------------------------------------ servis / API / agent
@pytest.fixture()
def db(tmp_path):
    configure_database(f"sqlite:///{tmp_path / 'x.db'}")
    return services.ensure_demo_project()


def _layout_names(pid):
    return [s.name for s in services.suggest_resource_scenarios(pid) if s.layout]


def test_service_uses_best_alternative_of_active_layout_only(db):
    services.run_simulation_for(db.id)
    assert services.get_best_alternative(db.id) is None and _layout_names(db.id) == []
    oid, o = services.run_optimization_for(db.id, QUICK)
    alt = services.get_best_alternative(db.id)
    assert alt.id == o.best_alternative_id
    assert _layout_names(db.id) == [f"Yeni yerleşim ({alt.short_name})", f"+1 operatör, yeni yerleşim ({alt.short_name})"]
    versions = services.list_layout_versions(db.id)
    eid, e = services.run_scenario_experiment_for(db.id, ScenarioExperimentConfig(
        replications=2, scenarios=services.suggest_resource_scenarios(db.id)))
    assert services.get_latest_scenario_experiment(db.id) == (eid, e)            # yerleşim dahil kayıptan geçmez
    assert services.list_layout_versions(db.id) == versions                      # deney yerleşim kaydetmez, değiştirmez
    assert layout_effect(e, alt.layout) is not None
    services.apply_optimization_alternative(db.id, oid, alt.id)
    assert services.get_best_alternative(db.id) is None and _layout_names(db.id) == []   # artık mevcut durum o yerleşim


def test_api_roundtrip_with_layout(db):
    from backend.main import app

    services.run_optimization_for(db.id, QUICK)
    c = TestClient(app)
    sug = c.get(f"/projects/{db.id}/resource-scenarios/suggested").json()
    lay = [s for s in sug if s["layout"]]
    assert lay
    r = c.post(f"/projects/{db.id}/resource-scenarios", json={"scenarios": lay, "replications": 2})
    assert r.status_code == 201
    assert r.json()["result"]["outcomes"][0]["layout_change"]["distance_m_per_hour"] > 0
    bad = lay[0] | {"layout": lay[0]["layout"] | {"workstations": lay[0]["layout"]["workstations"][1:]}}
    r = c.post(f"/projects/{db.id}/resource-scenarios", json={"scenarios": [bad], "replications": 2})
    assert r.status_code == 422 and "konumu dışında" in r.text


def test_agent_tool_can_try_the_best_layout(db, tmp_path):
    from backend.agent.tool_executor import ToolExecutor
    from backend.agent.tool_registry import ToolContext

    ex = ToolExecutor(ToolContext(project_id=db.id, artifact_dir=tmp_path))
    args = {"replications": 2, "scenarios": [{"operator_delta": 1}, {"best_layout": True}, {"operator_delta": 1, "best_layout": True}]}
    assert ex.execute("t", "run_resource_scenarios", args).error_code == "NO_OPTIMIZATION"
    services.run_optimization_for(db.id, QUICK)
    n = services.get_best_alternative(db.id).short_name
    r = ex.execute("t", "run_resource_scenarios", args)
    assert r.status.value == "ok"
    assert [s["name"] for s in r.data["scenarios"]] == ["+1 operatör", f"Yeni yerleşim ({n})", f"+1 operatör, yeni yerleşim ({n})"]
    assert r.data["scenarios"][0]["layout_change"] is None
    saved = services.get_latest_scenario_experiment(db.id)[1]
    assert r.data["scenarios"][1]["layout_change"] == saved.outcomes[1].layout_change.model_dump(mode="json")
    assert "workstations" not in str(r.data)                                     # model yanıtına yerleşim dökülmez
