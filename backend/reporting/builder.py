"""[Frontend&Reporting Engineer] Rapor üretimi: 14 bölümlük bağlam + HTML/PDF/Excel/PNG çıktıları.

Her sayı kaynak nesnelerden (Project, SimResult, FlowMetrics, OptimizationResult, ScenarioComparison) okunur;
rapor motoru KPI üretmez. Rota/akış/darboğaz/karşılaştırma gerekirse domain fonksiyonları çağrılarak
(compute_routes, compute_flow_metrics, analyze_bottlenecks, compare_results) hesaplanır.
"""
from __future__ import annotations

import importlib.metadata
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import plotly.graph_objects as go

from backend import theme
from backend.analytics.bottleneck import (
    _FLOW_META,
    _KPI_META,
    SINGLE_RUN_NOTE,
    analyze_bottlenecks,
    compare_results,
    empty_travel_modelled,
    empty_travel_share,
)
from backend.analytics.heatmap_figures import from_to_figure, time_grid_compare_figure, time_grid_figure
from backend.analytics.heatmaps import (
    from_to_matrix,
    station_time_down,
    station_time_queue,
    station_time_utilization,
)
from backend.analytics.kpi_labels import kpi_label
from backend.analytics.machine_failures import (
    OUTDATED,
    failures_modelled,
    in_layout,
    outdated,
    station_down,
    summary,
    to_entry,
)
from backend.analytics.number_format import exact
from backend.analytics.scenario_costs import (
    NEEDS_RERUN,
    NOT_ENTERED,
    cost_columns,
    cost_fields,
    cost_rows,
    layout_payback,
    read_cost,
    scenario_costs,
)
from backend.analytics.scenario_figures import signed, throughput_figure, verdict
from backend.layout.validation import validate_layout
from backend.reporting.labels import (
    algorithm_label,
    arrival_label,
    breakdown_label,
    event_label,
    kind_label,
    mode_label,
    severity_label,
    tr_text,
    variability_label,
    vehicle_label,
    weights_label,
)
from backend.routing.engine import compute_flow_metrics, compute_routes, derive_flow_edges
from backend.schemas import (
    FlowMetrics,
    Layout,
    LayoutAlternative,
    OptimizationResult,
    Project,
    RouteSet,
    ScenarioComparison,
    ScenarioCosts,
    ScenarioExperiment,
    ScenarioOutcome,
    SimResult,
)
from backend.simulation.experiments import OUTDATED_LAYOUT, headline, layout_effect_sentence, layouts_outdated
from backend.spaghetti.chart import (
    before_after_figure,
    heatmap_figure,
    layout_figure,
    spaghetti_figure,
    style_figure,
)

NOT_COMPUTED = "hesaplanamadı"
SECTION_TITLES = [
    "Proje Bilgileri", "Yönetici Özeti", "Mevcut Fabrika Yerleşimi", "Malzeme Akış Analizi", "Spaghetti Chart",
    "Simülasyon Parametreleri", "Simülasyon Sonuçları", "Darboğaz Analizi", "Önerilen Yerleşim",
    "Senaryo Karşılaştırması", "İyileştirme KPI'ları", "AI Mühendislik Önerileri", "Varsayımlar ve Sınırlamalar",
    "Metodoloji ve Tekrarlanabilirlik",
]


def _table(key: str, caption: str, columns: list[str], rows: list[list[Any]],
           internal: list[str] | None = None) -> dict:
    """internal: satırların KPI iç adları (Excel'de "iç ad" sütunu olur; HTML/PDF göstermez)."""
    t = {"key": key, "caption": caption, "columns": columns, "rows": rows}
    if internal is not None:
        t["internal"] = internal
    return t


def _kpi_unit(name: str) -> str:
    meta = _FLOW_META.get(name.removeprefix("flow.")) if name.startswith("flow.") else _KPI_META.get(name)
    return meta[0] if meta else ""


def _section(no: int, sid: str, *, paragraphs: list[str] | None = None, bullets: list[str] | None = None,
             tables: list[dict] | None = None, figures: list[str] | None = None) -> dict:
    return {"no": no, "id": sid, "title": SECTION_TITLES[no - 1], "paragraphs": paragraphs or [],
            "bullets": bullets or [], "tables": tables or [], "figures": figures or []}


def _fig_utilization(sim: SimResult) -> go.Figure:
    x, down, title = [s.station_id for s in sim.stations], station_down(sim), "İstasyon kullanım oranı (%)"
    fig = go.Figure(go.Bar(x=x, y=[s.utilization * 100 for s in sim.stations], marker_color=theme.BLUE))
    if down:
        fig.add_bar(x=x, y=[down.get(i, (0, 0))[0] * 100 for i in x], marker_color=theme.FOG)
        fig.update_layout(barmode="stack", showlegend=False)
        title += "<br><span style='font-size:12px'>üstteki gri bölüm = arızada geçen süre</span>"
    fig.update_layout(title={"text": title, "x": 0.01}, yaxis_title="%",
                      margin={"l": 50, "r": 20, "t": 70 if down else 50, "b": 40})
    style_figure(fig)
    fig.update_xaxes(showgrid=False)
    return fig


def _fig_time_breakdown(bn: dict) -> go.Figure:
    tb = bn["time_breakdown_s"]
    fig = go.Figure(go.Bar(x=[breakdown_label(n) for n in tb], y=list(tb.values()), marker_color=theme.BLUE))
    fig.update_layout(title={"text": "Ürün başına ortalama süre ayrışımı (s)", "x": 0.01}, yaxis_title="s",
                      margin={"l": 50, "r": 20, "t": 50, "b": 40})
    style_figure(fig)
    fig.update_xaxes(showgrid=False)
    return fig


def _fig_deltas(cmp: ScenarioComparison) -> go.Figure:
    ds = [d for d in cmp.deltas if d.delta_pct is not None]
    colors = [theme.KPI_BETTER if d.better else (theme.KPI_WORSE if d.better is False else theme.KPI_NEUTRAL)
              for d in ds]
    fig = go.Figure(go.Bar(y=[kpi_label(d.name) for d in ds], x=[d.delta_pct for d in ds], orientation="h", marker_color=colors))
    fig.update_layout(title={"text": "KPI değişimi (%)<br><span style='font-size:12px'>mavi = iyileşme, "
                                     "kırmızı = kötüleşme, gri = yön belirsiz</span>", "x": 0.01},
                      xaxis_title="%", height=max(320, 26 * len(ds) + 130),
                      margin={"l": 240, "r": 20, "t": 70, "b": 40})
    style_figure(fig)
    fig.update_xaxes(showgrid=True)
    fig.update_yaxes(automargin=True, showgrid=False, tickfont={"color": theme.GRAPHITE})
    return fig


def _version(pkg: str) -> str:
    try:
        return importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        return "bilinmiyor"


def _best(opt: OptimizationResult | None) -> LayoutAlternative | None:
    if opt is None or opt.best_alternative_id is None:
        return None
    return next((a for a in opt.alternatives if a.id == opt.best_alternative_id), None)


def _reduction_pct(base: float, alt: float) -> float | None:
    """(baseline - alternatif) / baseline * 100; pozitif = mesafe azaldı. Kaynak: iki FlowMetrics değeri."""
    return (base - alt) / base * 100.0 if base > 0 else None


def _comma(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}".replace(".", ",")


def _ordered(exp: ScenarioExperiment) -> list[ScenarioOutcome]:
    by_id = {o.scenario.id: o for o in exp.outcomes}
    return [by_id[i] for i in exp.ranking]


def _scenario_common(o: ScenarioOutcome, names: dict[str, str]) -> tuple[str, float | None, str]:
    """(en dolu kaynak, doluluğu 0–1, darboğaz istasyonunun adı)."""
    top = max(o.sim.resources, key=lambda r: r.utilization, default=None)
    bid = o.sim.bottleneck_station_id
    return (vehicle_label(top.vehicle.value) if top else "—", top.utilization if top else None,
            names.get(bid, bid) if bid else "—")


SCENARIO_COLUMNS = ["Senaryo", "Verim (adet/saat)", "Verim farkı ve %95 aralık (adet/saat)",
                    "Çevrim süresi farkı (s)", "WIP farkı", "En dolu kaynak ve doluluğu", "Darboğaz istasyonu"]


def scenario_rows(exp: ScenarioExperiment, layout: Layout) -> list[list[str]]:
    """Gösterim satırları (arayüz, HTML, PDF ortak): mevcut durum + ranking sırasıyla senaryolar.
    Anlamlı olmayan fark "belirsiz" yazılır; iyi/kötü denmez."""
    names = {w.id: w.name for w in layout.workstations}

    def diff(o: ScenarioOutcome, name: str, nd: int) -> str:
        d = o.delta(name)
        if d is None:
            return "—"
        return signed(d.mean, nd) if d.significant else "belirsiz"

    rows = []
    for o in [exp.baseline, *_ordered(exp)]:
        res, util, station = _scenario_common(o, names)
        busiest = res if util is None else f"{res} %{_comma(util * 100, 0)}"
        if o.scenario is None:
            rows.append(["Mevcut durum", _comma(o.kpis.throughput_per_hour), "—", "—", "—", busiest, station])
            continue
        d = o.delta("throughput_per_hour")
        gap = f"{signed(d.mean)} [{signed(d.lo)}; {signed(d.hi)}]"
        rows.append([o.scenario.name, _comma(o.kpis.throughput_per_hour),
                     gap if d.significant else f"belirsiz: {gap}",
                     diff(o, "avg_cycle_time_s", 0), diff(o, "avg_wip", 2), busiest, station])
    return rows


def _scenario_numeric(exp: ScenarioExperiment, layout: Layout) -> tuple[list[str], list[list[Any]]]:
    """Excel için sayısal hücreli tablo (yuvarlanmamış değerler)."""
    names = {w.id: w.name for w in layout.workstations}
    cols = ["Senaryo", "Verim (adet/saat)", "Verim farkı", "Alt sınır (%95)", "Üst sınır (%95)", "Verim sonucu",
            "Çevrim süresi farkı (s)", "Çevrim sonucu", "WIP farkı", "WIP sonucu", "En dolu kaynak", "Doluluk (0–1)",
            "Darboğaz istasyonu"]
    rows = []
    for o in [exp.baseline, *_ordered(exp)]:
        res, util, station = _scenario_common(o, names)
        if o.scenario is None:
            rows.append(["Mevcut durum", o.kpis.throughput_per_hour, *[None] * 8, res, util, station])
            continue
        t, c, w = (o.delta(n) for n in ("throughput_per_hour", "avg_cycle_time_s", "avg_wip"))
        rows.append([o.scenario.name, o.kpis.throughput_per_hour, t.mean, t.lo, t.hi, verdict(t), c.mean, verdict_of(c),
                     w.mean, verdict_of(w), res, util, station])
    return cols, rows


def verdict_of(d: Any) -> str:
    """Yönü KPI'ya göre değişen farklar (çevrim süresi, WIP: azalış iyidir)."""
    return {True: "iyileşme", False: "kötüleşme", None: "belirsiz"}[d.better]


SCENARIO_TITLE = "Kaynak ve yerleşim senaryoları"
COST_TITLE = "Maliyet ve kazanç"
NO_EXPERIMENT = ("Senaryo deneyi çalıştırılmadı: bu yerleşim için kayıtlı deney yok. "
                 "Sonuç tahmin edilmez.")


def _scenario_block(exp: ScenarioExperiment | None, project: Project, alternatives: list[LayoutAlternative],
                    figs: dict[str, dict]) -> dict:
    layout = project.layout
    block: dict[str, Any] = {"id": "resource_scenarios", "title": SCENARIO_TITLE, "sheet": "Senaryolar", "paragraphs": [],
                             "bullets": [], "tables": [], "figures": [], "notes": [], "figures_first": True}
    if exp is None:
        block["paragraphs"] = [NO_EXPERIMENT]
        return block
    figs["scenarios"] = {"caption": "Senaryolar: verim farkı ve %95 aralık",
                         "fig": throughput_figure(exp, layout)}
    table = _table("scenarios", "Senaryo sonuçları", SCENARIO_COLUMNS, scenario_rows(exp, layout))
    table |= {"xl": _scenario_numeric(exp, layout), "number_format": "0.00"}
    stale = [OUTDATED] if outdated(exp.baseline.sim, project) else []
    stale += [OUTDATED_LAYOUT] if layouts_outdated(exp, alternatives) else []
    block.update(bullets=list(exp.findings), tables=[table], figures=["scenarios"], notes=[*stale, *exp.notes])
    return block


def _cost_numeric(c: ScenarioCosts, exp: ScenarioExperiment) -> tuple[list[str], list[list[Any]]]:
    """Excel için sayısal hücreli maliyet tablosu (yuvarlanmamış değerler)."""
    names, cur = {o.scenario.id: o.scenario.name for o in exp.outcomes}, c.currency
    cols = ["Senaryo", *(f"{x} ({cur}/saat)" for x in ("Ek üretim", "Ek kaynak", "Yol", "Net kazanç")), "Alt sınır (%95)", "Üst sınır (%95)",
            "Sonuç", f"Tek seferlik maliyet ({cur})", "Geri ödeme (iş günü)", "Alt sınır (iş günü)", "Üst sınır (iş günü)",
            f"Saatlik maliyeti karşılayan katkı payı ({cur}/adet)"]

    def bounds(i: Any) -> list[float | None]:
        return [i.mean, i.lo, i.hi] if i else [None] * 3

    rows = []
    for r in c.rows:
        n = r.net_per_hour
        outcome = "hesaplanmadı" if n is None else "belirsiz" if not n.significant else "kazanç" if n.mean > 0 else "kayıp"
        rows.append([names[r.scenario_id], r.output_per_hour, r.resources_per_hour, r.travel_per_hour, *bounds(n), outcome, r.one_off,
                     *bounds(r.payback_days), r.break_even_margin])
    return cols, rows


def _cost_block(exp: ScenarioExperiment, costs: ScenarioCosts | None, project: Project) -> dict:
    block: dict[str, Any] = {"id": "scenario_costs", "title": COST_TITLE, "sheet": COST_TITLE, "paragraphs": [], "bullets": [],
                             "tables": [], "figures": [], "notes": []}
    if costs is None or not costs.entered:
        block["paragraphs"] = [NOT_ENTERED if costs else NEEDS_RERUN]
        return block
    values = [(f.label, read_cost(project.cost, f.key)) for f in cost_fields(exp, project)]
    columns = ["Girdi", "Değer"]
    entered = _table("cost_inputs", "Girilen maliyetler", columns, [[n, "girilmedi" if v is None else exact(v)] for n, v in values])
    entered["xl"] = (columns, [["girilmedi" if v is None else v for v in row] for row in values])
    result = _table("scenario_costs", "Senaryoların maliyeti ve kazancı", cost_columns(costs), cost_rows(costs, exp))
    result |= {"xl": _cost_numeric(costs, exp), "number_format": "#,##0.00"}
    block.update(bullets=costs.findings, tables=[entered, result], notes=costs.notes)
    return block


def build_report_context(project: Project, baseline_sim: SimResult, opt: OptimizationResult | None,
                         ai_text: str | None = None, experiment: ScenarioExperiment | None = None) -> dict:
    """14 bölümlük bağlam; TÜM sayılar kaynak nesnelerden okunur (hiçbir sayı elle yazılmaz).

    opt=None: bu yerleşim için optimizasyon yok (Önerilen Yerleşim / Karşılaştırma bölümleri bunu açıkça söyler).
    """
    layout = project.layout
    if experiment is not None and experiment.layout_id != layout.id:
        experiment = None                    # başka yerleşimin deneyi ve optimizasyonu bu raporda kullanılmaz
    if opt is not None and opt.baseline_layout_id != layout.id:
        opt = None
    costs = scenario_costs(experiment, project) if experiment else None
    old_values = experiment is not None and outdated(experiment.baseline.sim, project)
    figs: dict[str, dict] = {}
    notes_global: list[str] = []
    if baseline_sim.layout_id != layout.id:
        notes_global.append(
            f"UYARI: baseline simülasyonu layout '{baseline_sim.layout_id}' için, proje layout'u '{layout.id}'.")
    if outdated(baseline_sim, project):
        notes_global.append(f"UYARI: {OUTDATED} Simülasyonu yeniden çalıştırın.")

    validation = validate_layout(layout)
    edges = project.flow_edges or derive_flow_edges(project)
    routes: RouteSet = compute_routes(layout, edges)
    flow: FlowMetrics = compute_flow_metrics(layout, edges, routes, project)
    bn = analyze_bottlenecks(baseline_sim)
    k = baseline_sim.kpis
    best = _best(opt)

    comparison: ScenarioComparison | None = None
    best_routes: RouteSet | None = None
    best_red: float | None = None
    if best is not None:
        best_routes = compute_routes(best.layout, edges)
        best_red = _reduction_pct(flow.total_distance_m_per_hour, best.flow.total_distance_m_per_hour)
        if best.sim is not None:
            comparison = compare_results(baseline_sim, best.sim, flow, best.flow, project)

    numbers: dict[str, Any] = {
        "d_total_m_per_hour": flow.total_distance_m_per_hour,
        "distance_per_unit_m": flow.distance_per_unit_m,
        "throughput_per_hour": k.throughput_per_hour,
        "completed": k.completed,
        "avg_cycle_time_s": k.avg_cycle_time_s,
        "avg_wip": k.avg_wip,
        "bottleneck_station_id": bn["bottleneck_station_id"],
        "seed": baseline_sim.seed,
        "replications": baseline_sim.config.replications,
        "n_events": len(baseline_sim.events),
        "layout_valid": validation.valid,
    }
    if best is not None:
        numbers["best_alternative_id"] = best.id
        numbers["best_d_total_m_per_hour"] = best.flow.total_distance_m_per_hour
        numbers["best_distance_reduction_pct"] = best_red
    if comparison is not None and comparison.savings is not None:
        numbers["travel_cost_saving_per_hour"] = comparison.savings["travel_cost_per_hour"]

    # Isı haritası verileri (replikasyon 0 olay logundan; saatlik dilim)
    route_order: list[str] = []
    for pr in project.products:
        for step in pr.route:
            if step.station_id not in route_order:
                route_order.append(step.station_id)
    util_grid = station_time_utilization(baseline_sim, layout, 3600.0)
    queue_avg_grid = station_time_queue(baseline_sim, layout, 3600.0, "avg")
    queue_max_grid = station_time_queue(baseline_sim, layout, 3600.0, "max")
    failures = failures_modelled(baseline_sim)
    down, down_grid = station_down(baseline_sim), station_time_down(baseline_sim, layout, 3600.0) if failures else None
    ft_matrix = from_to_matrix(layout, flow, order=route_order)

    sections: list[dict] = []

    # 1 ---------------------------------------------------------------- Proje bilgileri
    fac = layout.facility
    sections.append(_section(1, "project_info", paragraphs=[
        f"Veri etiketi: {project.data_label}" if project.data_label else "Veri etiketi: (belirtilmemiş)"
    ] + notes_global, tables=[_table("project_info", "Proje", ["Alan", "Değer"], [
        ["Proje kimliği", project.id], ["Proje adı", project.name], ["Açıklama", project.description or "—"],
        ["Demo / örnek veri", project.is_demo], ["Veri etiketi", project.data_label or "—"],
        ["Layout", f"{layout.name} ({layout.id}, v{layout.version})"],
        ["Tesis boyutu (m)", f"{fac.width:g} x {fac.height:g}"], ["İstasyon sayısı", len(layout.workstations)],
        ["Koridor sayısı", len(layout.corridors)], ["Engel sayısı", len(layout.obstacles)],
        ["Ürün sayısı", len(project.products)],
        ["Layout doğrulama", "geçerli" if validation.valid else "GEÇERSİZ"],
        ["Rapor tarihi (UTC)", datetime.now(UTC).strftime("%Y-%m-%d %H:%M")],
    ])]))

    # 2 ---------------------------------------------------------------- Yönetici özeti
    bullets = [
        f"Mevcut durumda toplam taşıma mesafesi {flow.total_distance_m_per_hour:.1f} m/saat "
        f"(ürün başına {flow.distance_per_unit_m:.2f} m; rota modu: {mode_label(flow.mode)}).",
        f"Simülasyon (seed {baseline_sim.seed}, {baseline_sim.config.replications} replikasyon): "
        f"verim {k.throughput_per_hour:.2f} adet/saat, ortalama çevrim süresi {k.avg_cycle_time_s:.1f} s, "
        f"ortalama WIP {k.avg_wip:.2f}.",
        (f"Darboğaz adayı: {bn['bottleneck_station_id']}." if bn["bottleneck_station_id"]
         else "Belirgin bir darboğaz istasyonu tespit edilmedi."),
    ]
    empty_modelled = empty_travel_modelled(baseline_sim)
    if empty_modelled:
        share = empty_travel_share(k.total_travel_distance_m, k.empty_travel_distance_m) * 100
        bullets.append(f"Simülasyonda boş seyir {k.empty_travel_distance_m:.0f} m, yüklü taşıma "
                       f"{k.total_travel_distance_m:.0f} m (boş seyrin payı %{share:.1f}).")
    if failures:
        bullets.append(f"Makine arızaları: {summary(baseline_sim, layout)}."
                       + (" Tek koşudur; arıza sayısı ve etkisi şansa bağlıdır." if baseline_sim.config.replications == 1 else ""))
    if opt is None:
        bullets.append("Bu yerleşim için optimizasyon çalıştırılmadı; yerleşim önerisi yok.")
    elif best is None:
        bullets.append("Optimizasyon çalıştırıldı ancak en iyi alternatif belirlenmedi"
                       + (f" ({tr_text('; '.join(opt.infeasibility_notes))})." if opt.infeasibility_notes else "."))
    else:
        red_txt = f"{best_red:.2f}% azalma" if best_red is not None and best_red >= 0 else (
            f"{-best_red:.2f}% ARTIŞ" if best_red is not None else "değişim hesaplanamadı")
        bullets.append(
            f"En iyi alternatif '{best.name}' ({best.id}): taşıma mesafesi "
            f"{flow.total_distance_m_per_hour:.1f} -> {best.flow.total_distance_m_per_hour:.1f} m/saat ({red_txt}).")
        if opt.target_met is not None:
            bullets.append(f"Hedef azaltma {'sağlandı' if opt.target_met else 'SAĞLANAMADI'}.")
    if experiment is not None:
        bullets.append(f"Senaryo deneyi ({experiment.config.replications} tekrar): mevcut verim "
                       f"{_comma(experiment.baseline.kpis.throughput_per_hour)} adet/saat; ayrıntı ve varsayımlar 10. bölümde.")
        if old_values:
            bullets.append(f"UYARI: {OUTDATED} Senaryoları yeniden çalıştırın.")
        bullets.extend(headline(experiment) + (costs.headline if costs else []))
    if not validation.valid:
        bullets.append("UYARI: mevcut layout doğrulamadan geçemedi; sonuçlar dikkatle yorumlanmalı.")
    sections.append(_section(2, "executive_summary", bullets=bullets))

    # 3 ---------------------------------------------------------------- Mevcut layout
    figs["layout_current"] = {"caption": "Mevcut yerleşim (çakışmalar kırmızı)",
                              "fig": layout_figure(layout, validation.issues)}
    st_rows = [[w.id, w.name, kind_label(w.kind.value), w.x, w.y, w.width, w.length, w.rotation.value, w.processing_time_s,
                w.setup_time_s, w.capacity, w.fixed] for w in layout.workstations]
    tables3 = [_table("stations", "İstasyonlar", ["kimlik", "ad", "tür", "x (m)", "y (m)", "genişlik (m)",
                                                  "uzunluk (m)", "dönüş (°)", "işlem (s)", "hazırlık (s)", "kapasite", "sabit"], st_rows)]
    if validation.issues:
        tables3.append(_table("validation", "Doğrulama bulguları", ["kod", "önem", "mesaj", "varlıklar"],
                              [[i.code, severity_label(i.severity.value), i.message, ", ".join(i.entity_ids)]
                               for i in validation.issues]))
    sections.append(_section(3, "current_layout", paragraphs=[
        f"Doğrulama: {'geçerli' if validation.valid else 'GEÇERSİZ'}, {len(validation.issues)} bulgu."],
        tables=tables3, figures=["layout_current"]))

    # 4 ---------------------------------------------------------------- Malzeme akışı
    ft_rows = [[c.from_id, c.to_id, c.moves_per_hour, c.distance_m, c.metres_per_hour] for c in flow.cells]
    veh_rows = [["Operatör yürüyüşü", flow.operator_walking_m_per_hour], ["Forklift", flow.forklift_m_per_hour],
                ["AGV", flow.agv_m_per_hour], ["Toplam (D_total)", flow.total_distance_m_per_hour]]
    p4 = [f"Taşıma süresi toplamı: {flow.transport_time_s_per_hour:.1f} s/saat. Rota modu: {mode_label(flow.mode)}."]
    if flow.material_handling_cost_per_hour is not None:
        cur = project.cost.currency if project.cost else ""
        p4.append(f"Taşıma maliyeti: {flow.material_handling_cost_per_hour:.2f} {cur}/saat"
                  + (" (varsayımsal birim maliyet)." if project.cost and project.cost.assumed else "."))
    else:
        p4.append(f"Taşıma maliyeti {NOT_COMPUTED} (maliyet verisi yok).")
    p4.append("Buradaki taşıma mesafeleri (D_total) yalnız yüklü taşımayı kapsar; boş seyir simülasyon "
              "sonuçlarında ayrıca verilir.")
    if routes.unreachable:
        p4.append("ULAŞILAMAYAN rotalar: " + "; ".join(f"{a}->{b} ({v})" for a, b, v in routes.unreachable))
    figs["heatmap_from_to"] = {"caption": "From-To ısı haritası (m/saat; sıra = ürün rotası)",
                               "fig": from_to_figure(ft_matrix, "metres")}
    sections.append(_section(4, "material_flow", paragraphs=p4, figures=["heatmap_from_to"], tables=[
        _table("from_to", "From-To tablosu", ["Nereden", "Nereye", "hareket/saat", "mesafe (m)", "m/saat"], ft_rows),
        _table("vehicle_distance", "Araç bazında mesafe (m/saat)", ["Araç", "m/saat"], veh_rows)]))

    # 5 ---------------------------------------------------------------- Spaghetti
    figs["spaghetti_current"] = {"caption": "Spaghetti chart — mevcut durum",
                                 "fig": spaghetti_figure(layout, routes, flow, title="Spaghetti — mevcut durum")}
    density = heatmap_figure(layout, routes, flow)
    density.update_layout(title_text=density.layout.title.text.replace(f"({routes.mode})",
                                                                       f"({mode_label(routes.mode)})"))
    figs["heatmap_current"] = {"caption": "Akış yoğunluğu ısı haritası", "fig": density}
    sections.append(_section(5, "spaghetti", paragraphs=[
        "Çizgi kalınlığı hareket sıklığını, renk aracı gösterir; rotalar koridor ağı üzerindeki gerçek yollardır."
        if routes.mode == "network" else
        f"UYARI: rota modu '{mode_label(routes.mode)}' — çizgiler gerçek koridor yolu DEĞİLDİR."],
        figures=["spaghetti_current", "heatmap_current"]))

    # 6 ---------------------------------------------------------------- Sim parametreleri
    cfg = baseline_sim.config
    sections.append(_section(6, "sim_parameters", tables=[
        _table("sim_config", "Simülasyon konfigürasyonu", ["Parametre", "Değer"], [
            ["Süre (s)", cfg.duration_s], ["Isınma (s)", cfg.warmup_s], ["Seed", cfg.seed],
            ["Replikasyon", cfg.replications], ["Varış süreci", arrival_label(cfg.arrival)],
            ["İşlem süresi değişkenliği", variability_label(cfg.processing_variability)]]),
        _table("resources", "Kaynaklar", ["Araç", "adet", "hız (m/s)", "yükleme (s)", "boşaltma (s)"],
               [[vehicle_label(r.vehicle.value), r.count, r.speed_mps, r.load_time_s, r.unload_time_s] for r in cfg.resources]),
        *([_table("failures", "Makine arızaları (girilen ortalamalar)",
                  ["istasyon", "arıza aralığı (saat)", "tamir süresi (dakika)"],
                  [[i, *to_entry(f)] for i, f in in_layout(layout, cfg.failures).items()])] if failures else []),
        _table("products", "Ürünler", ["kimlik", "ad", "varış/saat", "parti", "rota"],
               [[p.id, p.name, p.arrival_rate_per_hour, p.batch_size, " > ".join(s.station_id for s in p.route)]
                for p in project.products])]))

    # 7 ---------------------------------------------------------------- Sim sonuçları
    kpi_values = k.model_dump()
    unmodelled = (() if empty_modelled else ("empty_travel_distance_m", "avg_empty_wait_s")) + (
        () if failures else ("avg_repair_wait_s",))
    kpi_rows = [[kpi_label(n), "modellenmedi" if n in unmodelled else v, _kpi_unit(n)] for n, v in kpi_values.items()]
    et = Counter(e.type.value for e in baseline_sim.events)
    t7 = [
        _table("kpis", "KPI'lar (mevcut durum)", ["KPI", "değer", "birim"], kpi_rows, internal=list(kpi_values)),
        _table("station_stats", "İstasyon istatistikleri",
               ["istasyon", "kullanım", *(["arızada", "arıza sayısı"] if failures else []), "ort. kuyruk bekleme (s)",
                "maks. kuyruk", "işlenen", "ort. işlem (s)", "ort. hazırlık (s)"],
               [[s.station_id, s.utilization, *(down.get(s.station_id, (None, None)) if failures else ()), s.avg_queue_wait_s,
                 s.max_queue_len, s.processed, s.avg_process_s, s.avg_setup_s] for s in baseline_sim.stations]),
        _table("resource_stats", "Kaynak istatistikleri",
               ["araç", "kullanım", "yüklü mesafe (m)", "meşgul (s)", "boş seyir (m)"],
               [[vehicle_label(r.vehicle.value), r.utilization, r.distance_m, r.busy_s,
                 r.empty_travel_m if empty_modelled else "modellenmedi"] for r in baseline_sim.resources]),
        _table("event_summary", "Olay özeti (replikasyon 0)", ["olay tipi", "adet"],
               [[event_label(t), n] for t, n in sorted(et.items())]),
    ]
    if baseline_sim.ci95:
        t7.append(_table("ci95", "%95 güven aralıkları", ["KPI", "ortalama", "alt", "üst", "n"],
                         [[kpi_label(n), c.mean, c.lo, c.hi, c.n] for n, c in baseline_sim.ci95.items()],
                         internal=list(baseline_sim.ci95)))
    figs["util"] = {"caption": "İstasyon kullanım oranları", "fig": _fig_utilization(baseline_sim)}
    figs["heatmap_util"] = {"caption": "Saatlik doluluk (istasyon × zaman, replikasyon 0)",
                            "fig": time_grid_figure(util_grid, "Saatlik doluluk")}
    if down_grid:
        figs["heatmap_down"] = {"caption": "Saatlik arıza (istasyon × zaman, replikasyon 0)",
                                "fig": time_grid_figure(down_grid, "Saatlik arıza")}
    sections.append(_section(7, "sim_results", paragraphs=[tr_text(n) for n in baseline_sim.notes], tables=t7,
                             figures=["util", "heatmap_util", *(["heatmap_down"] if down_grid else [])]))

    # 8 ---------------------------------------------------------------- Darboğaz
    figs["time_breakdown"] = {"caption": "Süre ayrışımı", "fig": _fig_time_breakdown(bn)}
    figs["heatmap_queue"] = {"caption": "Saatlik ortalama kuyruk (istasyon × zaman, replikasyon 0)",
                             "fig": time_grid_figure(queue_avg_grid, "Saatlik ortalama kuyruk")}
    sections.append(_section(8, "bottleneck", bullets=list(bn["findings"]), tables=[
        _table("bottleneck_ranking", "Darboğaz sıralaması",
               ["sıra", "istasyon", "skor", "kullanım", *(["arızada"] if failures else []), "ort. kuyruk bekleme (s)",
                "maks. kuyruk", "doygun"],
               [[r["rank"], r["station_id"], r["score"], r["utilization"],
                 *([down.get(r["station_id"], (None,))[0]] if failures else []), r["avg_queue_wait_s"], r["max_queue_len"],
                 r["saturated"]] for r in bn["ranking"]]),
        _table("resource_constraints", "Kaynak kısıtları", ["araç", "kullanım", "yüklü mesafe (m)", "doygun"],
               [[vehicle_label(r["vehicle"]), r["utilization"], r["distance_m"], r["saturated"]]
                for r in bn["resource_constraints"]])],
        figures=["time_breakdown", "heatmap_queue"]))

    # 9 ---------------------------------------------------------------- Önerilen layout
    if opt is None:
        sections.append(_section(9, "proposed_layout", paragraphs=[
            "Bu yerleşim için optimizasyon çalıştırılmadı; önerilen yerleşim yok."]))
    else:
        alt_rows = [[a.id, a.name, algorithm_label(a.algorithm), a.objective, a.flow.total_distance_m_per_hour,
                     _reduction_pct(flow.total_distance_m_per_hour, a.flow.total_distance_m_per_hour),
                     a.validation.valid, ", ".join(a.moved_station_ids)] for a in opt.alternatives]
        p9 = [tr_text(opt.rationale)] if opt.rationale else []
        p9 += [f"Uygulanabilirlik notu: {tr_text(n)}" for n in opt.infeasibility_notes]
        t9 = [_table("alternatives", "Alternatifler",
                     ["kimlik", "ad", "algoritma", "amaç", "D_total (m/sa)", "mesafe azalması %", "geçerli", "taşınan"],
                     alt_rows)]
        f9: list[str] = []
        if best is None or best_routes is None:
            p9.append("En iyi alternatif belirlenmedi.")
        else:
            moved = []
            for sid in best.moved_station_ids:
                a, b = layout.station(sid), best.layout.station(sid)
                moved.append([sid, a.x, a.y, a.rotation.value, b.x, b.y, b.rotation.value])
            t9.append(_table("moved", "Taşınan istasyonlar", ["istasyon", "eski x", "eski y", "eski dönüş",
                                                              "yeni x", "yeni y", "yeni dönüş"], moved))
            figs["layout_proposed"] = {"caption": f"Önerilen yerleşim — {best.name}",
                                       "fig": layout_figure(best.layout, best.validation.issues)}
            figs["before_after"] = {"caption": "Önce / sonra spaghetti", "fig": before_after_figure(
                (layout, routes, flow), (best.layout, best_routes, best.flow))}
            f9 += ["layout_proposed", "before_after"]
        sections.append(_section(9, "proposed_layout", paragraphs=p9, tables=t9, figures=f9))

    # 10 --------------------------------------------------------------- Senaryo karşılaştırması
    if comparison is None:
        why = "Bu yerleşim için optimizasyon çalıştırılmadı." if opt is None else (
            "En iyi alternatif yok." if best is None else "En iyi alternatifin simülasyon sonucu yok (sim=None).")
        sections.append(_section(10, "scenario_comparison", paragraphs=[f"Karşılaştırma yapılamadı: {why}"]))
    else:
        figs["kpi_deltas"] = {"caption": "KPI değişimi (%)", "fig": _fig_deltas(comparison)}
        assert best is not None and best.sim is not None
        compare_grid = station_time_utilization(best.sim, best.layout, 3600.0)
        figs["heatmap_compare"] = {
            "caption": f"Saatlik doluluk: mevcut / {best.name} (ortak renk ölçeği)",
            "fig": time_grid_compare_figure(util_grid, compare_grid, ("Mevcut", best.name))}
        effect = None if old_values else layout_effect_sentence(experiment, best.layout)
        repeated = [f"Aynı yerleşimin {effect} Ayrıntı: {SCENARIO_TITLE}."] if effect else []
        sections.append(_section(10, "scenario_comparison", paragraphs=[
            f"Mevcut durum: {comparison.baseline_id}; senaryo: {comparison.scenario_id}. Aynı seed (CRN): "
            f"{'evet' if comparison.same_seed else 'HAYIR'}; seed {comparison.seed}; "
            f"replikasyon {comparison.replications}."] + [tr_text(n) for n in comparison.notes] + repeated, tables=[
            _table("comparison", "KPI karşılaştırması",
                   ["KPI", "birim", "mevcut", "senaryo", "fark", "fark %", "daha iyi"],
                   [[kpi_label(d.name), d.unit, d.baseline, d.scenario, d.delta_abs, d.delta_pct,
                     "—" if d.better is None else ("evet" if d.better else "hayır")] for d in comparison.deltas],
                   internal=[d.name for d in comparison.deltas])],
            figures=["kpi_deltas", "heatmap_compare"]))

    sections[-1]["sub"] = _scenario_block(experiment, project, opt.alternatives if opt else [], figs)
    if experiment is not None:
        sections[-1]["sub"]["sub"] = _cost_block(experiment, costs, project)

    # 11 --------------------------------------------------------------- İyileştirme KPI'ları
    if comparison is None:
        sections.append(_section(11, "improvement_kpis", paragraphs=[
            "İyileştirme KPI'ları hesaplanamadı: karşılaştırılacak senaryo sonucu yok. "
            f"Tasarruf ve ROI {NOT_COMPUTED}."]))
    else:
        key = {"throughput_per_hour", "avg_cycle_time_s", "avg_wip", "total_travel_distance_m",
               "flow.total_distance_m_per_hour"}
        main = [d for d in comparison.deltas if d.name in key]
        rows = [[kpi_label(d.name), d.unit, d.baseline, d.scenario, d.delta_pct] for d in main]
        p11 = [n for n in comparison.notes if n == SINGLE_RUN_NOTE] + repeated        # tablo aynı tek koşudan gelir
        t11 = [_table("improvement", "Anahtar KPI'lar", ["KPI", "birim", "mevcut", "senaryo", "fark %"], rows,
                      internal=[d.name for d in main])]
        if not comparison.comparable:
            p11.append(f"Tasarruf ve ROI {NOT_COMPUTED}: {comparison.mismatch}.")
        elif project.cost is None or comparison.savings is None:
            p11.append(f"Tasarruf ve ROI {NOT_COMPUTED}: proje için maliyet verisi (CostConfig) tanımlı değil.")
        else:
            cur = project.cost.currency
            sv = comparison.savings
            t11.append(_table("savings", f"Taşıma maliyeti tasarrufu ({cur}/saat)", ["kalem", "değer"], [
                ["mevcut durum taşıma maliyeti", sv["baseline_travel_cost_per_hour"]],
                ["senaryo taşıma maliyeti", sv["scenario_travel_cost_per_hour"]],
                ["tasarruf", sv["travel_cost_per_hour"]]]))
            p11.append("Tasarruf yalnız katedilen mesafe (yüklü + boş seyir) x birim maliyetten hesaplanır."
                       + (" Birim maliyetler VARSAYIMSALDIR." if project.cost.assumed else ""))
            p11.append("ROI hesaplanamadı: senaryo deneyi eski arıza değerleriyle hesaplandı." if old_values
                       else layout_payback(costs, experiment, best.layout))
        sections.append(_section(11, "improvement_kpis", paragraphs=p11, tables=t11))   # KPI değişim grafiği 10. bölümde

    # 12 --------------------------------------------------------------- AI
    if ai_text:
        from backend.agent.task_logger import mask_text
        ai_text = mask_text(ai_text)
        sections.append(_section(12, "ai_recommendations", paragraphs=[
            ai_text, "Not: AI yorumu yalnız bu raporda hesaplanmış metriklere dayanmalıdır; sayıların kaynağı "
            "raporun tablolarıdır."], bullets=list(bn["findings"])))
    else:
        sections.append(_section(12, "ai_recommendations", paragraphs=[
            "AI önerisi üretilmedi (AI metni sağlanmadı). Aşağıdaki maddeler yalnız hesaplanmış darboğaz "
            "analizinden gelir."], bullets=list(bn["findings"])))

    # 13 --------------------------------------------------------------- Varsayımlar
    ass = [f"Modellenmeyenler: {', '.join(baseline_sim.not_modelled)}."] if baseline_sim.not_modelled else []
    ass += [tr_text(n) for n in baseline_sim.notes]
    if project.data_label:
        ass.append(f"Veri etiketi: {project.data_label}")
    if project.cost is not None and project.cost.assumed:
        ass.append("Maliyet birimleri varsayımsaldır.")
    if project.cost is None:
        ass.append("Maliyet verisi yok: tasarruf/ROI hesaplanmadı.")
    if flow.mode != "network":
        ass.append(f"Akış mesafeleri '{mode_label(flow.mode)}' yaklaşımıyla hesaplandı (gerçek koridor mesafesi değil).")
    if opt is not None:
        ass += [f"Optimizasyon: {tr_text(n)}" for n in opt.infeasibility_notes]
    sections.append(_section(13, "assumptions", bullets=ass))

    # 14 --------------------------------------------------------------- Metodoloji
    meth = [["Mevcut durum seed", baseline_sim.seed], ["Replikasyon", cfg.replications], ["Süre (s)", cfg.duration_s],
            ["Isınma (s)", cfg.warmup_s], ["Rota modu", mode_label(routes.mode)],
            ["Python kütüphaneleri", ", ".join(f"{p} {_version(p)}" for p in
                                               ("simpy", "networkx", "numpy", "plotly", "pydantic"))]]
    if opt is not None:
        oc = opt.config
        meth += [["Optimizasyon algoritması", f"{algorithm_label(oc.algorithm)} ({oc.algorithm})"], ["Optimizasyon seed", oc.seed],
                 ["İterasyon", oc.iterations], ["Alternatif sayısı", oc.n_alternatives],
                 ["Amaç ağırlıkları", weights_label(oc.weights.model_dump())],
                 ["Alternatifler simüle edildi", oc.simulate_alternatives]]
    if comparison is not None:
        meth += [["Karşılaştırma seed", comparison.seed], ["Ortak rastgele sayı (CRN)", comparison.same_seed]]
    if experiment is not None:
        seed0 = experiment.baseline.sim.seed
        meth += [["Senaryo tekrar sayısı", experiment.config.replications],
                 ["Senaryo seed aralığı", f"{seed0}–{seed0 + experiment.config.replications - 1}"],
                 ["Senaryo işlem süresi", variability_label(experiment.config.processing_variability.split("(")[0])]]
    sections.append(_section(14, "methodology", paragraphs=[
        "Aynı proje, aynı seed ve parametrelerle simülasyon ve rotalama yeniden çalıştırıldığında aynı sonuçlar "
        "elde edilir. Hesaplamalar domain modüllerinde yapılır; rapor yalnız bu sonuçları sunar.",
        "Isı haritası doluluk tanımı: dilimdeki işlem meşguliyeti / (kapasite × dilim uzunluğu). Meşguliyet, "
        "simülasyon olay logundaki PROCESS_STARTED ile PROCESS_FINISHED olayları arasındaki süredir (hazırlık "
        "süresi dahil); ufukta yarım kalan işlem süre sonunda kesilir. Yalnız replikasyon 0 olay logu kullanılır.",
        *(["Arızada geçen süre: MACHINE_FAILED ile MACHINE_REPAIRED olayları arasındaki süre / (kapasite × dilim uzunluğu). Bu süre "
           "doluluğa girmez; tamirden sonra operatör beklenen süre ikisine de girmez. Arıza değeri girilmeyen istasyonda bu sayılar "
           "\"—\" yazılır."] if failures else []),
        "Isı haritası kuyruk tanımı: QUEUE_ENTERED ile PROCESS_STARTED olayları arasında bekleyen parti sayısıdır; "
        "istasyon kaynağını bekleyenleri ve operatör bekleyenleri birlikte sayar. Simülasyonun raporladığı en "
        "büyük kuyruk (maks. kuyruk) yalnız istasyon kaynağının kuyruğunu giriş anında sayar, operatör "
        "bekleyenleri saymaz; bu nedenle iki değer birebir eşleşmeyebilir.",
        "From-To ısı haritası: değerler akış analizi çıktısındaki (FlowMetrics.cells) istasyon çifti hücrelerinden "
        "gelir; istasyon sırası ürün rotası sırasıdır."],
        tables=[_table("methodology", "Parametreler", ["Parametre", "Değer"], meth)]))

    return {
        "title": f"FactoryFlow AI Mühendislik Raporu — {project.name}",
        "project_id": project.id,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "data_label": project.data_label,
        "has_optimization": opt is not None,
        "numbers": numbers,
        "sections": sections,
        "_figures": figs,
        "_png": {},
        "_objects": {"project": project, "baseline_sim": baseline_sim, "opt": opt, "best": best, "flow": flow,
                     "routes": routes, "best_routes": best_routes, "comparison": comparison,
                     "validation": validation,
                     "util_grid": util_grid, "queue_avg_grid": queue_avg_grid, "queue_max_grid": queue_max_grid,
                     "down_grid": down_grid,
                     "from_to": ft_matrix, "experiment": experiment},
    }


def export_html(ctx: dict, out_dir: Path) -> Path:
    from backend.reporting.exporters import export_html as _f
    return _f(ctx, out_dir)


def export_pdf(ctx: dict, out_dir: Path) -> Path:
    from backend.reporting.exporters import export_pdf as _f
    return _f(ctx, out_dir)


def export_excel(ctx: dict, out_dir: Path) -> Path:
    from backend.reporting.exporters import export_excel as _f
    return _f(ctx, out_dir)


def export_png(ctx: dict, out_dir: Path) -> list[Path]:
    from backend.reporting.exporters import export_png as _f
    return _f(ctx, out_dir)


def delta_figure(cmp: ScenarioComparison) -> go.Figure:
    """KPI değişim (%) çubuk grafiği (UI ve rapor ortak kullanır)."""
    return _fig_deltas(cmp)
