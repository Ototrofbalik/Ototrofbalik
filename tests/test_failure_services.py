"""Arıza değerlerinin kaydı, API, içe/dışa aktarma ve asistan: değerler projede bir kez durur, her koşu onları kullanır."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import services
from backend.agent.tool_executor import ToolExecutor
from backend.agent.tool_registry import ToolContext
from backend.analytics.machine_failures import OUTDATED, read_entries, to_entry
from backend.database import configure_database
from backend.database.session import session_scope
from backend.schemas import MachineFailure, OptimizationConfig, ScenarioExperimentConfig, ToolStatus

HOUR = 3600.0
DRILL = {"drill": MachineFailure(mtbf_s=2 * HOUR, mttr_s=1800)}


@pytest.fixture
def db(tmp_path):
    configure_database(f"sqlite:///{tmp_path / 'f.db'}")
    yield services.ensure_demo_project()
    configure_database("sqlite:///:memory:")


def stored(pid: str):
    return services.get_project(pid).sim_config.failures


# ------------------------------------------------------------------ kayıt
def test_saving_values_changes_nothing_else_and_every_run_uses_them(db):
    _, before = services.run_simulation_for(db.id)
    services.save_failures(db.id, DRILL)
    after = services.get_project(db.id)
    assert after.sim_config.failures == DRILL
    assert after.model_copy(update={"sim_config": db.sim_config}) == db                       # yerleşim, ürün, maliyet aynı
    assert after.sim_config.model_copy(update={"failures": {}}) == db.sim_config
    assert len(services.list_layout_versions(db.id)) == 1
    assert services.get_latest_sim(db.id) == before and before.config.failures == {}          # eski sonuç kendi girdisini saklar
    run_id, sim = services.run_simulation_for(db.id)
    assert sim.config.failures == DRILL and "arıza" not in sim.not_modelled
    assert services.get_simulation(run_id) == sim                                             # arıza olayları da kaydedilir
    _, exp = services.run_scenario_experiment_for(db.id, ScenarioExperimentConfig(
        replications=2, scenarios=services.suggest_resource_scenarios(db.id)))
    _, opt = services.run_optimization_for(db.id, OptimizationConfig(iterations=30, seed=1))
    assert all(r.config.failures == DRILL for r in [exp.baseline.sim, *(o.sim for o in exp.outcomes), opt.baseline_sim,
                                                    *(a.sim for a in opt.alternatives)])
    services.save_failures(db.id, {})
    assert stored(db.id) == {} and services.run_simulation_for(db.id)[1].kpis == before.kpis


def test_unknown_station_or_project_is_refused_and_nothing_is_saved(db):
    services.save_failures(db.id, DRILL)
    with pytest.raises(services.InvalidInputError, match="matkap"):
        services.save_failures(db.id, {**DRILL, "matkap": DRILL["drill"]})
    with pytest.raises(services.NotFoundError):
        services.save_failures("yok", DRILL)
    assert stored(db.id) == DRILL


def test_metrics_table_keeps_the_station_failure_numbers(db):
    services.save_failures(db.id, DRILL)
    run_id, sim = services.run_simulation_for(db.id)
    drill = next(s for s in sim.stations if s.station_id == "drill")
    with session_scope() as s:
        rows = dict(s.execute(text("select name, value from simulation_metrics where run_id = :r and subject = 'drill'"),
                              {"r": run_id}).all())
    assert drill.failures > 0 and (rows["failures"], rows["down_share"]) == (drill.failures, pytest.approx(drill.down_share))


def test_project_saved_before_failures_opens(db):
    with session_scope() as s:
        s.execute(text("update projects set sim_config = json_remove(sim_config, '$.failures')"))
        assert "failures" not in s.execute(text("select sim_config from projects")).scalar_one()
    assert services.get_project(db.id) == db
    services.save_failures(db.id, DRILL)
    assert stored(db.id) == DRILL


def test_removed_station_does_not_block_the_project(db):
    """Değeri olan istasyon yerleşimden silinirse koşu durmaz; dikkate alınmadığı sonuçta yazar."""
    from backend.layout.editing import clone_layout

    services.save_failures(db.id, {"qc": DRILL["drill"]})
    p = services.get_project(db.id)
    without = clone_layout(p.layout, "v2", "v2")
    without.workstations = [w for w in without.workstations if w.id != "qc"]
    services.save_project(p.model_copy(update={"layout": without, "products": [p.products[0].model_copy(update={
        "route": [s for s in p.products[0].route if s.station_id != "qc"]})]}))
    _, sim = services.run_simulation_for(db.id)
    assert sim.not_modelled[0] == "arıza" and any("hesaba katılmadı: qc" in n for n in sim.notes)


# ------------------------------------------------------------------ içe / dışa aktarma
def test_json_and_excel_round_trip_keep_the_values(db):
    services.save_failures(db.id, DRILL)
    a = services.import_project_json(services.export_project_json(db.id))
    b = services.import_project_excel(services.export_project_excel(db.id))
    assert a.id != db.id and stored(a.id) == stored(b.id) == DRILL


# ------------------------------------------------------------------ API
def test_failures_over_the_api(db):
    from backend.main import app

    c, url = TestClient(app), f"/projects/{db.id}/failures"
    r = c.put(url, json={"drill": {"mtbf_s": 7200, "mttr_s": 1800}})
    assert r.status_code == 200 and r.json() == {"drill": {"mtbf_s": 7200, "mttr_s": 1800}}
    assert c.get(f"/projects/{db.id}").json()["sim_config"]["failures"] == r.json()
    r = c.post(f"/projects/{db.id}/simulations").json()["result"]
    assert r["config"]["failures"]["drill"]["mttr_s"] == 1800 and any(s["failures"] > 0 for s in r["stations"])
    for bad in ({"drill": {"mtbf_s": 7200}}, {"drill": {"mtbf_s": 0, "mttr_s": 60}}, {"drill": {"mtbf_s": 7200, "mttr_s": -1}}):
        assert c.put(url, json=bad).status_code == 422
    r = c.put(url, json={"yok": {"mtbf_s": 7200, "mttr_s": 1800}})
    assert r.status_code == 422 and r.json()["detail"] == "Arıza değeri girilen istasyon bu yerleşimde yok: yok."
    assert c.put("/projects/yok/failures", json={}).status_code == 404
    assert stored(db.id) == DRILL                                                             # reddedilenler bir şey değiştirmedi


# ------------------------------------------------------------------ asistan
@pytest.fixture
def ex(db, tmp_path):
    return ToolExecutor(ToolContext(project_id=db.id, artifact_dir=tmp_path))


def test_assistant_can_only_propose_failure_values(ex, db):
    r = ex.execute("t", "update_workstation", {"station_id": "drill", "mtbf_hours": 2, "mttr_minutes": 30})
    assert r.status == ToolStatus.NEEDS_APPROVAL and stored(db.id) == {}                      # onaysız hiçbir şey değişmez
    assert "Drilling 2 saatte bir, tamir 30 dakika" in r.data["description"]
    ok = ex.approve_change(r.pending_change_id)
    assert ok.status == ToolStatus.OK and ok.data["applied"] is True and stored(db.id) == DRILL
    assert len(services.list_layout_versions(db.id)) == 1                                     # arıza yeni yerleşim sürümü açmaz
    r = ex.execute("t", "update_workstation", {"station_id": "cut", "mtbf_hours": 8, "mttr_minutes": 45})
    ex.approve_change(r.pending_change_id)
    assert stored(db.id) == {**DRILL, "cut": MachineFailure(mtbf_s=8 * HOUR, mttr_s=2700)}    # diğer istasyonun değeri durur


def test_failure_values_and_other_changes_can_be_approved_together(ex, db):
    r = ex.execute("t", "update_workstation", {"station_id": "drill", "capacity": 2, "mtbf_hours": 2, "mttr_minutes": 30})
    assert ex.approve_change(r.pending_change_id).data["version"] == 2
    assert stored(db.id) == DRILL and services.get_layout(db.id).station("drill").capacity == 2


@pytest.mark.parametrize("args", [{"mtbf_hours": 2}, {"mttr_minutes": 30}, {"mtbf_hours": 0, "mttr_minutes": 30},
                                  {"mtbf_hours": 0.001, "mttr_minutes": 30}, {"mtbf_hours": 2, "mttr_minutes": -5}])
def test_assistant_cannot_queue_half_or_meaningless_values(ex, db, args):
    r = ex.execute("t", "update_workstation", {"station_id": "drill", **args})
    assert r.status in (ToolStatus.ERROR, ToolStatus.REJECTED) and r.pending_change_id is None and not ex.pending_changes()
    assert len(args) == 2 or "birlikte verilmeli" in r.error                          # hangi eksiği soracağını bilir
    assert stored(db.id) == {}


def test_assistant_unknown_station_is_rejected(ex, db):
    r = ex.execute("t", "update_workstation", {"station_id": "matkap", "mtbf_hours": 2, "mttr_minutes": 30})
    assert r.status == ToolStatus.REJECTED and r.pending_change_id is None and stored(db.id) == {}


def test_assistant_runs_use_the_projects_current_values(ex, db):
    """Oturum ayarı arızadan önce yapılmış olsa da koşu projedeki güncel değerleri kullanır; sonuç arızayı adıyla verir."""
    ex.execute("t", "configure_simulation", {"seed": 5})
    services.save_failures(db.id, DRILL)
    r = ex.execute("t", "run_simpy_simulation", {})
    sim = services.get_simulation(r.data["run_id"])
    assert sim.config.failures == DRILL and sim.seed == 5
    drill = next(s for s in r.data["stations"] if s["station_id"] == "drill")
    assert drill["failures"] > 0 and drill["down_share"] > 0 and any("Makine arızaları" in n for n in r.data["notes"])
    r = ex.execute("t", "run_resource_scenarios", {"replications": 2, "scenarios": [{"station_id": "drill", "machine_delta": 1}]})
    assert any("Makine arızaları" in n for n in r.data["notes"])
    assert services.get_latest_scenario_experiment(db.id)[1].baseline.sim.config.failures == DRILL


def test_assistant_is_told_when_a_saved_result_used_other_values(ex, db):
    """Değerler değişince asistan eski koşunun sayısını güncel sonuç gibi aktarmasın."""
    def warnings(task: str) -> list[str | None]:
        calls = [("get_simulation_metrics", {}), ("get_simulation_metrics", {"run_id": first}), ("analyze_bottlenecks", {}),
                 ("compare_scenarios", {}), ("compare_scenarios", {"baseline_run_id": first, "scenario_run_id": first}),
                 ("calculate_savings", {})]
        results = [ex.execute(task, name, args) for name, args in calls]
        assert all(r.status == ToolStatus.OK for r in results)
        return [r.data.get("warning") for r in results]

    first, _ = services.run_simulation_for(db.id)
    services.run_optimization_for(db.id, OptimizationConfig(iterations=30, seed=1))
    assert warnings("önce") == [None] * 6
    services.save_failures(db.id, DRILL)
    old = f"{OUTDATED} Yeniden çalıştırın."
    assert warnings("değişince") == [old] * 6
    services.run_simulation_for(db.id)
    assert warnings("koşunca") == [None, old, None, old, old, old]                            # ilk koşu ve optimizasyon hâlâ eski


@pytest.mark.parametrize(("hours", "minutes"), [(1.1, 4.1), (8.2, 0.7), (40, 45)])
def test_the_same_value_is_stored_whichever_way_it_is_entered(ex, db, hours, minutes):
    """1,1 * 3600 = 3960,0000000000005. Kayıt bu farkı taşırsa formu değiştirmeden çalıştırmak eski sonuçları "eski değerlerle" gösterir."""
    layout = db.layout
    typed = read_entries(layout, {"cut": (hours, minutes)})
    through_api = MachineFailure.model_validate_json(f'{{"mtbf_s": {hours * 3600!r}, "mttr_s": {minutes * 60!r}}}')
    r = ex.execute("t", "update_workstation", {"station_id": "cut", "mtbf_hours": hours, "mttr_minutes": minutes})
    ex.approve_change(r.pending_change_id)
    assert stored(db.id) == typed == {"cut": through_api}
    in_seconds = {"cut": MachineFailure(mtbf_s=230, mttr_s=125)}                              # (230 / 3600) * 3600 = 229,99999999999997
    for saved in (stored(db.id), in_seconds):
        assert read_entries(layout, {i: to_entry(f) for i, f in saved.items()}) == saved


def test_a_tiny_repair_time_never_becomes_an_unreadable_zero():
    f = MachineFailure(mtbf_s=HOUR, mttr_s=1e-9)
    assert 0 < f.mttr_s < 1e-5 and MachineFailure.model_validate(f.model_dump()) == f     # 0 saklansaydı proje bir daha açılamazdı


def test_system_prompt_forbids_guessing_failure_values():
    from backend.agent.system_prompt import build_system_prompt

    text_ = build_system_prompt()
    assert "mtbf_hours" in text_ and "tahmin etme" in text_
    assert "warning" in text_ and "güncel diye aktarma" in text_
