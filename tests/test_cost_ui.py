"""Maliyet formu (AppTest): yalnız denenen seçeneklerin maliyeti sorulur, boş alan hesaplanmaz, sayılar hesap modülüyle birebirdir."""
from __future__ import annotations

from backend import services
from backend.analytics.scenario_costs import NEEDS_RERUN, NOT_ENTERED, cost_columns, cost_rows, scenario_costs
from backend.reporting import builder
from tests import test_scenario_ui as ui
from tests.test_scenario_costs import before_cost_support

app = ui.app
PID = ui.PID
MARGIN, WAGE, FORKLIFT = "Ürün başına katkı payı (TRY/adet)", "Operatör (TRY/saat)", "Forklift (TRY/saat)"
HOURS = "Günlük çalışma (saat)"


def _field(at, label):
    return next(n for n in at.number_input if n.label == label)


def _fields(at) -> dict[str, float | None]:
    return {n.label: n.value for n in at.number_input if n.key.startswith("cost_")}


def _try_defaults(at, reps=4):
    at.number_input(key="sc_reps").set_value(reps)
    ui._run(at)
    assert not at.error


def test_only_tried_options_are_asked_and_start_empty(app):
    assert builder.COST_TITLE not in [s.value for s in app.subheader] and _fields(app) == {}
    _try_defaults(app)
    assert builder.COST_TITLE in [s.value for s in app.subheader]
    assert _fields(app) == {MARGIN: None, WAGE: None, FORKLIFT: None, "Operatör yolu (TRY/m)": 0.0, "Forklift yolu (TRY/m)": 0.02,
                            HOURS: 8.0}                      # makine ve yerleşim denenmedi: sorulmaz
    assert NOT_ENTERED in ui._text(app) and len(app.table) == 1                 # uydurma sonuç yok


def test_saved_costs_price_the_stored_experiment(app):
    _try_defaults(app)
    exp_id, exp = ui._latest()
    _field(app, MARGIN).set_value(150.0)
    _field(app, WAGE).set_value(250.0)
    ui._click(app, label="Maliyetleri kaydet")
    assert not app.error and ui._latest()[0] == exp_id                          # simülasyon yeniden çalışmadı
    p = services.get_project(PID)
    assert (p.cost.margin_per_unit, p.cost.labor_cost_per_hour, p.cost.vehicle_cost_per_hour, p.cost.assumed) == (150, 250, {}, True)
    costs = scenario_costs(exp, p)
    frame = app.table[1].value
    assert list(frame.columns) == cost_columns(costs) and frame.values.tolist() == cost_rows(costs, exp)
    assert "girilmedi" in frame.values.tolist()[-1]                             # forklift maliyeti hâlâ boş
    text = ui._text(app)
    assert all(f in text for f in costs.findings) and all(n in text for n in costs.notes) and NOT_ENTERED not in text
    assert len(services.list_layout_versions(PID)) == 1


def test_clearing_a_field_removes_the_result(app):
    _try_defaults(app)
    _field(app, MARGIN).set_value(150.0)
    _field(app, WAGE).set_value(250.0)
    app.checkbox(key=f"cost_assumed_{PID}").uncheck()
    ui._click(app, label="Maliyetleri kaydet")
    assert services.get_project(PID).cost.assumed is False and "tahmini olarak işaretli" not in ui._text(app)
    _field(app, WAGE).set_value(None)
    _field(app, HOURS).set_value(None)
    ui._click(app, label="Maliyetleri kaydet")
    assert services.get_project(PID).cost.labor_cost_per_hour is None
    assert _field(app, HOURS).value == 8 == services.get_project(PID).cost.work_hours_per_day     # hesapta kullanılan değer görünür
    row = next(r for r in app.table[1].value.values.tolist() if r[0] == "+1 operatör")
    assert row[2] == "girilmedi" and row[4] == "—"


def test_result_saved_before_cost_support_asks_for_a_rerun(app, monkeypatch):
    _try_defaults(app)
    exp_id, exp = ui._latest()
    monkeypatch.setattr(services, "get_latest_scenario_experiment", lambda *a, **k: (exp_id, before_cost_support(exp)))
    app.run()
    assert not app.exception and NEEDS_RERUN in ui._text(app) and _fields(app) == {}
