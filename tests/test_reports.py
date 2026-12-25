"""Rapor motoru testleri: sayılar kaynak nesnelerle birebir eşleşir, dosyalar üretilir ve açılır.

Optimizasyon sonucu elle yazılmış sayılarla değil, gerçek compute_routes/run_simulation çıktılarıyla kurulur
(demo'da 'asm' istasyonu editing.move_workstation ile taşınır; geçerlilik validate_layout ile doğrulanır).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from html.parser import HTMLParser
from pathlib import Path

import pytest
from openpyxl import load_workbook

from backend.analytics.bottleneck import analyze_bottlenecks
from backend.analytics.kpi_labels import KPI_LABELS, kpi_label
from backend.analytics.number_format import signed
from backend.demo.demo_factory import build_demo_project
from backend.layout import editing
from backend.layout.validation import validate_layout
from backend.reporting import builder
from backend.routing.engine import compute_flow_metrics, compute_routes, derive_flow_edges
from backend.schemas import (
    LayoutAlternative,
    OptimizationConfig,
    OptimizationResult,
    ResourceScenario,
    ScenarioExperimentConfig,
    SimResult,
)
from backend.simulation.engine import run_simulation
from backend.simulation.experiments import run_scenario_experiment, suggest_scenarios


def _eval(project, layout):
    edges = project.flow_edges or derive_flow_edges(project)
    routes = compute_routes(layout, edges)
    flow = compute_flow_metrics(layout, edges, routes, project)
    p2 = project.model_copy(update={"layout": layout}, deep=True)
    sim = run_simulation(p2, routes)
    return routes, flow, sim


@pytest.fixture(scope="module")
def project():
    return build_demo_project()


@pytest.fixture(scope="module")
def baseline(project):
    routes, flow, sim = _eval(project, project.layout)
    return {"routes": routes, "flow": flow, "sim": sim}


@pytest.fixture(scope="module")
def opt(project, baseline):
    alt_layout = editing.clone_layout(editing.move_workstation(project.layout, "asm", 17, 14), "alt-1", "Alt 1: asm taşındı")
    rep = validate_layout(alt_layout)
    assert rep.valid, rep.issues
    _, flow, sim = _eval(project, alt_layout)
    d0, d1 = baseline["flow"].total_distance_m_per_hour, flow.total_distance_m_per_hour
    assert d1 < d0
    alt = LayoutAlternative(
        id="alt-1", name="Alt 1", algorithm="manual_test", layout=alt_layout, validation=rep, objective=d1,
        flow=flow, sim=sim, distance_reduction_pct=(d0 - d1) / d0 * 100, moved_station_ids=["asm"])
    return OptimizationResult(
        baseline_layout_id=project.layout.id, baseline_flow=baseline["flow"], baseline_sim=baseline["sim"],
        alternatives=[alt], best_alternative_id="alt-1", rationale="Test: tek istasyon taşıma.",
        config=OptimizationConfig(algorithm="manual_test", seed=7))


def _table(ctx, key):
    for s in ctx["sections"]:
        for t in s["tables"]:
            if t["key"] == key:
                return t
    raise AssertionError(key)


def _by_internal(ctx, key):
    """KPI tablosu satırları iç ada göre (gösterim adı Türkçedir, iç ad tablo üstverisindedir)."""
    t = _table(ctx, key)
    return dict(zip(t["internal"], t["rows"], strict=True))


def test_fourteen_sections_in_order(project, baseline, opt):
    ctx = builder.build_report_context(project, baseline["sim"], opt)
    assert [s["no"] for s in ctx["sections"]] == list(range(1, 15))
    assert [s["title"] for s in ctx["sections"]] == builder.SECTION_TITLES


def test_numbers_match_sources(project, baseline, opt):
    ctx = builder.build_report_context(project, baseline["sim"], opt)
    sim: SimResult = baseline["sim"]
    n = ctx["numbers"]
    assert n["d_total_m_per_hour"] == baseline["flow"].total_distance_m_per_hour
    assert n["throughput_per_hour"] == sim.kpis.throughput_per_hour
    assert n["seed"] == sim.seed == project.sim_config.seed
    kp = _by_internal(ctx, "kpis")
    assert kp["throughput_per_hour"][:2] == [kpi_label("throughput_per_hour"), sim.kpis.throughput_per_hour]
    assert kp["completed"][1] == sim.kpis.completed
    ft = _table(ctx, "from_to")["rows"]
    assert len(ft) == len(baseline["flow"].cells)
    assert sum(r[4] for r in ft) == pytest.approx(baseline["flow"].total_distance_m_per_hour)
    ev = dict(_table(ctx, "event_summary")["rows"])
    assert sum(ev.values()) == len(sim.events)
    st = {r[0]: r for r in _table(ctx, "station_stats")["rows"]}
    for s in sim.stations:
        assert st[s.station_id][1] == s.utilization
    bn = analyze_bottlenecks(sim)
    assert n["bottleneck_station_id"] == bn["bottleneck_station_id"]
    # önerilen alternatif + karşılaştırma
    best = opt.alternatives[0]
    assert n["best_d_total_m_per_hour"] == best.flow.total_distance_m_per_hour
    cmp_rows = _by_internal(ctx, "comparison")
    assert cmp_rows["throughput_per_hour"][2] == sim.kpis.throughput_per_hour
    assert cmp_rows["throughput_per_hour"][3] == best.sim.kpis.throughput_per_hour
    assert cmp_rows["flow.total_distance_m_per_hour"][2] == baseline["flow"].total_distance_m_per_hour
    assert cmp_rows["flow.total_distance_m_per_hour"][3] == best.flow.total_distance_m_per_hour
    assert [r[0] for r in _table(ctx, "moved")["rows"]] == ["asm"]


def test_savings_from_cost_and_roi_not_computed(project, baseline, opt):
    ctx = builder.build_report_context(project, baseline["sim"], opt)
    sv = {r[0]: r[1] for r in _table(ctx, "savings")["rows"]}
    assert sv["tasarruf"] == pytest.approx(sv["mevcut durum taşıma maliyeti"] - sv["senaryo taşıma maliyeti"])
    assert ctx["numbers"]["travel_cost_saving_per_hour"] == pytest.approx(sv["tasarruf"])
    text = " ".join(p for s in ctx["sections"] if s["id"] == "improvement_kpis" for p in s["paragraphs"])
    assert "ROI hesaplanamadı" in text


def test_no_cost_means_not_computed(project, baseline, opt):
    p = project.model_copy(update={"cost": None}, deep=True)
    ctx = builder.build_report_context(p, baseline["sim"], opt)
    text = " ".join(x for s in ctx["sections"] if s["id"] == "improvement_kpis" for x in s["paragraphs"])
    assert "Tasarruf ve ROI hesaplanamadı" in text
    assert "savings" not in {t["key"] for s in ctx["sections"] for t in s["tables"]}


def test_savings_reason_when_only_one_run_models_empty_travel(project, baseline, opt):
    """Maliyet verisi VAR; tasarruf model kapsamı farklı olduğu için hesaplanmaz ve gerekçe bunu söyler."""
    plain = run_simulation(project, baseline["routes"], project.sim_config.model_copy(update={"empty_travel": False}))
    ctx = builder.build_report_context(project, plain, opt)
    text = " ".join(x for s in ctx["sections"] if s["id"] == "improvement_kpis" for x in s["paragraphs"])
    assert "koşulardan yalnız birinde boş seyir modellendi" in text and "maliyet verisi" not in text
    assert "savings" not in {t["key"] for s in ctx["sections"] for t in s["tables"]}
    better = {r[0]: r[-1] for r in _table(ctx, "comparison")["rows"]}
    assert better[kpi_label("throughput_per_hour")] == "—"                    # iyileşme iddiası yok


def test_optional_optimization(project, baseline):
    ctx = builder.build_report_context(project, baseline["sim"], None)
    assert len(ctx["sections"]) == 14 and not ctx["has_optimization"]
    s9 = next(s for s in ctx["sections"] if s["id"] == "proposed_layout")
    assert "çalıştırılmadı" in s9["paragraphs"][0]
    assert "before_after" not in ctx["_figures"]
    s10 = next(s for s in ctx["sections"] if s["id"] == "scenario_comparison")
    assert "yapılamadı" in s10["paragraphs"][0]


def test_optimization_of_another_layout_is_not_offered_again(project, baseline, opt):
    """Alternatif uygulanınca mevcut yerleşim odur; eski optimizasyon onu yeniden "en iyi alternatif" diye önermemeli."""
    ctx = builder.build_report_context(project, baseline["sim"], opt.model_copy(update={"baseline_layout_id": "onceki"}))
    text = " ".join(t for s in ctx["sections"] for t in [*s["paragraphs"], *s["bullets"]])
    assert not ctx["has_optimization"] and "En iyi alternatif" not in text
    assert "Bu yerleşim için optimizasyon çalıştırılmadı" in text


def test_assumptions_and_data_label(project, baseline):
    ctx = builder.build_report_context(project, baseline["sim"], None)
    ass = next(s for s in ctx["sections"] if s["id"] == "assumptions")
    joined = " ".join(ass["bullets"])
    for item in baseline["sim"].not_modelled:
        assert item in joined
    assert project.data_label in joined
    assert ctx["data_label"] == project.data_label


def test_methodology_has_seed(project, baseline, opt):
    ctx = builder.build_report_context(project, baseline["sim"], opt)
    meth = dict(_table(ctx, "methodology")["rows"])
    assert meth["Mevcut durum seed"] == baseline["sim"].seed
    assert meth["Optimizasyon seed"] == opt.config.seed


@pytest.fixture(scope="module")
def exported(project, baseline, opt, tmp_path_factory):
    out = tmp_path_factory.mktemp("rep")
    ctx = builder.build_report_context(project, baseline["sim"], opt, ai_text="Test AI yorumu: darboğaz hesaplandı.")
    return ctx, {
        "html": builder.export_html(ctx, out), "pdf": builder.export_pdf(ctx, out),
        "xlsx": builder.export_excel(ctx, out), "png": builder.export_png(ctx, out),
    }


def test_html_export(exported):
    ctx, files = exported
    html = files["html"].read_text(encoding="utf-8")
    assert html.count("<section") == 14
    assert html.count("data:image/png;base64,") >= 6
    assert ctx["data_label"] in html
    assert "Test AI yorumu" in html
    assert f"{ctx['numbers']['throughput_per_hour']:,.2f}" in html


def test_pdf_export(exported):
    _, files = exported
    data = files["pdf"].read_bytes()
    assert data.startswith(b"%PDF") and len(data) > 20_000
    assert len(re.findall(rb"/Type\s*/Page\b", data)) >= 3
    assert b"/Subtype /Image" in data or b"/Subtype/Image" in data


def test_excel_export(exported, baseline, opt):
    ctx, files = exported
    wb = load_workbook(files["xlsx"])
    assert {"KPI", "İstasyonlar", "From-To", "Olay Özeti", "Karşılaştırma"} <= set(wb.sheetnames)
    ws = wb["KPI"]
    rows = [[c.value for c in r] for r in ws.iter_rows() if r[1].value == "throughput_per_hour"]   # "iç ad" sütunu
    assert all(r[0] == kpi_label("throughput_per_hour") for r in rows)
    assert rows[0][2] == baseline["sim"].kpis.throughput_per_hour   # KPI tablosu
    assert baseline["sim"].kpis.throughput_per_hour in [r[3] for r in rows[1:]]   # iyileştirme tablosu
    ft = wb["From-To"]
    assert any(c.value == baseline["flow"].cells[0].from_id for row in ft.iter_rows() for c in row)
    cmp_ws = wb["Karşılaştırma"]
    assert any(c.value == "flow.total_distance_m_per_hour" for row in cmp_ws.iter_rows() for c in row)


def test_png_export(exported):
    _, files = exported
    names = {p.name for p in files["png"]}
    assert any(n.startswith("layout_current") for n in names)
    assert any(n.startswith("spaghetti_current") for n in names)
    assert any(n.startswith("before_after") for n in names)
    for p in files["png"]:
        assert p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert zipfile.is_zipfile(exported[1]["xlsx"])
    assert isinstance(exported[1]["xlsx"], Path)


class _VisibleText(HTMLParser):
    """Görünen metin + img alt; Metodoloji bölümü ve stil hariç."""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "style" or (tag == "section" and a.get("id") == "methodology"):
            self._skip = True
        if not self._skip and a.get("alt"):
            self.parts.append(a["alt"])

    def handle_endtag(self, tag):
        if tag in ("style", "section"):
            self._skip = False

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _raw_names(text: str) -> list[str]:
    raw = [*KPI_LABELS, "queue_s", "utilization", "operator", "baseline", "local_search", "simulated_annealing",
           "entity_completed", "raw_material"]
    return [n for n in raw if re.search(rf"(?<![\w-]){re.escape(n)}(?![\w-])", text, re.IGNORECASE)]


def test_no_raw_internal_names_in_html(exported):
    ctx, files = exported
    p = _VisibleText()
    p.feed(files["html"].read_text(encoding="utf-8"))
    text = "\n".join(p.parts)
    assert kpi_label("avg_wip") in text
    assert _raw_names(text) == []


def test_no_raw_internal_names_in_excel_name_column_and_figures(exported):
    ctx, files = exported
    wb = load_workbook(files["xlsx"])
    for name in wb.sheetnames:
        if name == "Metodoloji":
            continue
        first_col = "\n".join(str(r[0]) for r in wb[name].iter_rows(values_only=True) if r and r[0] is not None)
        assert _raw_names(first_col) == [], name
    for key, item in ctx["_figures"].items():
        for trace in item["fig"].data:
            if trace.type == "bar":
                axis = trace.y if trace.orientation == "h" else trace.x
                assert _raw_names("\n".join(map(str, axis))) == [], key


def test_bottleneck_findings_are_turkish(baseline):
    findings = " ".join(analyze_bottlenecks(baseline["sim"])["findings"])
    assert "Operatör havuzu doygun" in findings and "kuyrukta bekleme" in findings
    assert _raw_names(findings) == []


def test_no_hardcoded_colors_outside_theme():
    """Figür ve rapor modüllerinde renkler yalnız backend.theme'den gelir."""
    root = Path(__file__).resolve().parents[1] / "backend"
    files = [root / "spaghetti" / "chart.py", root / "analytics" / "heatmap_figures.py",
             *(root / "reporting").rglob("*.py"), *(root / "reporting").rglob("*.j2")]
    literal = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba?\(\s*\d"
                         r"|[\"'](?:white|black|red|green|blue|gray|grey|Blues|Oranges|Purples|YlOrRd)[\"']")
    found = [(f.name, m.group()) for f in files for m in literal.finditer(f.read_text(encoding="utf-8"))]
    assert not found, found


# --------------------------------------------------------------------------- senaryolar (10. bölüm alt başlığı)
@pytest.fixture(scope="module")
def experiment(project, baseline):
    cfg = ScenarioExperimentConfig(scenarios=suggest_scenarios(project, baseline["sim"]))
    return run_scenario_experiment(project, baseline["routes"], cfg)


def _block(ctx):
    return next(s["sub"] for s in ctx["sections"] if s["id"] == "scenario_comparison")


def test_without_experiment_report_says_not_run(project, baseline, tmp_path):
    ctx = builder.build_report_context(project, baseline["sim"], None)
    block = _block(ctx)
    assert block["paragraphs"] == [builder.NO_EXPERIMENT] and not block["tables"] and not block["figures"]
    assert "scenarios" not in ctx["_figures"]
    html = builder.export_html(ctx, tmp_path).read_text(encoding="utf-8")
    assert builder.SCENARIO_TITLE in html and "deneyi çalıştırılmadı" in html
    ws = load_workbook(builder.export_excel(ctx, tmp_path))["Senaryolar"]
    cells = [c.value for r in ws.iter_rows() for c in r if c.value is not None]
    assert builder.NO_EXPERIMENT in cells and not any(isinstance(c, float) for c in cells)


def test_experiment_of_another_layout_is_not_shown(project, baseline, experiment):
    other = experiment.model_copy(update={"layout_id": "baska"})
    ctx = builder.build_report_context(project, baseline["sim"], None, experiment=other)
    assert _block(ctx)["paragraphs"] == [builder.NO_EXPERIMENT]


def test_repeated_run_effect_stands_next_to_the_single_run_comparison(project, baseline, opt):
    """Tek koşu farkının geçtiği iki bölümde birebir aynı yerleşimin tekrarlı sonucu yazılır; başka yerleşiminki yazılmaz."""
    best = opt.alternatives[0]
    single_run_sections = ("scenario_comparison", "improvement_kpis")

    def report(layout):
        sc = ResourceScenario(id="lay", name="Yeni yerleşim (Alt 1)", layout=layout, layout_label="Alt 1")
        exp = run_scenario_experiment(project, baseline["routes"], ScenarioExperimentConfig(replications=4, scenarios=[sc]))
        ctx = builder.build_report_context(project, baseline["sim"], opt, experiment=exp)
        secs = {s["id"]: s for s in ctx["sections"]}
        texts = {i: " ".join(secs[i]["paragraphs"]) for i in single_run_sections}
        assert all("Tek koşu karşılaştırması" in t for t in texts.values())
        return texts, " ".join(secs["scenario_comparison"]["sub"]["notes"]), exp.outcomes[0].delta("throughput_per_hour")

    texts, notes, d = report(best.layout)
    want = f"4 tekrarlı denemede verim farkı {signed(d.mean)} adet/saat (%95 aralık {signed(d.lo)} ile {signed(d.hi)})"
    assert all(want in t for t in texts.values()) and "önceki bir optimizasyondan" not in notes
    st = best.layout.workstations
    other = best.layout.model_copy(update={"workstations": [st[0].model_copy(update={"x": st[0].x + 0.1}), *st[1:]]})
    texts, notes, _ = report(other)
    assert not any("tekrarlı denemede" in t for t in texts.values()) and "önceki bir optimizasyondan" in notes


def test_summary_carries_the_main_scenario_findings(project, baseline, opt):
    """Yalnız özeti okuyan, "operatör mü, yeni yerleşim mi" cevabını da görür; cümleler deneyin bulgularıyla aynıdır."""
    alt = opt.alternatives[0].model_copy(update={"id": "demo-layout-v1-alt-1"})
    cfg = ScenarioExperimentConfig(scenarios=suggest_scenarios(project, baseline["sim"], alt))
    exp = run_scenario_experiment(project, baseline["routes"], cfg)

    def summary(e):
        ctx = builder.build_report_context(project, baseline["sim"], opt, experiment=e)
        return next(s for s in ctx["sections"] if s["id"] == "executive_summary")["bullets"]

    extra = [b for b in summary(exp) if b not in summary(None)]
    assert extra[0].startswith("Senaryo deneyi (20 tekrar)") and extra[1:] == [f for f in exp.findings if f in extra]
    for part in ("Verimi en çok artıran: ", "Daha az değişiklikle: ", f"{alt.short_name}) seçeneğine göre saatte"):
        assert sum(part in b for b in extra) == 1, part
    assert summary(exp.model_copy(update={"layout_id": "baska"})) == summary(None)


def test_experiment_in_all_formats_matches_source(project, baseline, experiment, tmp_path):
    ctx = builder.build_report_context(project, baseline["sim"], None, experiment=experiment)
    assert [s["no"] for s in ctx["sections"]] == list(range(1, 15))
    block = _block(ctx)
    assert block["bullets"] == experiment.findings and block["notes"] == experiment.notes
    html = builder.export_html(ctx, tmp_path).read_text(encoding="utf-8")
    assert html.count("<section") == 14 and 'id="resource_scenarios"' in html
    for o in experiment.outcomes:
        assert o.scenario.name in html
    ws = load_workbook(builder.export_excel(ctx, tmp_path))["Senaryolar"]
    rows = {r[0]: r for r in ws.iter_rows(values_only=True) if r and r[0]}
    for o in experiment.outcomes:
        d, row = o.delta("throughput_per_hour"), rows[o.scenario.name]
        assert row[1:5] == pytest.approx((o.kpis.throughput_per_hour, d.mean, d.lo, d.hi))
        assert (row[5] == "belirsiz") is (not d.significant)
    assert len(ws._images) == 1
    pdf = builder.export_pdf(ctx, tmp_path)
    assert pdf.read_bytes().startswith(b"%PDF")
    if shutil.which("pdftotext"):
        text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True,
                              check=True).stdout
        assert builder.SCENARIO_TITLE in text and "Senaryo sonuçları" in text
        for o in experiment.outcomes:
            assert o.scenario.name in text
    assert any(p.name.startswith("senaryolar") for p in builder.export_png(ctx, tmp_path))


def test_loaded_and_empty_travel_are_separated(project, baseline):
    ctx = builder.build_report_context(project, baseline["sim"], None)
    assert "yüklü mesafe (m)" in _table(ctx, "resource_stats")["columns"]
    k = baseline["sim"].kpis
    text = " ".join(b for s in ctx["sections"] for b in s["bullets"])
    assert f"boş seyir {k.empty_travel_distance_m:.0f} m" in text
    cfg = project.sim_config.model_copy(update={"empty_travel": False})
    off = builder.build_report_context(project, run_simulation(project, baseline["routes"], cfg), None)
    assert _by_internal(off, "kpis")["empty_travel_distance_m"][1] == "modellenmedi"
    assert all(r[4] == "modellenmedi" for r in _table(off, "resource_stats")["rows"])
