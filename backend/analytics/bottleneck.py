"""[SimPy Engineer] Darboğaz analizi ve senaryo karşılaştırması. Tüm sayılar SimResult'tan hesaplanır."""
from __future__ import annotations

from backend.analytics.kpi_labels import kpi_label
from backend.analytics.machine_failures import failures_modelled
from backend.schemas import (
    FlowMetrics,
    KpiDelta,
    Project,
    ScenarioComparison,
    SimKPIs,
    SimResult,
)

MIN_BOTTLENECK_UTIL = 0.05   # çalışma + arıza payı bunun altındaysa hiçbir istasyon darboğaz ilan edilmez
SATURATED_UTIL = 0.85
W_UTIL, W_WAIT, W_QLEN = 0.5, 0.3, 0.2

# Yalnız gösterim adları; sözlük anahtarları (time_breakdown_s, vehicle) değişmez.
_POOL_LABEL = {"operator": "Operatör havuzu", "forklift": "Forklift filosu", "agv": "AGV filosu"}
BREAKDOWN_LABELS = {
    "processing_s": "İşlem", "setup_s": "Hazırlık", "transport_s": "Taşıma", "loadunload_s": "Yükleme/boşaltma",
    "resource_wait_s": "Kaynak bekleme",
    "empty_wait_s": "Aracın boş gelişini bekleme", "queue_s": "Kuyrukta bekleme", "repair_wait_s": "Tamiri bekleme",
}


def analyze_bottlenecks(result: SimResult) -> dict:
    """Utilization + kuyruk bekleme + max kuyruk üzerinden sıralı darboğaz listesi (hesaplanmış sayılarla).

    Skor = 0.5*(utilization + down_share) + 0.3*(bekleme / en büyük bekleme) + 0.2*(max_queue_len / max max_queue_len).
    Arızada geçen süre de kullanılamayan kapasitedir. Bekleme avg_queue_wait_s'tir; arıza modellendiyse avg_wait_so_far_s: hattı
    durduran makinenin önündekiler işlenmeye hiç başlamaz, ilk ortalama onları görmez. Arızasız koşuda puan değişmez.
    """
    sts = result.stations
    failures = failures_modelled(result)
    waits = [s.avg_wait_so_far_s if failures else s.avg_queue_wait_s for s in sts]
    max_wait = max(waits, default=0.0)
    max_q = max((s.max_queue_len for s in sts), default=0)
    ranking = []
    for s, wait in zip(sts, waits, strict=True):
        taken = s.utilization + s.down_share
        score = (
            W_UTIL * taken
            + W_WAIT * (wait / max_wait if max_wait > 0 else 0.0)
            + W_QLEN * (s.max_queue_len / max_q if max_q > 0 else 0.0)
        )
        ranking.append({
            "station_id": s.station_id, "score": score, "utilization": s.utilization,
            "down_share": s.down_share, "avg_queue_wait_s": s.avg_queue_wait_s, "max_queue_len": s.max_queue_len,
            "processed": s.processed, "saturated": taken >= SATURATED_UTIL,
        })
    ranking.sort(key=lambda r: (-r["score"], -r["utilization"], r["station_id"]))
    top = ranking[0] if ranking else None
    bid = top["station_id"] if top and top["utilization"] + top["down_share"] >= MIN_BOTTLENECK_UTIL else None
    for i, r in enumerate(ranking, 1):
        r["rank"] = i
    resource_constraints = [
        {"vehicle": r.vehicle.value, "utilization": r.utilization, "distance_m": r.distance_m,
         "empty_travel_m": r.empty_travel_m, "saturated": r.utilization >= SATURATED_UTIL}
        for r in sorted(result.resources, key=lambda r: -r.utilization)
    ]
    k = result.kpis
    breakdown = {
        "processing_s": k.avg_processing_s, "setup_s": k.avg_setup_s, "transport_s": k.avg_transport_s,
        "loadunload_s": k.avg_loadunload_s, "resource_wait_s": k.avg_resource_wait_s,
        "empty_wait_s": k.avg_empty_wait_s, "queue_s": k.avg_queue_s,
    }
    if failures:
        breakdown["repair_wait_s"] = k.avg_repair_wait_s
    total = sum(breakdown.values())
    shares = {n: (v / total if total > 0 else 0.0) for n, v in breakdown.items()}
    findings: list[str] = []
    if bid:
        t = top
        findings.append(
            f"Darboğaz adayı: {bid} (kullanım %{t['utilization'] * 100:.1f}{down_text(t)}, ort. kuyruk bekleme "
            f"{t['avg_queue_wait_s']:.0f} s, maks. kuyruk {t['max_queue_len']})."
        )
    for rc in resource_constraints:
        if rc["saturated"]:
            pool = _POOL_LABEL.get(rc["vehicle"], rc["vehicle"])
            findings.append(f"{pool} doygun (kullanım %{rc['utilization'] * 100:.1f}).")
    if total > 0:
        dom = max(shares, key=shares.get)
        findings.append(f"Ürün başına süre dağılımında en büyük pay: {BREAKDOWN_LABELS[dom].lower()} (%{shares[dom] * 100:.1f}).")
    return {
        "bottleneck_station_id": bid,
        "ranking": ranking,
        "resource_constraints": resource_constraints,
        "time_breakdown_s": breakdown,
        "time_breakdown_share": shares,
        "findings": findings,
    }


def down_text(ranked: dict) -> str:
    """Bulgu cümlesine arıza payı; istasyon hiç bozulmadıysa boş."""
    return f", arızada %{ranked['down_share'] * 100:.1f}" if ranked["down_share"] else ""


# ad -> (birim, daha iyi yön: +1 yüksek iyi, -1 düşük iyi, 0 belirsiz)
_KPI_META: dict[str, tuple[str, int]] = {
    "throughput_per_hour": ("adet/saat", +1),
    "completed": ("adet", +1),
    "avg_cycle_time_s": ("s", -1),
    "avg_lead_time_s": ("s", -1),
    "avg_wip": ("adet", -1),
    "avg_queue_wait_s": ("s", -1),
    "max_queue_len": ("adet", -1),
    "total_travel_distance_m": ("m", -1),
    "total_travel_time_s": ("s", -1),
    "empty_travel_distance_m": ("m", -1),
    "avg_processing_s": ("s", 0),
    "avg_setup_s": ("s", 0),
    "avg_transport_s": ("s", -1),
    "avg_loadunload_s": ("s", -1),
    "avg_resource_wait_s": ("s", -1),
    "avg_empty_wait_s": ("s", -1),
    "avg_queue_s": ("s", -1),
    "avg_repair_wait_s": ("s", -1),
}
_FLOW_META = {
    "total_distance_m_per_hour": ("m/saat", -1),
    "distance_per_unit_m": ("m", -1),
    "operator_walking_m_per_hour": ("m/saat", -1),
    "forklift_m_per_hour": ("m/saat", -1),
    "agv_m_per_hour": ("m/saat", -1),
    "transport_time_s_per_hour": ("s/saat", -1),
}


def _delta(name: str, unit: str, direction: int, b: float, s: float) -> KpiDelta:
    d = s - b
    return KpiDelta(
        name=name, unit=unit, baseline=b, scenario=s, delta_abs=d,
        delta_pct=(d / b * 100.0) if b != 0 else None,
        better=None if (direction == 0 or d == 0) else (d > 0) == (direction > 0),
    )


def kpi_meta(*runs: SimResult) -> dict[str, tuple[str, int]]:
    """Gösterilecek KPI'lar. Hiçbir koşuda arıza modellenmediyse tamir bekleme satırı yoktur: 0 yazmak "hiç beklemedi" demek olurdu."""
    shown = any(map(failures_modelled, runs))
    return {n: m for n, m in _KPI_META.items() if shown or n != "avg_repair_wait_s"}


def empty_travel_modelled(r: SimResult) -> bool:
    """Koşuda boş seyir modellendi mi? Eski kayıtlarda config alanı yoktur (varsayılan True okunur); belirleyici
    olan sonucun kendi `not_modelled` listesidir."""
    return r.config.empty_travel and "boş seyir" not in r.not_modelled


def scope_mismatch(a: SimResult, b: SimResult) -> str | None:
    """İki koşunun modeli farklıysa nedeni; aynıysa None. Farklıysa fark iyileşme sayılmaz, tasarruf hesaplanmaz."""
    if empty_travel_modelled(a) != empty_travel_modelled(b):
        return "koşulardan yalnız birinde boş seyir modellendi"
    if a.config.failures != b.config.failures:
        return "koşuların makine arızası değerleri farklı"
    return None


def empty_travel_share(loaded_m: float, empty_m: float) -> float:
    """Boş seyrin katedilen toplam mesafedeki payı (0–1); hiç hareket yoksa 0."""
    total = loaded_m + empty_m
    return empty_m / total if total > 0 else 0.0


def _travel_cost_per_hour(r: SimResult, project: Project) -> float:
    """Katedilen her metre (yüklü + boş) birim maliyetle çarpılır."""
    window_h = (r.config.duration_s - r.config.warmup_s) / 3600.0
    cpm = project.cost.cost_per_meter
    return sum((rs.distance_m + rs.empty_travel_m) * cpm.get(rs.vehicle, 0.0) for rs in r.resources) / window_h


SINGLE_RUN_NOTE = ("Tek koşu karşılaştırması: farkın büyüklüğü bu rastgele akışa özeldir. Güven aralığı için "
                   "replikasyon sayısını artırın.")


def compare_results(baseline: SimResult, scenario: SimResult, baseline_flow: FlowMetrics | None = None,
                    scenario_flow: FlowMetrics | None = None, project: Project | None = None) -> ScenarioComparison:
    """KPI deltaları; tasarruf yalnız project.cost varsa. Model kapsamı farklı koşularda yön (better) belirtilmez."""
    mismatch = scope_mismatch(baseline, scenario)
    comparable = mismatch is None
    deltas = [
        _delta(n, u, d if comparable else 0, float(getattr(baseline.kpis, n)), float(getattr(scenario.kpis, n)))
        for n, (u, d) in kpi_meta(baseline, scenario).items()
        if n in SimKPIs.model_fields
    ]
    notes: list[str] = []
    if mismatch:
        notes.append(f"{mismatch[0].upper()}{mismatch[1:]}: simülasyon farkları model değişikliğini de içerir, "
                     "iyileşme olarak yorumlanamaz. İki tarafı da aynı ayarla yeniden çalıştırın.")
    if baseline_flow is not None and scenario_flow is not None:
        for n, (u, d) in _FLOW_META.items():
            deltas.append(_delta(f"flow.{n}", u, d, float(getattr(baseline_flow, n)), float(getattr(scenario_flow, n))))
    elif baseline_flow is not None or scenario_flow is not None:
        notes.append("Yalnız bir tarafta FlowMetrics var; akış (mesafe) deltaları hesaplanmadı.")
    same_seed = baseline.config.seed == scenario.config.seed
    if not same_seed:
        notes.append("Seed'ler farklı: ortak rastgele sayı (CRN) yok; farklar rastgelelikten de gelebilir.")
    if baseline.config.replications != scenario.config.replications:
        notes.append("Replikasyon sayıları farklı; karşılaştırma dikkatle yorumlanmalı.")
    elif baseline.config.replications == 1:
        notes.append(SINGLE_RUN_NOTE)
    if (baseline.config.duration_s, baseline.config.warmup_s) != (scenario.config.duration_s, scenario.config.warmup_s):
        notes.append("Süre/ısınma farklı; saatlik normalize edilmiş büyüklükler karşılaştırılmalı.")
    if sorted(baseline.config.resources, key=lambda r: r.vehicle) != sorted(scenario.config.resources, key=lambda r: r.vehicle):
        notes.append("Kaynak adetleri, hızları veya yükleme süreleri farklı; fark yalnız yerleşimden gelmez.")
    if (baseline.config.arrival, baseline.config.processing_variability) != (
            scenario.config.arrival, scenario.config.processing_variability):
        notes.append("Varış veya işlem süresi değişkenliği ayarı farklı.")
    for k in ("avg_cycle_time_s", "throughput_per_hour"):
        bci, sci = baseline.ci95.get(k), scenario.ci95.get(k)
        if bci and sci:
            overlap = bci.lo <= sci.hi and sci.lo <= bci.hi
            notes.append(f"{kpi_label(k)}: %95 güven aralıkları "
                         f"{'örtüşüyor (fark istatistiksel olarak belirsiz)' if overlap else 'örtüşmüyor'}.")
    savings = None
    if project is not None and project.cost is not None and comparable:
        b = _travel_cost_per_hour(baseline, project)
        s = _travel_cost_per_hour(scenario, project)
        savings = {"travel_cost_per_hour": b - s, "baseline_travel_cost_per_hour": b, "scenario_travel_cost_per_hour": s}
        notes.append(
            f"Tasarruf yalnız katedilen mesafe (yüklü + boş seyir) x birim maliyetten ({project.cost.currency}/saat); işgücü maliyeti dahil değil."
            + (" Maliyetler varsayımsaldır." if project.cost.assumed else "")
        )
    return ScenarioComparison(
        baseline_id=baseline.layout_id, scenario_id=scenario.layout_id, deltas=deltas, same_seed=same_seed, comparable=comparable, mismatch=mismatch,
        seed=baseline.config.seed, replications=baseline.config.replications, savings=savings, notes=notes,
    )
