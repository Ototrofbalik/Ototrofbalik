"""[Master Architect] Kaynak senaryosu deneyi: "bir operatör / araç / makine eklersem ne olur?"

Her senaryo, mevcut durumla AYNI seed'lerle (CRN) n replikasyon koşulur. Fark, replikasyon çiftleri üzerinden
eşleştirilmiş t aralığıyla verilir; böylece varış rastgeleliği iki taraftan birden düşer.
"""
from __future__ import annotations

from math import sqrt

import numpy as np
from scipy import stats as sp_stats

from backend.analytics.bottleneck import _KPI_META, SATURATED_UTIL
from backend.schemas import (
    PairedDelta,
    Project,
    ResourceScenario,
    RouteSet,
    ScenarioExperiment,
    ScenarioExperimentConfig,
    ScenarioOutcome,
    SimConfig,
    SimResult,
    VehicleType,
)
from backend.simulation.engine import VEHICLE_TR, SimulationError, _validate, run_simulation


def scenario_name(project: Project, vehicle_delta: dict[VehicleType, int], station_delta: dict[str, int]) -> str:
    """Örn. '+1 operatör, +1 makine (Drilling)'."""
    names = {w.id: w.name for w in project.layout.workstations}
    parts = [f"{n:+d} {VEHICLE_TR[v]}" for v, n in vehicle_delta.items() if n]
    parts += [f"{n:+d} makine ({names.get(s, s)})" for s, n in station_delta.items() if n]
    return ", ".join(parts)


def suggest_scenarios(project: Project, baseline: SimResult | None = None) -> list[ResourceScenario]:
    """Başlangıç önerisi: her kaynak türüne +1; simülasyon varsa darboğaz istasyonuna +1 makine ve
    bununla en dolu kaynağın birlikte artırılması. Sonuç vaat etmez; yalnız denenecek seçenekleri kurar."""
    combos: list[tuple[dict[VehicleType, int], dict[str, int]]] = [
        ({r.vehicle: 1}, {}) for r in project.sim_config.resources if r.count > 0]
    ids = {w.id for w in project.layout.workstations}
    bid = baseline.bottleneck_station_id if baseline else None
    if bid in ids:
        combos.append(({}, {bid: 1}))
        if baseline.resources:
            top = max(baseline.resources, key=lambda r: r.utilization)
            combos.append(({top.vehicle: 1}, {bid: 1}))
    return [ResourceScenario(id=f"sc-{i}", name=scenario_name(project, v, s), vehicle_delta=v, station_capacity_delta=s)
            for i, (v, s) in enumerate(combos, 1)]


def apply_scenario(project: Project, sc: ResourceScenario) -> Project:
    """Senaryo adetleri uygulanmış proje kopyası (girdi değişmez). Geçersiz adet => SimulationError."""
    resources = []
    known = {r.vehicle for r in project.sim_config.resources}
    for v, n in sc.vehicle_delta.items():
        if n and v not in known:
            raise SimulationError(f"Senaryo '{sc.name}': projede {VEHICLE_TR[v]} kaynağı tanımlı değil (hız ve süreleri bilinmiyor).")
    for r in project.sim_config.resources:
        n = r.count + sc.vehicle_delta.get(r.vehicle, 0)
        if n < 0:
            raise SimulationError(f"Senaryo '{sc.name}': {VEHICLE_TR[r.vehicle]} adedi {n} olamaz.")
        resources.append(r.model_copy(update={"count": n}))
    ids = {w.id for w in project.layout.workstations}
    unknown = sorted(set(sc.station_capacity_delta) - ids)
    if unknown:
        raise SimulationError(f"Senaryo '{sc.name}': bilinmeyen istasyon {unknown}.")
    stations = []
    for w in project.layout.workstations:
        c = w.capacity + sc.station_capacity_delta.get(w.id, 0)
        if c < 1:
            raise SimulationError(f"Senaryo '{sc.name}': {w.name} makine adedi {c} olamaz.")
        stations.append(w.model_copy(update={"capacity": c}))
    return project.model_copy(update={
        "layout": project.layout.model_copy(update={"workstations": stations}),
        "sim_config": project.sim_config.model_copy(update={"resources": resources})})


# Üretim arttıkça doğal olarak büyüyen toplamlar: adet senaryosunda tek başına iyi/kötü sayılmaz
_SCALES_WITH_OUTPUT = {"total_travel_distance_m", "total_travel_time_s", "empty_travel_distance_m"}


def paired_deltas(base: SimResult, scen: SimResult) -> list[PairedDelta]:
    """Replikasyon i'nin iki taraftaki farkı üzerinden ortalama ± t(0.975, n-1)·s/√n."""
    n = len(base.replication_kpis)
    if n < 2 or n != len(scen.replication_kpis):
        raise SimulationError("Eşleştirilmiş karşılaştırma için iki tarafta eşit ve en az 2 replikasyon gerekir.")
    tcrit = float(sp_stats.t.ppf(0.975, n - 1))
    out = []
    for name, (unit, direction) in _KPI_META.items():
        b = np.array([float(getattr(k, name)) for k in base.replication_kpis])
        s = np.array([float(getattr(k, name)) for k in scen.replication_kpis])
        d = s - b
        m = float(d.mean())
        half = tcrit * float(d.std(ddof=1)) / sqrt(n)
        lo, hi = m - half, m + half
        tol = 1e-9 * max(1.0, abs(float(b.mean())))      # kayan nokta artığı fark sayılmaz
        sig = lo > tol or hi < -tol
        bm = float(b.mean())
        out.append(PairedDelta(name=name, unit=unit, baseline=bm, scenario=float(s.mean()), mean=m, lo=lo, hi=hi,
                               pct=(m / bm * 100.0) if bm else None, significant=sig,
                               better=((m > 0) == (direction > 0))
                               if sig and direction and name not in _SCALES_WITH_OUTPUT else None))
    return out


def run_scenario_experiment(project: Project, routes: RouteSet, config: ScenarioExperimentConfig) -> ScenarioExperiment:
    """Mevcut durum + her senaryo. Rotalar ortaktır (yerleşim değişmez). Kayıt yazmaz."""
    ids = [s.id for s in config.scenarios]
    if len(set(ids)) != len(ids):
        raise SimulationError("Senaryo kimlikleri benzersiz olmalıdır.")
    upd = {"replications": config.replications, "processing_variability": config.processing_variability}

    def cfg(p: Project) -> SimConfig:
        return p.sim_config.model_copy(update=upd)

    def sim(p: Project) -> SimResult:
        return run_simulation(p, routes, cfg(p), record_events=False)

    variants = []
    for sc in config.scenarios:              # hatalı senaryo hiçbir koşu başlamadan, adıyla bildirilir
        p = apply_scenario(project, sc)
        try:
            _validate(p, routes, cfg(p))
        except SimulationError as exc:
            raise SimulationError(f"Senaryo '{sc.name}': {exc}") from exc
        variants.append(p)

    base = sim(project)
    outcomes = []
    for sc, p in zip(config.scenarios, variants, strict=True):
        r = sim(p)
        outcomes.append(ScenarioOutcome(scenario=sc, sim=r, deltas=paired_deltas(base, r)))
    ranked = sorted(outcomes, key=lambda o: -o.delta("throughput_per_hour").mean)
    return ScenarioExperiment(
        project_id=project.id, layout_id=project.layout.id, config=config, baseline=ScenarioOutcome(scenario=None, sim=base),
        outcomes=outcomes, ranking=[o.scenario.id for o in ranked],
        findings=_findings(project, base, ranked), notes=_notes(project, config, base))


def _tr(x: float, nd: int = 2, sign: bool = False) -> str:
    return f"{x:{'+' if sign else ''}.{nd}f}".replace(".", ",")


def _findings(project: Project, base: SimResult, ranked: list[ScenarioOutcome]) -> list[str]:
    names = {w.id: w.name for w in project.layout.workstations}
    out = [f"Mevcut durum: verim {_tr(base.kpis.throughput_per_hour)} adet/saat."]
    for r in base.resources:
        if r.utilization >= SATURATED_UTIL:
            out.append(f"Mevcut durumda {VEHICLE_TR[r.vehicle]} doluluğu %{_tr(r.utilization * 100, 0)}: kısıt bu kaynakta olabilir.")
    top = ranked[0].delta("throughput_per_hour")
    if top.significant and top.mean > 0:
        out.append(f"Verimi en çok artıran: {ranked[0].scenario.name} ({_tr(top.mean, sign=True)} adet/saat, "
                   f"%95 aralık {_tr(top.lo, sign=True)} ile {_tr(top.hi, sign=True)}).")
    else:
        out.append("Denenen senaryoların hiçbiri verimi istatistiksel olarak anlamlı biçimde artırmadı.")
    out.extend(_leaner(ranked) + _machine_does_not_help(names, base, ranked))
    flat = [o.scenario.name for o in ranked if not o.delta("throughput_per_hour").significant]
    if flat:
        out.append(f"Verimde anlamlı fark yok: {'; '.join(flat)}.")
    worse = [o.scenario.name for o in ranked if (d := o.delta("throughput_per_hour")).significant and d.mean < 0]
    if worse:
        out.append(f"Verimi düşüren: {'; '.join(worse)}.")
    b0, b1 = base.bottleneck_station_id, ranked[0].sim.bottleneck_station_id
    if b0 and b1 and b0 != b1:
        out.append(f"{ranked[0].scenario.name} ile darboğaz {names.get(b0, b0)} istasyonundan {names.get(b1, b1)} istasyonuna geçiyor.")
    return out


def _size(o: ScenarioOutcome) -> int:
    return sum(abs(n) for n in (*o.scenario.vehicle_delta.values(), *o.scenario.station_capacity_delta.values()))


def _leaner(ranked: list[ScenarioOutcome], share: float = 0.8) -> list[str]:
    """En iyi senaryo birden çok ekleme içeriyorsa: kazancın en az %80'ini veren daha küçük senaryo var mı?"""
    best = ranked[0].delta("throughput_per_hour")
    if not (best.significant and best.mean > 0):
        return []
    small = [o for o in ranked[1:] if _size(o) < _size(ranked[0]) and (d := o.delta("throughput_per_hour")).significant
             and d.mean >= share * best.mean]
    if not small:
        return []
    o = min(small, key=lambda x: (_size(x), -x.delta("throughput_per_hour").mean))
    d = o.delta("throughput_per_hour")
    return [f"Daha az eklemeyle: {o.scenario.name} tek başına bu artışın %{_tr(d.mean / best.mean * 100, 0)} kadarını sağlıyor "
            f"({_tr(d.mean, sign=True)} adet/saat)."]


def _machine_does_not_help(names: dict[str, str], base: SimResult, ranked: list[ScenarioOutcome]) -> list[str]:
    """Darboğaz görünen istasyona tek başına makine eklemek verimi artırmadıysa bunu açıkça söyler."""
    bid = base.bottleneck_station_id
    for o in ranked:
        d, sc = o.delta("throughput_per_hour"), o.scenario
        only_machine = not any(sc.vehicle_delta.values()) and {s for s, n in sc.station_capacity_delta.items() if n > 0} == {bid}
        if bid and only_machine and not (d.significant and d.mean > 0):
            return [f"Darboğaz görünen {names.get(bid, bid)} istasyonuna tek başına makine eklemek verimi artırmıyor."]
    return []


def _notes(project: Project, config: ScenarioExperimentConfig, base: SimResult) -> list[str]:
    seed = base.seed
    out = [f"{config.replications} tekrar, seed {seed}–{seed + config.replications - 1}; her senaryo mevcut durumla aynı "
           "varış ve işlem süresi akışını kullanır. Aralıklar eşleştirilmiş %95 t aralığıdır (senaryo başına; "
           "çoklu karşılaştırma düzeltmesi yapılmadı)."]
    if config.processing_variability != "deterministic":
        out.append("İşlem süreleri ±%20 üçgen dağılımla değişir; bu bir varsayımdır ve sonuçlar Simulation sayfasındaki "
                   "tek koşudan bu yüzden farklı olabilir.")
    if any(any(s.station_capacity_delta.values()) for s in config.scenarios):
        out.append("Eklenen makine aynı istasyonda paralel çalışır; kapladığı alan yerleşimde kontrol edilmez.")
    out.append("Yatırım ve işçilik maliyeti hesaba katılmaz; verim artışı tek başına yatırım gerekçesi değildir.")
    out.append(f"Modellenmeyenler: {', '.join(base.not_modelled)}.")
    out.extend(n for n in base.notes if n.startswith("Boş dönüş rotası bulunamadı"))
    return out
