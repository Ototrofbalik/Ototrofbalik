"""Her karşılaştırma KPI'sının Türkçe adı olmalı (yeni KPI eklenince bu test uyarır)."""
from backend.analytics.bottleneck import compare_results
from backend.analytics.kpi_labels import KPI_LABELS, kpi_label
from backend.demo.demo_factory import build_demo_project
from backend.schemas import SimKPIs
from backend.services import compute_flow
from backend.simulation.engine import run_simulation


def test_every_kpi_has_unique_turkish_label():
    p = build_demo_project()
    routes, flow = compute_flow(p)
    sim = run_simulation(p, routes)
    names = {d.name for d in compare_results(sim, sim, flow, flow, p).deltas} | set(SimKPIs.model_fields)
    assert names <= set(KPI_LABELS), names - set(KPI_LABELS)
    assert len(set(KPI_LABELS.values())) == len(KPI_LABELS)


def test_unknown_name_is_not_hidden():
    assert kpi_label("yeni_kpi") == "yeni_kpi"
