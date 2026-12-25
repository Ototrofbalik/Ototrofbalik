"""Maliyetin rapordaki yeri: HTML, PDF ve Excel aynı hesabı gösterir; girilmeyen maliyet için sayı yazılmaz."""
from __future__ import annotations

import shutil
import subprocess

import pytest
from openpyxl import load_workbook

from backend.analytics.scenario_costs import (
    NEEDS_RERUN,
    NOT_ENTERED,
    cost_columns,
    cost_fields,
    cost_rows,
    scenario_costs,
)
from backend.demo.demo_factory import build_demo_project
from backend.optimization.engine import optimize_layout
from backend.reporting import builder
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import CostConfig, OptimizationConfig, ScenarioExperimentConfig, VehicleType
from backend.simulation.engine import run_simulation
from backend.simulation.experiments import make_scenario, run_scenario_experiment
from tests.test_scenario_costs import before_cost_support

OP, FK = VehicleType.OPERATOR, VehicleType.FORKLIFT
COST = CostConfig(cost_per_meter={FK: 0.02}, labor_cost_per_hour=250, machine_price={"drill": 1_500_000}, margin_per_unit=150,
                  relocation_cost_per_station=20_000, relocation_downtime_h=16, assumed=False)


@pytest.fixture(scope="module")
def case():
    """Demo proje, tek koşu, simüle edilmiş en iyi yerleşim ve onu da deneyen 6 tekrarlı deney."""
    p = build_demo_project()
    routes = compute_routes(p.layout, derive_flow_edges(p))
    sim = run_simulation(p, routes, p.sim_config)
    opt = optimize_layout(p, OptimizationConfig(iterations=300, simulate_alternatives=True))
    best = next(a for a in opt.alternatives if a.id == opt.best_alternative_id)
    sc = [make_scenario(p, "op", {OP: 1}, {}), make_scenario(p, "fk", {FK: 1}, {}), make_scenario(p, "op-m", {OP: 1}, {"drill": 1}),
          make_scenario(p, "lay", {}, {}, best)]
    return p, sim, opt, run_scenario_experiment(p, routes, ScenarioExperimentConfig(replications=6, scenarios=sc))


def _report(case, cost, exp=None):
    p, sim, opt, e = case
    p = p.model_copy(update={"cost": cost})
    exp = exp or e
    ctx = builder.build_report_context(p, sim, opt, experiment=exp)
    return ctx, {s["id"]: s for s in ctx["sections"]}, scenario_costs(exp, p)


def _block(sections):
    return sections["scenario_comparison"]["sub"].get("sub")


def test_all_formats_show_the_same_calculation(case, tmp_path):
    ctx, sections, costs = _report(case, COST)
    exp, block = case[3], _block(sections)
    assert block["title"] == builder.COST_TITLE and block["bullets"] == costs.findings and block["notes"] == costs.notes
    entered, result = block["tables"]
    assert result["columns"] == cost_columns(costs) and result["rows"] == cost_rows(costs, exp)
    p = case[0].model_copy(update={"cost": COST})
    assert [r[0] for r in entered["rows"]] == [f.label for f in cost_fields(exp, p)]
    values = dict(entered["rows"])
    assert values["Operatör (TRY/saat)"] == "250" and values["Ek makine: Drilling (TRY/adet)"] == "1.500.000"
    assert values["Forklift (TRY/saat)"] == values["Operatör yolu (TRY/m)"] == "girilmedi" and values["Forklift yolu (TRY/m)"] == "0,02"

    html = builder.export_html(ctx, tmp_path).read_text(encoding="utf-8")
    assert html.count("<section") == 14 and html.count(f"<h3>{builder.COST_TITLE}</h3>") == 1
    assert all(cell in html for row in result["rows"] for cell in row) and all(f in html for f in costs.findings)
    pdf = builder.export_pdf(ctx, tmp_path)
    if shutil.which("pdftotext"):
        text = " ".join(subprocess.run(["pdftotext", "-raw", str(pdf), "-"], capture_output=True, text=True, check=True).stdout.split())
        assert builder.COST_TITLE in text and all(f in text for f in costs.findings) and all(n in text for n in costs.notes)
        assert all(cell in text for t in (entered, result) for row in t["rows"] for cell in row)

    wb = load_workbook(builder.export_excel(ctx, tmp_path))
    rows = {r[0]: r for r in wb[builder.COST_TITLE].iter_rows(values_only=True) if r and r[0]}
    assert rows["Operatör (TRY/saat)"][1] == 250 and rows["Forklift (TRY/saat)"][1] == "girilmedi"
    names = {o.scenario.id: o.scenario.name for o in exp.outcomes}
    for c in costs.rows:
        row, n, days = rows[names[c.scenario_id]], c.net_per_hour, c.payback_days
        assert row[1:9] == pytest.approx((c.output_per_hour, c.resources_per_hour, c.travel_per_hour, *((n.mean, n.lo, n.hi) if n else [None] * 3),
                                          row[7], c.one_off))
        assert row[7] == ("hesaplanmadı" if n is None else "belirsiz" if not n.significant else "kazanç" if n.mean > 0 else "kayıp")
        assert row[9:12] == (pytest.approx((days.mean, days.lo, days.hi)) if days else (None, None, None))
    assert wb.sheetnames[wb.sheetnames.index("Senaryolar") + 1] == builder.COST_TITLE


def test_no_number_without_costs_or_without_an_experiment(case, tmp_path):
    for cost in (None, CostConfig(cost_per_meter={FK: 0.02})):
        ctx, sections, _ = _report(case, cost)
        block = _block(sections)
        assert block["paragraphs"] == [NOT_ENTERED] and not block["tables"] and not block["bullets"]
    cells = [c.value for r in load_workbook(builder.export_excel(ctx, tmp_path))[builder.COST_TITLE].iter_rows() for c in r if c.value is not None]
    assert cells == [ctx["data_label"], builder.COST_TITLE, NOT_ENTERED]
    p, sim, opt, exp = case
    ctx = builder.build_report_context(p, sim, opt)
    assert _block({s["id"]: s for s in ctx["sections"]}) is None
    assert _block(_report(case, COST, before_cost_support(exp))[1])["paragraphs"] == [NEEDS_RERUN]


def test_summary_carries_the_best_option_in_money(case):
    def summary(cost):
        return _report(case, cost)[1]["executive_summary"]["bullets"]

    costs = _report(case, COST)[2]
    assert costs.headline and [b for b in summary(COST) if b not in summary(None)] == costs.headline
    guess = summary(COST.model_copy(update={"assumed": True}))
    assert any(b.startswith("Tahmini maliyetlerle ") for b in guess) and not any(b.startswith("Girilen maliyetlerle ") for b in guess)


def test_payback_of_the_recommended_layout(case):
    """11. bölüm önerilen yerleşimin geri ödemesini, yalnız birebir o yerleşim denendiyse ve maliyetleri girildiyse söyler."""
    def text(cost, exp=None):
        return " ".join(_report(case, cost, exp)[1]["improvement_kpis"]["paragraphs"])

    p, _, opt, exp = case
    days = next(r for r in _report(case, COST)[2].rows if r.scenario_id == "lay").payback_days
    paid = text(COST)
    assert days is not None and f"yaklaşık {days.mean:.0f} iş gününde geri döner (%95 aralık {days.lo:.0f}–{days.hi:.0f})" in paid
    assert "hesaplanamadı" not in paid
    part = text(COST.model_copy(update={"relocation_cost_per_station": None}))
    assert "ROI hesaplanamadı: İstasyon taşıma (TRY/istasyon) girilmedi." in part and "iş gününde" not in part
    low = text(COST.model_copy(update={"margin_per_unit": 0.0, "cost_per_meter": {}}))
    assert "Girilen maliyetlerle bu yerleşim anlamlı net kazanç sağlamıyor; geri ödemesi yok." in low
    free = text(COST.model_copy(update={"relocation_cost_per_station": 0.0, "relocation_downtime_h": 0.0}))
    assert "net kazandırıyor; tek seferlik maliyeti 0 girildi." in free and "iş gününde" not in free
    only_op = exp.model_copy(update={"outcomes": exp.outcomes[:1], "ranking": ["op"]})
    assert "ROI hesaplanamadı: bu yerleşim senaryo deneyinde denenmedi." in text(COST, only_op)
    assert "ROI hesaplanamadı: senaryo deneyi maliyet hesabından önce kaydedildi." in text(COST, before_cost_support(exp))
