"""Raporda ve Excel'de makine arızası: girilen değerler, sonuçları ve sınırları; değer yoksa rapor eskisiyle aynı kalır."""
from __future__ import annotations

import pytest
from openpyxl import load_workbook

from backend.analytics.bottleneck import analyze_bottlenecks
from backend.analytics.heatmaps import station_time_down
from backend.analytics.kpi_labels import kpi_label
from backend.analytics.machine_failures import OUTDATED, summary, total_down_hours
from backend.demo.demo_factory import build_demo_project
from backend.reporting import builder
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import (
    MachineFailure,
    OptimizationConfig,
    ResourceScenario,
    ScenarioExperimentConfig,
    VehicleType,
)
from backend.simulation.experiments import run_scenario_experiment
from tests.test_empty_travel import sim

HOUR = 3600.0
VALUES = {"drill": MachineFailure(mtbf_s=HOUR, mttr_s=900), "cut": MachineFailure(mtbf_s=7.5 * HOUR, mttr_s=2700)}
FAILURE_TABLE = ["istasyon", "arıza aralığı (saat)", "tamir süresi (dakika)"]


def _project(**failures):
    p = build_demo_project()
    p.sim_config.failures = failures
    return p


@pytest.fixture(scope="module")
def broken():
    p = _project(**VALUES)
    r = sim(p)
    return p, r, builder.build_report_context(p, r, None)


@pytest.fixture(scope="module")
def plain():
    p = _project()
    r = sim(p)
    return p, r, builder.build_report_context(p, r, None)


def tables(ctx) -> dict[str, dict]:
    return {t["key"]: t for s in ctx["sections"] for t in s["tables"]}


def section(ctx, sid):
    return next(s for s in ctx["sections"] if s["id"] == sid)


def everything(ctx) -> str:
    out = []
    for s in ctx["sections"]:
        out += [*s["paragraphs"], *s["bullets"]]
        for t in s["tables"]:
            out += [t["caption"], *map(str, t["columns"]), *(str(v) for r in t["rows"] for v in r)]
    return "\n".join([*out, *(f["caption"] for f in ctx["_figures"].values())])


# ------------------------------------------------------------------ içerik
def test_report_lists_the_values_the_run_used(broken):
    p, r, ctx = broken
    t = tables(ctx)["failures"]
    assert t["columns"] == FAILURE_TABLE
    assert t["rows"] == [["drill", 1.0, 15.0], ["cut", 7.5, 45.0]]                        # yerleşim sırasıyla
    assert t in section(ctx, "sim_parameters")["tables"]
    # Proje değeri sonradan değişse de rapor koşunun kendi değerlerini yazar.
    later = p.model_copy(update={"sim_config": p.sim_config.model_copy(update={"failures": {}})})
    old = builder.build_report_context(later, r, None)
    assert tables(old)["failures"]["rows"] == t["rows"]
    assert OUTDATED in " ".join(section(old, "project_info")["paragraphs"]) and OUTDATED not in everything(ctx)


def test_report_numbers_come_from_the_run(broken):
    _, r, ctx = broken
    t = tables(ctx)
    stats = {row[0]: dict(zip(t["station_stats"]["columns"], row, strict=True)) for row in t["station_stats"]["rows"]}
    for s in r.stations:                                                                   # değer girilmeyende sayı yok, 0 da yazılmaz
        expected = (s.down_share, s.failures) if s.station_id in VALUES else (None, None)
        assert (stats[s.station_id]["arızada"], stats[s.station_id]["arıza sayısı"]) == expected
    kpis = {row[0]: row[1] for row in t["kpis"]["rows"]}
    assert kpis[kpi_label("avg_repair_wait_s")] == r.kpis.avg_repair_wait_s > 0
    ranking = [dict(zip(t["bottleneck_ranking"]["columns"], row, strict=True)) for row in t["bottleneck_ranking"]["rows"]]
    assert [x["arızada"] for x in ranking] == [x["down_share"] if x["station_id"] in VALUES else None
                                              for x in analyze_bottlenecks(r)["ranking"]]
    total = sum(s.failures for s in r.stations)
    assert total > 0 and summary(r, broken[0].layout).startswith(f"{total:g} arıza, toplam ")
    assert total_down_hours(r, broken[0].layout) == pytest.approx(sum(s.down_share for s in r.stations) * 8)
    assert f"Makine arızaları: {summary(r, broken[0].layout)}. Tek koşudur; arıza sayısı ve etkisi şansa bağlıdır." in section(
        ctx, "executive_summary")["bullets"]
    assert "heatmap_down" in ctx["_figures"] and "heatmap_down" in section(ctx, "sim_results")["figures"]
    assert ctx["_objects"]["down_grid"] == station_time_down(r, broken[0].layout, HOUR)


def test_report_says_what_stays_out_and_defines_the_terms(broken):
    ctx = broken[2]
    ass = "\n".join(section(ctx, "assumptions")["bullets"])
    assert "araç arızası" in ass and "planlı bakım" in ass and "Modellenmeyenler: arıza" not in ass
    meth = "\n".join(section(ctx, "methodology")["paragraphs"])
    assert "arızada geçen süre" in meth.lower() and "MACHINE_FAILED" in meth
    text = everything(ctx)
    for raw in ("machine_failed", "machine_repaired", "process_resumed", "avg_repair_wait_s", "repair_wait_s", "down_share"):
        assert raw not in text, raw


def test_report_without_values_has_no_failure_numbers(plain):
    _, _, ctx = plain
    text = everything(ctx)
    assert "failures" not in tables(ctx) and "heatmap_down" not in ctx["_figures"] and ctx["_objects"]["down_grid"] is None
    assert "arızada" not in text.lower() and "arıza sayısı" not in text and "makine arızası" not in text.lower()
    kpis = {row[0]: row[1] for row in tables(ctx)["kpis"]["rows"]}
    assert kpis[kpi_label("avg_repair_wait_s")] == "modellenmedi"                          # 0 yazılmaz
    assert "arıza" in "\n".join(section(ctx, "assumptions")["bullets"])


def test_report_marks_an_experiment_run_with_other_values(broken):
    """Arıza değerleri deneyden sonra değiştiyse özet de uyarır; öteki sonuçların yanına eski deneyin sayısı yazılmaz."""
    from backend.optimization.engine import optimize_layout

    p, r, _ = broken
    opt = optimize_layout(p, OptimizationConfig(iterations=60, seed=1))
    best = next(a for a in opt.alternatives if a.id == opt.best_alternative_id)
    cfg = ScenarioExperimentConfig(replications=2, scenarios=[
        ResourceScenario(id="op", name="+1 operatör", vehicle_delta={VehicleType.OPERATOR: 1}),
        ResourceScenario(id="lay", name="Yeni yerleşim", layout=best.layout, layout_label="Alt 1")])

    def report(values):
        exp = run_scenario_experiment(_project(**values), compute_routes(p.layout, derive_flow_edges(p)), cfg)
        ctx = builder.build_report_context(p, r, opt, experiment=exp)
        near = "\n".join(t for i in ("scenario_comparison", "improvement_kpis") for t in section(ctx, i)["paragraphs"])
        return section(ctx, "executive_summary")["bullets"], section(ctx, "scenario_comparison")["sub"]["notes"], near

    warning, roi = f"UYARI: {OUTDATED} Senaryoları yeniden çalıştırın.", "senaryo deneyi eski arıza değerleriyle hesaplandı"
    summary_bullets, notes, near = report({})
    at = summary_bullets.index(warning)
    assert summary_bullets[at - 1].startswith("Senaryo deneyi (2 tekrar)")                 # hangi sonuçtan söz ettiği belli olsun
    assert notes[0] == OUTDATED and "tekrarlı denemede" not in near and roi in near
    summary_bullets, notes, near = report(VALUES)
    assert warning not in summary_bullets and OUTDATED not in notes and near.count("2 tekrarlı denemede") == 2 and roi not in near


def test_savings_reason_names_the_different_failure_values(broken, plain):
    from backend.optimization.engine import optimize_layout

    p, r, _ = broken
    opt = optimize_layout(plain[0], OptimizationConfig(iterations=60, seed=1))
    ctx = builder.build_report_context(p, r, opt)
    text = "\n".join(section(ctx, "improvement_kpis")["paragraphs"])
    assert "Tasarruf ve ROI hesaplanamadı: koşuların makine arızası değerleri farklı." in text
    assert {row[-1] for row in tables(ctx)["comparison"]["rows"] if row[0] == kpi_label("throughput_per_hour")} == {"—"}


# ------------------------------------------------------------------ dosyalar
def test_excel_has_values_statistics_and_hourly_downtime(broken, tmp_path):
    p, r, ctx = broken
    wb = load_workbook(builder.export_excel(ctx, tmp_path))
    cells = [[c.value for c in row] for row in wb["Proje"].iter_rows()]
    assert [["drill", 1, 15], ["cut", 7.5, 45]] == [row[:3] for row in cells if row[0] in ("cut", "drill")]
    grid, ws = station_time_down(r, p.layout, HOUR), wb["Saatlik Arıza"]
    rows = {row[0].value: [c.value for c in row[2:2 + len(grid.values[0])]] for row in ws.iter_rows()}
    assert all(rows[i] == pytest.approx(v) for i, v in zip(grid.station_ids, grid.values, strict=True)) and "asm" not in rows


def test_excel_without_values_has_no_failure_sheet(plain, tmp_path):
    wb = load_workbook(builder.export_excel(plain[2], tmp_path))
    assert "Saatlik Arıza" not in wb.sheetnames


def test_html_and_pdf_are_written(broken, tmp_path):
    ctx = broken[2]
    page = builder.export_html(ctx, tmp_path).read_text(encoding="utf-8")
    assert "Makine arızaları" in page and "Saatlik arıza" in page
    assert builder.export_pdf(ctx, tmp_path).stat().st_size > 50_000


# ------------------------------------------------------------------ asistanın Gemini'siz özeti
def test_offline_summary_mentions_breakdowns(tmp_path):
    from backend.agent.offline import run_offline_analysis, summarize_analysis

    p = _project(**VALUES)
    a, notes = run_offline_analysis(p, tmp_path)
    text = summarize_analysis(a, p, notes)
    assert f"- Makine arızaları: {summary(a.baseline_sim, p.layout)}." in text
