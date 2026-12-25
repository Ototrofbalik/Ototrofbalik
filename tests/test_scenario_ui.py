"""Kaynak senaryoları arayüzü (AppTest): düğme gerçek deney koşar ve kaydeder; ekrandaki sayılar deneyle birebirdir."""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from backend import services
from backend.analytics.number_format import signed
from backend.database.session import configure_database
from backend.reporting import builder
from backend.schemas import OptimizationConfig
from backend.simulation.experiments import layout_effect
from frontend import state as fstate

APP = str(Path(__file__).resolve().parent.parent / "frontend" / "streamlit_app.py")
PID = "demo-project"
QUICK = OptimizationConfig(iterations=20, simulate_alternatives=False)


@pytest.fixture()
def app(tmp_path, monkeypatch):
    configure_database(f"sqlite:///{tmp_path / 'ui.db'}")
    monkeypatch.setattr(fstate, "REPORT_DIR", tmp_path / "reports")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    at = AppTest.from_file(APP, default_timeout=180)
    at.run()
    _click(at, "top_demo")
    _page(at, "Scenario Comparison")
    return at


def _click(at, key=None, label=None):
    next(b for b in at.button if (key and b.key == key) or (label and b.label == label)).click().run()
    assert not at.exception, [e.value for e in at.exception]


def _page(at, name):
    at.radio(key="page").set_value(name).run()
    assert not at.exception, [e.value for e in at.exception]


def _run(at):
    _click(at, label="Senaryoları çalıştır")


def _latest():
    return services.get_latest_scenario_experiment(PID)


def _rows(at) -> list[list[str]]:
    frame = at.table[0].value
    assert list(frame.columns) == builder.SCENARIO_COLUMNS
    return frame.values.tolist()


def _text(at) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption])


def test_runs_without_any_simulation_and_persists(app):
    assert services.list_simulation_runs(PID) == [] and _latest() is None
    picks = [c for c in app.checkbox if c.key.startswith("sc_pick_")]
    assert picks and all(c.value for c in picks)                              # öneriler işaretli gelir
    assert [b.label for b in app.button if b.label.startswith("Senaryo")] == ["Senaryoları çalıştır"]
    assert "henüz senaryo sonucu yok" in _text(app) and not app.table
    _run(app)
    assert not app.error
    exp_id, exp = _latest()
    assert exp.config.replications == 20 and len(exp.outcomes) == len(picks)
    assert services.list_simulation_runs(PID) == []                           # son simülasyon etkilenmez
    assert app.table and app.get("plotly_chart")
    _page(app, "Dashboard")
    _page(app, "Scenario Comparison")                                         # sayfaya dönünce son deney görünür
    assert _latest()[0] == exp_id and app.table


def test_shown_numbers_equal_experiment_and_unclear_is_not_judged(app):
    _click(app, "top_sim")
    _run(app)
    exp = _latest()[1]
    rows = _rows(app)
    assert rows == builder.scenario_rows(exp, services.get_layout(PID))
    by_name = {r[0]: r for r in rows}
    assert by_name["Mevcut durum"][1] == f"{exp.baseline.kpis.throughput_per_hour:.2f}".replace(".", ",")
    names = {w.id: w.name for w in services.get_layout(PID).workstations}
    for o in exp.outcomes:
        row = by_name[o.scenario.name]
        d = o.delta("throughput_per_hour")
        assert row[1] == f"{o.kpis.throughput_per_hour:.2f}".replace(".", ",")
        assert f"{d.mean:+.2f}".replace(".", ",") in row[2]
        assert row[2].startswith("belirsiz") is (not d.significant)
        assert (row[3] == "belirsiz") is (not o.delta("avg_cycle_time_s").significant)
        assert (row[4] == "belirsiz") is (not o.delta("avg_wip").significant)
        assert row[6] == names[o.sim.bottleneck_station_id]
    unclear = by_name["+1 forklift"]
    assert unclear[2].startswith("belirsiz") and unclear[3] == unclear[4] == "belirsiz"
    shown = _text(app)
    for sentence in [*exp.findings, *exp.notes]:
        assert sentence in shown


def test_custom_scenario_joins_run_without_extra_button(app):
    for c in [c for c in app.checkbox if c.key.startswith("sc_pick_")]:
        c.uncheck()
    app.number_input(key=f"sc_delta_{PID}_operator").set_value(1)
    app.number_input(key=f"sc_delta_{PID}_forklift").set_value(1)
    app.number_input(key="sc_reps").set_value(3)
    _run(app)
    assert not app.error
    exp = _latest()[1]
    assert [o.scenario.name for o in exp.outcomes] == ["+1 operatör, +1 forklift"]
    assert exp.config.replications == 3 and [r[0] for r in _rows(app)][1:] == ["+1 operatör, +1 forklift"]


def test_custom_duplicate_of_suggestion_runs_once(app):
    app.number_input(key=f"sc_delta_{PID}_operator").set_value(1)
    app.number_input(key="sc_reps").set_value(2)
    _run(app)
    names = [o.scenario.name for o in _latest()[1].outcomes]
    assert names.count("+1 operatör") == 1


def test_errors_are_plain_turkish_and_nothing_is_saved(app):
    machines = f"sc_machines_{PID}"
    app.number_input(key=machines).set_value(1)
    _run(app)
    assert [e.value for e in app.error] == ["Makine adedi farkı girdiniz; istasyonu da seçin."]
    app.selectbox(key=f"sc_station_{PID}_{services.get_layout(PID).id}").set_value("drill")
    app.number_input(key=machines).set_value(-1)
    _run(app)
    assert len(app.error) == 1 and "makine adedi 0 olamaz" in app.error[0].value
    assert "Error" not in app.error[0].value                                  # sınıf adı gösterilmez
    for c in [c for c in app.checkbox if c.key.startswith("sc_pick_")]:
        c.uncheck()
    app.number_input(key=machines).set_value(0)
    _run(app)
    assert "En az bir senaryo" in app.error[0].value
    assert _latest() is None


def test_result_belongs_to_active_layout_only(app):
    app.number_input(key="sc_reps").set_value(2)
    _run(app)
    layout = services.get_layout(PID)
    services.save_layout_version(PID, layout.model_copy(update={"id": "other-v2", "name": "Diğer"}))
    app.run()
    assert not app.table and "henüz senaryo sonucu yok" in _text(app)


def test_simulation_page_empty_travel(app):
    _page(app, "Simulation")
    assert app.checkbox(key="sim_empty").value is True
    _click(app, label="Simülasyonu çalıştır")
    k = services.get_latest_sim(PID).kpis
    metrics = {m.label: m.value for m in app.metric}
    total = k.total_travel_distance_m + k.empty_travel_distance_m
    assert metrics["Boş seyir (m)"] == f"{k.empty_travel_distance_m:.0f}" and k.empty_travel_distance_m > 0
    assert metrics["Boş seyir payı (%)"] == f"{k.empty_travel_distance_m / total * 100:.1f}"
    app.checkbox(key="sim_empty").uncheck()
    _click(app, label="Simülasyonu çalıştır")
    assert services.get_latest_sim(PID).config.empty_travel is False
    assert not any(m.label.startswith("Boş seyir") for m in app.metric)        # modellenmediyse gösterilmez
    assert any("boş seyir" in i.value for i in app.info)


def _layout_box(at):
    return next(s for s in at.selectbox if s.label == "Yerleşim")


def _only_custom(at, reps=2):
    for c in [c for c in at.checkbox if c.key.startswith("sc_pick_")]:
        c.uncheck()
    at.number_input(key="sc_reps").set_value(reps)


def test_best_layout_is_offered_and_compared_side_by_side(app):
    assert "Optimize çalıştırılınca" in _text(app) and _layout_box(app).disabled
    services.run_optimization_for(PID, QUICK)
    _click(app, "top_sim")
    name = f"Yeni yerleşim ({services.get_best_alternative(PID).short_name})"
    assert "Optimize çalıştırılınca" not in _text(app) and not _layout_box(app).disabled
    assert next(c for c in app.checkbox if c.label == name).value is True
    app.number_input(key="sc_reps").set_value(4)
    _run(app)
    assert not app.error
    exp = _latest()[1]
    rows = _rows(app)
    assert rows == builder.scenario_rows(exp, services.get_layout(PID))
    d = layout_effect(exp, services.get_best_alternative(PID).layout)
    assert signed(d.mean) in next(r for r in rows if r[0] == name)[2]
    assert any(f"{name} seçeneğine göre" in f or f"{name} seçeneği" in f or "anlamlı fark yok" in f for f in exp.findings)
    assert "yalnız üretimi gösterir" in _text(app)
    assert len(services.list_layout_versions(PID)) == 1                       # yerleşim kaydedilmez


def test_custom_scenario_can_use_any_alternative(app):
    _, o = services.run_optimization_for(PID, QUICK)
    app.run()
    other = next(a for a in o.alternatives if a.id != o.best_alternative_id)
    _only_custom(app)
    _layout_box(app).set_value(other.id)
    _run(app)                                                                  # yalnız yerleşim, adet farkı yok
    assert not app.error
    assert [x.scenario.name for x in _latest()[1].outcomes] == [f"Yeni yerleşim ({other.short_name})"]
    app.number_input(key=f"sc_delta_{PID}_operator").set_value(1)
    _run(app)
    assert not app.error
    out = _latest()[1].outcomes
    assert [x.scenario.name for x in out] == [f"+1 operatör, yeni yerleşim ({other.short_name})"]
    assert out[0].scenario.layout == other.layout and out[0].scenario.vehicle_delta


def test_custom_duplicate_of_layout_suggestion_runs_once(app):
    services.run_optimization_for(PID, QUICK)
    app.run()
    app.number_input(key="sc_reps").set_value(2)
    _layout_box(app).set_value(services.get_best_alternative(PID).id)
    _run(app)
    names = [x.scenario.name for x in _latest()[1].outcomes]
    assert len(names) == len(set(names)) and sum(n.startswith("Yeni yerleşim") for n in names) == 1


def test_result_of_an_older_optimization_is_flagged(app):
    oid, o = services.run_optimization_for(PID, QUICK)
    app.run()
    app.number_input(key="sc_reps").set_value(2)
    _run(app)
    assert not any("önceki bir optimizasyondan" in w.value for w in app.warning)
    a = next(x for x in o.alternatives if x.id == o.best_alternative_id)
    st = a.layout.workstations                                                 # aynı kimlik, başka yerleşim
    moved = a.model_copy(update={"layout": a.layout.model_copy(update={"workstations": [
        st[0].model_copy(update={"x": st[0].x + 0.1}), *st[1:]]})})
    services.save_optimization(PID, o.model_copy(update={"alternatives": [moved], "best_alternative_id": a.id}))
    app.run()
    assert any("önceki bir optimizasyondan" in w.value for w in app.warning)


def test_optimization_page_shows_effect_from_repeated_runs(app):
    services.run_optimization_for(PID, OptimizationConfig(iterations=20))
    _click(app, "top_sim")
    _page(app, "Optimization")
    assert "Scenario Comparison sayfasında yeni yerleşimi deneyin" in _text(app)
    _page(app, "Scenario Comparison")
    app.number_input(key="sc_reps").set_value(4)
    _run(app)
    _page(app, "Optimization")
    d = layout_effect(_latest()[1], services.get_best_alternative(PID).layout)
    assert (f"4 tekrarlı denemede verim farkı {signed(d.mean)} adet/saat (%95 aralık {signed(d.lo)} ile {signed(d.hi)})") in _text(app)
    assert "yeni yerleşimi deneyin" not in _text(app)


def test_optimization_without_alternatives_is_said_so(app):
    _, o = services.run_optimization_for(PID, QUICK)
    services.save_optimization(PID, o.model_copy(update={"alternatives": [], "best_alternative_id": None}))
    app.run()
    assert not app.exception and _layout_box(app).disabled
    assert "Son optimizasyon denenebilecek yeni bir yerleşim bulamadı" in _text(app)
    assert "Optimize çalıştırılınca" not in _text(app)


def test_applied_layout_is_no_longer_offered_as_new(app):
    oid, o = services.run_optimization_for(PID, QUICK)
    services.apply_optimization_alternative(PID, oid, o.best_alternative_id)   # artık mevcut durum bu yerleşim
    app.run()
    assert not any("yeni yerleşim" in c.label.lower() for c in app.checkbox) and _layout_box(app).disabled
    _page(app, "Optimization")
    assert "yeni yerleşimi deneyin" not in _text(app)


def test_runs_with_different_scope_are_not_called_an_improvement(app):
    """Biri boş seyirli, biri boş seyirsiz iki koşu: uyarı çıkar, yön ve tasarruf iddiası yapılmaz."""
    _page(app, "Simulation")
    _click(app, label="Simülasyonu çalıştır")
    app.checkbox(key="sim_empty").uncheck()
    _click(app, label="Simülasyonu çalıştır")
    _page(app, "Scenario Comparison")
    assert any("yalnız birinde boş seyir modellendi" in w.value for w in app.warning)
    assert "Tasarruf ve ROI hesaplanamadı: koşulardan yalnız birinde boş seyir modellendi." in _text(app)
    assert not any("tasarrufu" in m.label for m in app.metric)
    rows = next(d.value for d in app.dataframe if "Daha iyi" in d.value.columns).set_index("KPI")
    assert rows.loc["Verim", "Daha iyi"] == "—"


def test_optimization_page_says_single_run_and_warns_on_scope(app):
    services.run_optimization_for(PID, OptimizationConfig(iterations=20))
    _click(app, "top_sim")
    _page(app, "Optimization")
    assert "Verim değerleri tek koşudan gelir" in _text(app) and not app.warning
    _page(app, "Simulation")
    app.checkbox(key="sim_empty").uncheck()
    _click(app, label="Simülasyonu çalıştır")
    _page(app, "Optimization")
    # alt paneldeki karşılaştırma notu değil, sayfanın kendi uyarısı; tek koşu açıklamasının yerini alır
    assert any(w.value.startswith("Son optimizasyon ile son simülasyon karşılaştırılamaz: koşulardan yalnız birinde boş seyir")
               for w in app.warning)
    assert "Verim değerleri tek koşudan gelir" not in _text(app)


def test_export_button_includes_latest_experiment(app):
    app.number_input(key="sc_reps").set_value(2)
    _run(app)
    _click(app, "top_sim")
    _page(app, "Reports")
    app.multiselect(key="rep_fmt").set_value(["HTML"])
    _click(app, "rep_go")
    assert not app.error
    row = next(r for r in services.list_reports(PID) if r["kind"] == "html")
    html = Path(row["path"]).read_text(encoding="utf-8")
    assert _latest()[1].findings[0] in html and "deneyi çalıştırılmadı" not in html
