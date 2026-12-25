"""Kaynak senaryosu deneyi: eşleştirilmiş istatistik, CRN, hata yolları, servis, API ve agent aracı."""
from __future__ import annotations

from math import sqrt
from statistics import mean, stdev

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from backend import services
from backend.database import configure_database
from backend.database.session import session_scope
from backend.demo.demo_factory import build_demo_project
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import ResourceScenario, ScenarioExperimentConfig, VehicleType
from backend.simulation.engine import SimulationError, run_simulation
from backend.simulation.experiments import (
    apply_scenario,
    paired_deltas,
    run_scenario_experiment,
    scenario_name,
    suggest_scenarios,
)

OP, FK, AGV = VehicleType.OPERATOR, VehicleType.FORKLIFT, VehicleType.AGV


def sc(i="s1", v=None, m=None) -> ResourceScenario:
    return ResourceScenario(id=i, name=i, vehicle_delta=v or {}, station_capacity_delta=m or {})


@pytest.fixture(scope="module")
def demo():
    p = build_demo_project()
    return p, compute_routes(p.layout, derive_flow_edges(p))


@pytest.fixture(scope="module")
def exp(demo):
    p, routes = demo
    return run_scenario_experiment(p, routes, ScenarioExperimentConfig(
        replications=8, scenarios=[sc("op", {OP: 1}), sc("fk", {FK: 1}), sc("drill", m={"drill": 1}), sc("lessop", {OP: -1})]))


def test_outcomes_equal_independent_simulations(demo, exp):
    """Deney sonucu, senaryonun elle kurulmuş proje kopyasıyla birebir aynı olmalı."""
    p, routes = demo
    cfg = p.sim_config.model_copy(update={"replications": 8, "processing_variability": "triangular(±%20)"})
    assert exp.baseline.kpis == run_simulation(p, routes, cfg).kpis
    res = [r.model_copy(update={"count": 3}) if r.vehicle == OP else r for r in cfg.resources]
    assert exp.outcomes[0].kpis == run_simulation(p, routes, cfg.model_copy(update={"resources": res})).kpis
    lay = p.layout.model_copy(update={"workstations": [
        w.model_copy(update={"capacity": 2}) if w.id == "drill" else w for w in p.layout.workstations]})
    assert exp.outcomes[2].kpis == run_simulation(p.model_copy(update={"layout": lay}), routes, cfg).kpis


def test_paired_interval_by_hand(exp):
    b = [k.throughput_per_hour for k in exp.baseline.sim.replication_kpis]
    s = [k.throughput_per_hour for k in exp.outcomes[0].sim.replication_kpis]
    d = [y - x for x, y in zip(b, s, strict=True)]
    half = 2.364624 * stdev(d) / sqrt(8)           # t(0.975; 7)
    x = exp.outcomes[0].delta("throughput_per_hour")
    assert (x.mean, x.lo, x.hi) == (pytest.approx(mean(d)), pytest.approx(mean(d) - half, rel=1e-5),
                                    pytest.approx(mean(d) + half, rel=1e-5))
    assert x.significant and x.better is True
    assert x.pct == pytest.approx(mean(d) / mean(b) * 100)


def test_operator_is_the_real_constraint_in_demo(exp):
    """Fizik: operatör havuzu ~%94 dolu; operatör eklemek verimi artırır, azaltmak düşürür, forklift etkisizdir."""
    d = {o.scenario.id: o.delta("throughput_per_hour") for o in exp.outcomes}
    assert d["op"].better is True and d["lessop"].better is False
    assert not d["fk"].significant and d["fk"].better is None
    assert exp.ranking[0] == "op" and exp.ranking[-1] == "lessop"
    assert any("operatör doluluğu" in f for f in exp.findings)
    assert any("anlamlı fark yok" in f and "fk" in f for f in exp.findings)


def test_totals_that_scale_with_output_are_not_judged(exp):
    """+1 operatör daha çok ürün taşır => toplam mesafe artar; bu 'kötüleşme' sayılmaz."""
    d = exp.outcomes[0].delta("total_travel_distance_m")
    assert d.significant and d.mean > 0 and d.better is None


def test_findings_name_the_leaner_option_and_useless_machine(demo):
    p, routes = demo
    e = run_scenario_experiment(p, routes, ScenarioExperimentConfig(
        replications=8, scenarios=suggest_scenarios(p, run_simulation(p, routes))))
    t = {o.scenario.name: o.delta("throughput_per_hour") for o in e.outcomes}
    both, op, drill = t["+1 operatör, +1 makine (Drilling)"], t["+1 operatör"], t["+1 makine (Drilling)"]
    assert both.mean > op.mean >= 0.8 * both.mean and not (drill.significant and drill.mean > 0)
    lean = next(f for f in e.findings if f.startswith("Daha az değişiklikle"))
    assert "+1 operatör tek başına" in lean and f"%{op.mean / both.mean * 100:.0f} " in lean
    assert "Darboğaz görünen Drilling istasyonuna tek başına makine eklemek verimi artırmıyor." in e.findings


def test_project_is_not_mutated_and_no_events_stored(demo, exp):
    p, _ = demo
    assert p == build_demo_project()
    assert all(not o.sim.events for o in [exp.baseline, *exp.outcomes])


def test_identical_runs_have_zero_insignificant_delta(exp):
    for d in paired_deltas(exp.baseline.sim, exp.baseline.sim):
        assert d.mean == 0 and not d.significant and d.better is None


def test_invalid_scenarios_are_rejected(demo):
    p, routes = demo
    with pytest.raises(ValidationError):
        ResourceScenario(id="x", name="boş", vehicle_delta={OP: 0})
    with pytest.raises(ValidationError):
        ScenarioExperimentConfig(scenarios=[sc(v={OP: 1})], replications=1)
    for bad, msg in ((sc(v={AGV: 1}), "AGV"), (sc(v={OP: -3}), "olamaz"), (sc(m={"yok": 1}), "bilinmeyen istasyon"),
                     (sc(m={"drill": -1}), "makine adedi 0")):
        with pytest.raises(SimulationError, match=msg):
            apply_scenario(p, bad)
    with pytest.raises(SimulationError, match="benzersiz"):
        run_scenario_experiment(p, routes, ScenarioExperimentConfig(scenarios=[sc(v={OP: 1}), sc(v={OP: 2})]))
    # 2 operatörden 2 (1 forkliftten 1) eksiltince çalışamaz: hangi senaryo, ne eksik — kullanıcı diliyle
    for d, msg in (({OP: -2}, "Senaryo 's1'.*(Operatör isteyen istasyonlar|için operatör gerekiyor)"),
                   ({FK: -1}, "Senaryo 's1'.*Raw Material -> Cutting taşıması için forklift gerekiyor")):
        with pytest.raises(SimulationError, match=msg) as err:
            run_scenario_experiment(p, routes, ScenarioExperimentConfig(scenarios=[sc(v=d)]))
        assert not any(w in str(err.value) for w in ("requires_operator", "count", "vehicle", "SimulationError"))


def test_suggestions_and_names(demo):
    p, routes = demo
    assert [s.vehicle_delta for s in suggest_scenarios(p)] == [{OP: 1}, {FK: 1}]
    s = suggest_scenarios(p, run_simulation(p, routes))
    assert [x.name for x in s] == ["+1 operatör", "+1 forklift", "+1 makine (Drilling)", "+1 operatör, +1 makine (Drilling)"]
    assert scenario_name(p, {OP: -1}, {"cut": 2}) == "-1 operatör, +2 makine (Cutting)"


# ------------------------------------------------------------------ servis / API / agent
@pytest.fixture
def db(tmp_path):
    configure_database(f"sqlite:///{tmp_path / 'x.db'}")
    return services.ensure_demo_project()


def test_service_persists_and_keeps_baseline_run(db):
    run_id, base = services.run_simulation_for(db.id)
    assert services.get_latest_scenario_experiment(db.id) is None
    eid, e = services.run_scenario_experiment_for(db.id, ScenarioExperimentConfig(scenarios=[sc(v={OP: 1})], replications=2))
    assert services.get_latest_scenario_experiment(db.id) == (eid, e)
    assert [r["id"] for r in services.list_simulation_runs(db.id)] == [run_id]
    assert services.get_latest_sim(db.id).kpis == base.kpis
    assert services.get_project(db.id).sim_config == db.sim_config
    with pytest.raises(services.NotFoundError):
        services.get_latest_scenario_experiment("yok")


def test_database_of_previous_version_opens_and_gets_the_new_table(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    configure_database(url)
    p = services.ensure_demo_project()
    with session_scope() as s:                                    # önceki sürümde bu tablo yoktu
        s.execute(text("DROP TABLE scenario_experiments"))
    configure_database(url)
    assert services.get_latest_scenario_experiment(p.id) is None
    eid, exp = services.run_scenario_experiment_for(p.id, ScenarioExperimentConfig(scenarios=[sc(v={OP: 1})], replications=2))
    assert services.get_latest_scenario_experiment(p.id) == (eid, exp)


def test_saved_simulation_roundtrips_empty_travel(db):
    run_id, base = services.run_simulation_for(db.id)
    assert services.get_simulation(run_id) == base and base.empty_routes


def test_api_endpoints(db):
    from backend.main import app

    with TestClient(app) as c:
        url = f"/projects/{db.id}/resource-scenarios"
        prefix = "" if c.get(f"{url}/suggested").status_code == 200 else "/api"
        sug = c.get(f"{prefix}{url}/suggested").json()
        assert len(sug) == 2
        assert c.get(f"{prefix}{url}/latest").status_code == 404
        r = c.post(f"{prefix}{url}", json={"scenarios": sug[:1], "replications": 2})
        assert r.status_code == 201 and r.json()["result"]["ranking"] == ["sc-1"]
        assert c.get(f"{prefix}{url}/latest").json() == r.json()["result"]
        bad = {"scenarios": [{"id": "a", "name": "a", "vehicle_delta": {"agv": 1}}], "replications": 2}
        assert c.post(f"{prefix}{url}", json=bad).status_code == 422


def test_agent_tool(db, tmp_path):
    from backend.agent.tool_executor import ToolExecutor
    from backend.agent.tool_registry import ToolContext, _report_ctx

    ex = ToolExecutor(ToolContext(project_id=db.id, artifact_dir=tmp_path))
    r = ex.execute("t", "run_resource_scenarios", {"replications": 2, "scenarios": [
        {"operator_delta": 1}, {"station_id": "drill", "machine_delta": 1}]})
    assert r.status.value == "ok"
    saved = services.get_latest_scenario_experiment(db.id)[1]
    assert [s["name"] for s in r.data["scenarios"]] == ["+1 operatör", "+1 makine (Drilling)"]
    assert r.data["baseline"]["throughput_per_hour"] == saved.baseline.kpis.throughput_per_hour
    assert r.data["findings"] == saved.findings
    services.run_simulation_for(db.id)
    report = _report_ctx(ex.ctx, db.id, None)[2]                               # ajan raporu da son deneyi içerir
    assert next(s["sub"] for s in report["sections"] if s.get("sub"))["bullets"] == saved.findings
    assert ex.execute("t", "run_resource_scenarios", {"scenarios": [{"machine_delta": 1}]}).error_code == "INVALID_ARGS"
    assert ex.execute("t", "run_resource_scenarios", {"scenarios": [{}]}).error_code == "INVALID_ARGS"
