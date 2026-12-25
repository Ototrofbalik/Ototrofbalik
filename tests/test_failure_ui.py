"""Makine arızası formu ve ekranları (AppTest): boş alan "bozulmaz" demektir, değerler projeye kaydedilir, sayılar motordan gelir."""
from __future__ import annotations

import pytest

from backend import services
from backend.analytics.bottleneck import analyze_bottlenecks
from backend.analytics.machine_failures import (
    OUTDATED,
    SINGLE_RUN,
    describe,
    total_failures,
)
from backend.schemas import (
    MachineFailure,
    OptimizationConfig,
    ResourceScenario,
    ScenarioExperimentConfig,
    VehicleType,
)
from tests import test_scenario_ui as ui

app = ui.app
PID = ui.PID
HOUR = 3600.0
DRILL = MachineFailure(mtbf_s=2 * HOUR, mttr_s=1800)
EVERY, REPAIR = "Drilling: kaç saatte bir bozulur", "Drilling: tamir kaç dakika sürer"
RUN = "Simülasyonu çalıştır"


@pytest.fixture()
def sim_page(app):
    ui._page(app, "Simulation")
    return app


def _field(at, label):
    return next(n for n in at.number_input if n.label == label)


def _failure_fields(at) -> dict[str, float | None]:
    return {n.label: n.value for n in at.number_input if n.key.startswith("mf_")}


def _enter(at, hours, minutes):
    _field(at, EVERY).set_value(hours)
    _field(at, REPAIR).set_value(minutes)
    ui._click(at, label=RUN)


def _project():
    return services.get_project(PID)


def _frames(at) -> list[set[str]]:
    return [set(d.value.columns) for d in at.dataframe]


def _titles(at) -> list[str]:
    return [m.label for m in at.metric]


def test_fields_start_empty_for_machines_only(sim_page):
    fields = _failure_fields(sim_page)
    names = {w.name: w.kind.value for w in _project().layout.workstations}
    asked = {label.split(":")[0] for label in fields}
    assert asked == {n for n, kind in names.items() if kind not in ("raw_material", "shipping", "warehouse", "operator_area")}
    assert len(fields) == 2 * len(asked) and set(fields.values()) == {None}                # örnek değer yazılmaz, yalnız gri ipucu
    assert all(n.placeholder.startswith("ör. ") for n in sim_page.number_input if n.key.startswith("mf_"))
    assert "Boş bırakılan makine hiç bozulmaz" in ui._text(sim_page)


def test_empty_fields_run_without_breakdowns_and_show_no_zeros(sim_page):
    ui._click(sim_page, label=RUN)
    sim = services.get_latest_sim(PID)
    assert not sim_page.error and sim.config.failures == {} and _project().sim_config.failures == {}
    text = " ".join([ui._text(sim_page), *_titles(sim_page), *(" ".join(c) for c in _frames(sim_page)),
                     *(str(v) for d in sim_page.dataframe for v in d.value.to_numpy().ravel())])
    assert "Arızada" not in text and "Arıza sayısı" not in text and "tamir bekleme" not in text.lower()
    assert "arıza" in next(i.value for i in sim_page.info).split("\n")[0]                   # modellenmeyenler satırı


def test_entered_values_are_saved_used_and_shown(sim_page):
    _enter(sim_page, 2.0, 30.0)
    assert not sim_page.error and _project().sim_config.failures == {"drill": DRILL}
    assert len(services.list_layout_versions(PID)) == 1
    sim = services.get_latest_sim(PID)
    assert sim.config.failures == {"drill": DRILL}
    row = next(s for s in sim.stations if s.station_id == "drill")
    frame = next(d.value for d in sim_page.dataframe if "Arızada (%)" in d.value.columns)
    shown = frame[frame["Kod"] == "drill"].iloc[0]
    assert shown["Arızada (%)"] == round(row.down_share * 100, 1) > 0 and shown["Arıza sayısı"] == row.failures > 0
    metrics = {m.label: m.value for m in sim_page.metric}
    assert metrics["Arıza sayısı"] == f"{total_failures(sim):g}"
    assert metrics["Arızada geçen makine saati"] == f"{row.down_share * 8:.1f}" and SINGLE_RUN in ui._text(sim_page)
    others = frame[frame["Kod"] != "drill"]                                                    # değeri girilmeyene "0 arıza" denmez
    assert others["Arızada (%)"].isna().all() and others["Arıza sayısı"].isna().all()
    first = next(i.value for i in sim_page.info).split("\n")[0]
    assert "araç arızası" in first and "arıza," not in first.replace("araç arızası,", "")
    assert _failure_fields(sim_page)[EVERY] == 2 and _failure_fields(sim_page)[REPAIR] == 30     # form kayıtlı değerle açık kalır
    assert "Ürün başına tamir bekleme" in " ".join(str(v) for d in sim_page.dataframe for v in d.value.to_numpy().ravel())


@pytest.mark.parametrize(("hours", "minutes", "missing"), [(2.0, None, "tamir kaç dakika sürer"), (None, 30.0, "kaç saatte bir bozulur")])
def test_half_entered_value_is_named_and_nothing_is_saved_or_run(sim_page, hours, minutes, missing):
    _enter(sim_page, hours, minutes)
    assert [e.value for e in sim_page.error] == [f"Drilling: \"{missing}\" boş. İki değeri birlikte girin ya da ikisini de boş bırakın."]
    assert _project().sim_config.failures == {} and services.list_simulation_runs(PID) == []


@pytest.mark.parametrize("button", [{"label": RUN}, {"key": "top_sim"}], ids=["sayfadaki", "üst çubuktaki"])
def test_both_run_buttons_use_the_values_on_the_page(sim_page, button):
    """Değerleri yazıp üstteki mavi düğmeye basan da onlarla çalıştırır; ekranda duran değer sessizce atlanmaz."""
    fields = [n for n in sim_page.number_input if n.key.startswith(("sim_", "mf_"))]
    assert len(fields) > 8 and all(not n.proto.form_id for n in fields)       # formdaki alan yalnız formun düğmesiyle gönderilir
    _field(sim_page, EVERY).set_value(2.0)
    ui._click(sim_page, **button)
    assert "tamir kaç dakika sürer" in " ".join(e.value for e in sim_page.error)
    assert services.list_simulation_runs(PID) == [] and _project().sim_config.failures == {}
    _field(sim_page, REPAIR).set_value(30.0)
    sim_page.number_input(key="sim_seed").set_value(7)
    ui._click(sim_page, **button)
    sim = services.get_latest_sim(PID)
    assert _project().sim_config.failures == sim.config.failures == {"drill": DRILL} and sim.seed == 7
    assert len(services.list_simulation_runs(PID)) == 1 and _project().sim_config.seed == 42      # seed yalnız o koşunun


def test_zero_repair_time_is_refused(sim_page):
    _enter(sim_page, 2.0, 0.0)
    assert len(sim_page.error) == 1 and "Drilling" in sim_page.error[0].value and "0'dan büyük" in sim_page.error[0].value
    assert _project().sim_config.failures == {} and services.list_simulation_runs(PID) == []


def test_clearing_both_fields_removes_the_station(sim_page):
    _enter(sim_page, 2.0, 30.0)
    _enter(sim_page, None, None)
    assert not sim_page.error and _project().sim_config.failures == {}
    assert services.get_latest_sim(PID).config.failures == {} and not any("Arızada (%)" in c for c in _frames(sim_page))


def test_form_follows_values_saved_elsewhere(sim_page):
    """Asistan önerisi onaylanınca açık duran formdaki eski (boş) alanlar yeni değerin üstüne yazmamalı."""
    services.save_failures(PID, {"drill": DRILL})
    sim_page.run()
    assert _failure_fields(sim_page)[EVERY] == 2 and _failure_fields(sim_page)[REPAIR] == 30
    ui._click(sim_page, label=RUN)
    assert _project().sim_config.failures == {"drill": DRILL}


def test_other_settings_stay_with_the_run(sim_page):
    before = _project().sim_config
    sim_page.number_input(key="sim_seed").set_value(7)
    _enter(sim_page, 2.0, 30.0)
    assert services.get_latest_sim(PID).seed == 7
    assert _project().sim_config == before.model_copy(update={"failures": {"drill": DRILL}})


def test_results_of_old_values_are_marked(app):
    """Değerler sonradan değişirse simülasyon ve senaryo sayfası eski sonucu eski olarak gösterir."""
    services.run_simulation_for(PID)
    services.run_scenario_experiment_for(PID, ScenarioExperimentConfig(replications=2, scenarios=[
        ResourceScenario(id="op", name="+1 operatör", vehicle_delta={VehicleType.OPERATOR: 1})]))
    stale = "arıza değerleri değişti"
    app.run()
    assert stale not in " ".join(w.value for w in app.warning)
    services.save_failures(PID, {"drill": DRILL})
    app.run()
    assert stale in " ".join(w.value for w in app.warning)
    assert describe(_project().layout, {"drill": DRILL}) in ui._text(app)                      # form hangi değerlerle koşacağını söyler
    for page in ("Dashboard", "Digital Twin", "Simulation"):
        ui._page(app, page)
        assert stale in " ".join(w.value for w in app.warning), page
    ui._click(app, label=RUN)
    assert stale not in " ".join(w.value for w in app.warning)


def test_scenario_page_says_that_machines_never_break(app):
    assert "Makineler hiç bozulmaz kabul edilir" in ui._text(app)


def test_the_result_that_must_be_rerun_is_named(app):
    """Eski değerlerle kalan hangisiyse o söylenir: önce ikisi de eski, sonra yalnız optimizasyon, en son yalnız simülasyon."""
    def warnings() -> list[str]:
        """Sayfanın uyarıları; alttaki karşılaştırma tablosunun kendi notu ("model değişikliğini de içerir") ayrıdır."""
        return [w.value for w in app.warning if "arıza" in w.value and "model değişikliğini" not in w.value]

    def warned(page: str) -> list[str]:
        ui._page(app, page)
        return warnings()

    opt = OptimizationConfig(iterations=30, seed=1)
    services.run_simulation_for(PID)
    services.run_optimization_for(PID, opt)
    assert warned("Optimization") == [] and warned("Digital Twin") == []
    services.save_failures(PID, {"drill": DRILL})
    old = "Makine arıza değerleri değişti; bu sonuç eski değerlerle hesaplandı. {} yeniden çalıştırın."
    assert warned("Optimization") == [old.format("Optimizasyonu")]
    assert warned("Digital Twin") == [old.format("Simülasyonu")]
    assert warned("Layout Designer") == [] and old.format("Simülasyonu") in ui._text(app)       # altındaki KPI tablosunun üstünde yazar
    services.run_simulation_for(PID)
    ui._page(app, "Layout Designer")
    assert OUTDATED not in ui._text(app)
    assert warned("Optimization") == [old.format("Optimizasyonu")]
    assert old.format("Optimizasyonu") in warned("Scenario Comparison")
    assert warned("Digital Twin") == []
    pick = app.selectbox(key="twin_scn")
    pick.set_value(pick.options[1]).run()
    assert warnings() == [old.format("Optimizasyonu")]
    services.save_failures(PID, {})
    services.run_optimization_for(PID, opt)
    assert warned("Simulation") == [old.format("Simülasyonu")]
    [only] = warned("Optimization")
    assert "karşılaştırılamaz: koşuların makine arızası değerleri farklı" in only


def test_optimization_page_does_not_quote_an_experiment_run_with_old_values(app):
    services.run_optimization_for(PID, OptimizationConfig(iterations=30, seed=1))
    services.run_scenario_experiment_for(PID, ScenarioExperimentConfig(replications=2, scenarios=[ResourceScenario(
        id="lay", name="Yeni yerleşim", layout=services.get_best_alternative(PID).layout, layout_label="Alt 1")]))
    ui._page(app, "Optimization")
    assert "2 tekrarlı denemede" in ui._text(app)
    services.save_failures(PID, {"drill": DRILL})
    app.run()
    assert "tekrarlı denemede" not in ui._text(app) and "yeni yerleşimi deneyin" in ui._text(app)


def test_reports_page_names_the_outdated_results_before_a_report_is_made(app):
    services.run_simulation_for(PID)
    services.run_optimization_for(PID, OptimizationConfig(iterations=30, seed=1))
    services.run_scenario_experiment_for(PID, ScenarioExperimentConfig(replications=2, scenarios=[
        ResourceScenario(id="op", name="+1 operatör", vehicle_delta={VehicleType.OPERATOR: 1})]))

    def warned() -> list[str]:
        ui._page(app, "Reports")
        return [w.value for w in app.warning if w.value.startswith("Makine arıza")]

    assert warned() == []
    services.save_failures(PID, {"drill": DRILL})
    line = "Makine arıza değerleri değişti. Eski değerlerle hesaplanan: {}. Rapordan önce yeniden çalıştırın."
    assert warned() == [line.format("simülasyon, optimizasyon, senaryolar")]
    services.run_simulation_for(PID)
    assert warned() == [line.format("optimizasyon, senaryolar")]


def test_dashboard_twin_and_event_log_show_breakdowns(app):
    services.save_failures(PID, {"drill": MachineFailure(mtbf_s=2 * HOUR, mttr_s=HOUR)})
    services.run_simulation_for(PID)
    ui._page(app, "Dashboard")
    sim = services.get_latest_sim(PID)
    top = analyze_bottlenecks(sim)["ranking"][0]
    assert top["station_id"] == "drill" and f"arızada %{top['down_share'] * 100:.1f}" in ui._text(app)
    events = next(d.value for d in app.dataframe if "Olay" in d.value.columns)
    assert not any("machine_" in str(v) or "resumed" in str(v) for v in events["Olay"])
    pick = app.multiselect(key="ev_types")
    pick.set_value(["machine_failed", "machine_repaired", "process_resumed"]).run()
    events = next(d.value for d in app.dataframe if "Olay" in d.value.columns)
    assert set(events["Olay"]) == {"Makine bozuldu", "Tamir bitti", "İşleme devam edildi"}
    ui._page(app, "Digital Twin")
    assert not app.error
