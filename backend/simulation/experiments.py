"""[Master Architect] Senaryo deneyi: "bir operatör / araç / makine eklersem ya da yerleşimi değiştirirsem ne olur?"

Her senaryo, mevcut durumla AYNI seed'lerle (CRN) n replikasyon koşulur. Fark, replikasyon çiftleri üzerinden
eşleştirilmiş t aralığıyla verilir; böylece varış rastgeleliği iki taraftan birden düşer.
"""
from __future__ import annotations

from math import sqrt

import numpy as np
from scipy import stats as sp_stats

from backend.analytics.bottleneck import SATURATED_UTIL, kpi_meta
from backend.analytics.machine_failures import failures_modelled
from backend.analytics.number_format import signed
from backend.layout.validation import validate_layout
from backend.routing.engine import compute_flow_metrics, compute_routes, derive_flow_edges
from backend.schemas import (
    IssueSeverity,
    Layout,
    LayoutAlternative,
    LayoutChange,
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


def scenario_name(project: Project, vehicle_delta: dict[VehicleType, int], station_delta: dict[str, int],
                  layout_label: str | None = None) -> str:
    """Örn. '+1 operatör, +1 makine (Drilling)' veya '+1 operatör, yeni yerleşim (Alternatif 2)'."""
    names = {w.id: w.name for w in project.layout.workstations}
    parts = [f"{n:+d} {VEHICLE_TR[v]}" for v, n in vehicle_delta.items() if n]
    parts += [f"{n:+d} makine ({names.get(s, s)})" for s, n in station_delta.items() if n]
    if layout_label:
        parts.append(f"{'yeni' if parts else 'Yeni'} yerleşim ({layout_label})")
    return ", ".join(parts)


def make_scenario(project: Project, sid: str, vehicle_delta: dict[VehicleType, int], station_delta: dict[str, int],
                  alt: LayoutAlternative | None = None) -> ResourceScenario:
    """Adı içeriğinden türetilmiş senaryo; `alt` verilirse o alternatifin yerleşimiyle denenir."""
    label = alt.short_name if alt else None
    return ResourceScenario(id=sid, name=scenario_name(project, vehicle_delta, station_delta, label), vehicle_delta=vehicle_delta,
                            station_capacity_delta=station_delta, layout=alt.layout if alt else None, layout_label=label)


def suggest_scenarios(project: Project, baseline: SimResult | None = None,
                      best: LayoutAlternative | None = None) -> list[ResourceScenario]:
    """Başlangıç önerisi: her kaynak türüne +1; simülasyon varsa darboğaz istasyonuna +1 makine ve
    bununla en dolu kaynağın birlikte artırılması. `best` (optimizasyonun en iyi alternatifi) verilirse yeni yerleşim
    tek başına ve en dolu kaynakla birlikte. Sonuç vaat etmez; yalnız denenecek seçenekleri kurar."""
    combos: list[tuple[dict[VehicleType, int], dict[str, int], LayoutAlternative | None]] = [
        ({r.vehicle: 1}, {}, None) for r in project.sim_config.resources if r.count > 0]
    top = max(baseline.resources, key=lambda r: r.utilization) if baseline and baseline.resources else None
    bid = baseline.bottleneck_station_id if baseline else None
    if bid in {w.id for w in project.layout.workstations}:
        combos.append(({}, {bid: 1}, None))
        if top:
            combos.append(({top.vehicle: 1}, {bid: 1}, None))
    if best is not None:
        combos.append(({}, {}, best))
        if top:
            combos.append(({top.vehicle: 1}, {}, best))
    return [make_scenario(project, f"sc-{i}", *c) for i, c in enumerate(combos, 1)]


def _check_layout(current: Layout, sc: ResourceScenario) -> Layout:
    """Yeni yerleşim geçerli olmalı ve istasyonların yalnız yerini/yönünü değiştirmeli; yoksa etki yerleşime yazılamaz."""
    assert sc.layout is not None

    def fixed_part(lay: Layout) -> dict[str, dict]:
        return {w.id: w.model_dump(exclude={"x", "y", "rotation"}) for w in lay.workstations}

    a, b = fixed_part(current), fixed_part(sc.layout)
    diff = sorted(i for i in a.keys() | b.keys() if a.get(i) != b.get(i))
    if diff:
        raise SimulationError(f"Senaryo '{sc.name}': yeni yerleşim istasyonların konumu dışında da farklı ({', '.join(diff)}); "
                              "etkisi ayrılamaz.")
    errors = [i.message for i in validate_layout(sc.layout).issues if i.severity == IssueSeverity.ERROR]
    if errors:
        raise SimulationError(f"Senaryo '{sc.name}': yerleşim geçersiz. {errors[0]}")
    return sc.layout


def apply_scenario(project: Project, sc: ResourceScenario) -> Project:
    """Senaryo adetleri ve yerleşimi uygulanmış proje kopyası (girdi değişmez). Geçersiz adet/yerleşim => SimulationError."""
    layout = project.layout if sc.layout is None else _check_layout(project.layout, sc)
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
    for w in layout.workstations:
        c = w.capacity + sc.station_capacity_delta.get(w.id, 0)
        if c < 1:
            raise SimulationError(f"Senaryo '{sc.name}': {w.name} makine adedi {c} olamaz.")
        stations.append(w.model_copy(update={"capacity": c}))
    return project.model_copy(update={
        "layout": layout.model_copy(update={"workstations": stations}),
        "sim_config": project.sim_config.model_copy(update={"resources": resources})})


# Üretim arttıkça doğal olarak büyüyen toplamlar: adet senaryosunda tek başına iyi/kötü sayılmaz
_SCALES_WITH_OUTPUT = {"total_travel_distance_m", "total_travel_time_s", "empty_travel_distance_m"}


def paired_interval(d: np.ndarray, scale: float) -> tuple[float, float, float, bool]:
    """Eşleştirilmiş farkların ortalaması, %95 t aralığı ve aralığın sıfırı dışlayıp dışlamadığı."""
    m = float(d.mean())
    half = float(sp_stats.t.ppf(0.975, len(d) - 1)) * float(d.std(ddof=1)) / sqrt(len(d))
    tol = 1e-9 * max(1.0, abs(scale))                    # kayan nokta artığı fark sayılmaz
    return m, m - half, m + half, m - half > tol or m + half < -tol


def paired_deltas(base: SimResult, scen: SimResult) -> list[PairedDelta]:
    """Replikasyon i'nin iki taraftaki farkı üzerinden ortalama ± t(0.975, n-1)·s/√n."""
    n = len(base.replication_kpis)
    if n < 2 or n != len(scen.replication_kpis):
        raise SimulationError("Eşleştirilmiş karşılaştırma için iki tarafta eşit ve en az 2 replikasyon gerekir.")
    out = []
    for name, (unit, direction) in kpi_meta(base, scen).items():
        b = np.array([float(getattr(k, name)) for k in base.replication_kpis])
        s = np.array([float(getattr(k, name)) for k in scen.replication_kpis])
        bm = float(b.mean())
        m, lo, hi, sig = paired_interval(s - b, bm)
        out.append(PairedDelta(name=name, unit=unit, baseline=bm, scenario=float(s.mean()), mean=m, lo=lo, hi=hi,
                               pct=(m / bm * 100.0) if bm else None, significant=sig,
                               better=((m > 0) == (direction > 0))
                               if sig and direction and name not in _SCALES_WITH_OUTPUT else None))
    return out


def run_scenario_experiment(project: Project, routes: RouteSet, config: ScenarioExperimentConfig) -> ScenarioExperiment:
    """Mevcut durum + her senaryo. `routes` mevcut yerleşimindir; yeni yerleşimli senaryonun rotaları burada hesaplanır.
    Kayıt yazmaz."""
    ids = [s.id for s in config.scenarios]
    if len(set(ids)) != len(ids):
        raise SimulationError("Senaryo kimlikleri benzersiz olmalıdır.")
    upd = {"replications": config.replications, "processing_variability": config.processing_variability}

    def cfg(p: Project) -> SimConfig:
        return p.sim_config.model_copy(update=upd)

    def sim(p: Project, rs: RouteSet) -> SimResult:
        return run_simulation(p, rs, cfg(p), record_events=False)

    edges = project.flow_edges or derive_flow_edges(project)

    def distance(p: Project, rs: RouteSet) -> float:
        return compute_flow_metrics(p.layout, edges, rs, project).total_distance_m_per_hour

    variants = []
    for sc in config.scenarios:              # hatalı senaryo hiçbir koşu başlamadan, adıyla bildirilir
        p = apply_scenario(project, sc)
        try:
            rs = routes if sc.layout is None else compute_routes(p.layout, edges, routes.mode)
            _validate(p, rs, cfg(p))
            change = None if sc.layout is None else LayoutChange(
                moved_station_ids=_moved(project.layout, sc.layout),
                baseline_distance_m_per_hour=distance(project, routes), distance_m_per_hour=distance(p, rs))
        except ValueError as exc:            # SimulationError ve UnreachableFlowError
            raise SimulationError(f"Senaryo '{sc.name}': {exc}") from exc
        variants.append((p, rs, change))

    base = sim(project, routes)
    outcomes = []
    for sc, (p, rs, change) in zip(config.scenarios, variants, strict=True):
        r = sim(p, rs)
        outcomes.append(ScenarioOutcome(scenario=sc, sim=r, deltas=paired_deltas(base, r), layout_change=change))
    ranked = sorted(outcomes, key=lambda o: -o.delta("throughput_per_hour").mean)
    return ScenarioExperiment(
        project_id=project.id, layout_id=project.layout.id, config=config, baseline=ScenarioOutcome(scenario=None, sim=base),
        outcomes=outcomes, ranking=[o.scenario.id for o in ranked],
        findings=_findings(project, base, ranked), notes=_notes(config, base, outcomes))


def _moved(old: Layout, new: Layout) -> list[str]:
    at = {w.id: (w.x, w.y, w.rotation) for w in old.workstations}
    return sorted(w.id for w in new.workstations if at.get(w.id) != (w.x, w.y, w.rotation))


def layout_trial(exp: ScenarioExperiment | None, layout: Layout) -> ScenarioOutcome | None:
    """Kaynak eklemeden yalnız BU yerleşimin denendiği senaryo; deneyde birebir aynı yerleşim yoksa None."""
    return next((o for o in exp.outcomes if o.scenario.layout == layout and not o.scenario.changes_resources), None) if exp else None


def layout_effect(exp: ScenarioExperiment | None, layout: Layout) -> PairedDelta | None:
    """Yalnız BU yerleşimin verim farkı; denenmediyse None."""
    o = layout_trial(exp, layout)
    return o.delta("throughput_per_hour") if o else None


def layout_effect_sentence(exp: ScenarioExperiment | None, layout: Layout) -> str | None:
    """Tek koşudan gelen yerleşim farkının yanına yazılacak tekrarlı sonuç; bu yerleşim denenmediyse None."""
    d = layout_effect(exp, layout)
    if exp is None or d is None:
        return None
    return (f"{exp.config.replications} tekrarlı denemede verim farkı {signed(d.mean)} adet/saat ({_range(d)})"
            + ("." if d.significant else "; fark istatistiksel olarak belirsiz."))


OUTDATED_LAYOUT = "Bu sonuçtaki yeni yerleşim önceki bir optimizasyondan geliyor; güncel alternatiflerle aynı değil."


def layouts_outdated(exp: ScenarioExperiment, alternatives: list[LayoutAlternative]) -> bool:
    """Deneydeki yeni yerleşimlerden biri güncel alternatiflerin hiçbiriyle birebir aynı değilse True."""
    current = [a.layout for a in alternatives]
    return any(o.scenario.layout is not None and o.scenario.layout not in current for o in exp.outcomes)


def _tr(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}".replace(".", ",")


def _range(d: PairedDelta) -> str:
    return f"%95 aralık {signed(d.lo)} ile {signed(d.hi)}"


def _findings(project: Project, base: SimResult, ranked: list[ScenarioOutcome]) -> list[str]:
    names = {w.id: w.name for w in project.layout.workstations}
    out = [f"Mevcut durum: verim {_tr(base.kpis.throughput_per_hour)} adet/saat."]
    for r in base.resources:
        if r.utilization >= SATURATED_UTIL:
            out.append(f"Mevcut durumda {VEHICLE_TR[r.vehicle]} doluluğu %{_tr(r.utilization * 100, 0)}: kısıt bu kaynakta olabilir.")
    out.extend([*_failure_finding(names, base), _top(ranked), *_leaner(ranked), *_layout_findings(ranked),
                *_machine_does_not_help(names, base, ranked), *_machine_on_top(names, ranked)])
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


def _failure_finding(names: dict[str, str], base: SimResult) -> list[str]:
    """Mevcut durumda en çok arızada kalan istasyon; arıza modellenmediyse boş."""
    if not failures_modelled(base):
        return []
    s = max(base.stations, key=lambda s: s.down_share)
    if not s.down_share:
        return ["Girilen arıza aralıkları uzun: mevcut durum koşularında hiç arıza olmadı."]
    return [f"En çok arızada kalan istasyon {names.get(s.station_id, s.station_id)}: zamanının %{_tr(s.down_share * 100, 1)} kadarında "
            f"arızalı, tekrar başına ortalama {_tr(s.failures, 1)} arıza."]


def headline(exp: ScenarioExperiment) -> list[str]:
    """Bulguların rapor özetine giren kısmı: en çok artıran, daha az değişiklikli seçenek, kaynak ile yerleşim farkı."""
    by_id = {o.scenario.id: o for o in exp.outcomes}
    ranked = [by_id[i] for i in exp.ranking]
    return [_top(ranked), *_leaner(ranked), *_side_by_side(ranked)]


def _top(ranked: list[ScenarioOutcome]) -> str:
    """Anlamlı artıranların en iyisi. Ortalaması daha yüksek ama belirsiz bir senaryo varsa "en çok artıran" denmez."""
    o = next((o for o in ranked if (d := o.delta("throughput_per_hour")).significant and d.mean > 0), None)
    if o is None:
        return "Denenen senaryoların hiçbiri verimi istatistiksel olarak anlamlı biçimde artırmadı."
    d, lead = o.delta("throughput_per_hour"), "Verimi en çok artıran" if o is ranked[0] else "Verimi anlamlı artıran en iyi seçenek"
    return f"{lead}: {o.scenario.name} ({signed(d.mean)} adet/saat, {_range(d)})."


def _size(o: ScenarioOutcome) -> int:
    sc = o.scenario
    return sum(abs(n) for n in (*sc.vehicle_delta.values(), *sc.station_capacity_delta.values())) + (sc.layout is not None)


def _leaner(ranked: list[ScenarioOutcome], share: float = 0.8) -> list[str]:
    """En iyi senaryo birden çok değişiklik içeriyorsa: kazancın en az %80'ini veren daha küçük senaryo var mı?
    Yerleşim değişikliği (birçok istasyonun taşınması) yalnız en iyi senaryonun da parçasıysa "daha az" sayılır."""
    best = ranked[0].delta("throughput_per_hour")
    if not (best.significant and best.mean > 0):
        return []
    small = [o for o in ranked[1:] if _size(o) < _size(ranked[0])
             and (o.scenario.layout is None or o.scenario.layout == ranked[0].scenario.layout) and (d := o.delta("throughput_per_hour")).significant
             and d.mean >= share * best.mean]
    if not small:
        return []
    o = min(small, key=lambda x: (_size(x), -x.delta("throughput_per_hour").mean))
    d = o.delta("throughput_per_hour")
    return [f"Daha az değişiklikle: {o.scenario.name} tek başına bu artışın %{_tr(d.mean / best.mean * 100, 0)} kadarını sağlıyor "
            f"({signed(d.mean)} adet/saat)."]


def _pair(a: ScenarioOutcome, b: ScenarioOutcome) -> PairedDelta:
    """b - a verim farkı; iki senaryo da aynı seed'lerle koştuğu için doğrudan eşleştirilir."""
    return next(d for d in paired_deltas(a.sim, b.sim) if d.name == "throughput_per_hour")


def _adds(sc: ResourceScenario) -> tuple[dict[VehicleType, int], dict[str, int]]:
    """Sıfır olmayan adet farkları."""
    return ({v: n for v, n in sc.vehicle_delta.items() if n}, {w: n for w, n in sc.station_capacity_delta.items() if n})


def layout_only(sc: ResourceScenario) -> bool:
    return sc.layout is not None and not sc.changes_resources


def single_addition(sc: ResourceScenario) -> bool:
    """Yerleşim aynı, yalnız bir kaynağın veya makinenin adedi bir artıyor."""
    return sc.layout is None and [n for d in _adds(sc) for n in d.values()] == [1]


def _side_by_side(ranked: list[ScenarioOutcome]) -> list[str]:
    """Tek başına yeni yerleşim ile en iyi tek kaynak ekleme arasındaki doğrudan fark; ikisi de işe yaramıyorsa boş."""
    alone = next((o for o in ranked if layout_only(o.scenario)), None)
    single = next((o for o in ranked if single_addition(o.scenario)), None)
    if not (alone and single and any((d := o.delta("throughput_per_hour")).significant and d.mean > 0 for o in (alone, single))):
        return []
    lose, win = (alone, single) if _pair(alone, single).mean > 0 else (single, alone)
    d = _pair(lose, win)
    if not d.significant:
        return [f"{single.scenario.name} ile {alone.scenario.name} arasında verim açısından anlamlı fark yok."]
    return [f"{win.scenario.name} seçeneği, {lose.scenario.name} seçeneğine göre saatte {_tr(d.mean)} adet daha fazla "
            f"üretiyor ({_range(d)})."]


def _layout_findings(ranked: list[ScenarioOutcome]) -> list[str]:
    """Yeni yerleşimin mesafe etkisi, tek kaynak eklemeyle yan yana farkı ve kaynak ekliyken ek katkısı."""
    new = [o for o in ranked if o.scenario.layout is not None]
    old = [o for o in ranked if o.scenario.layout is None]
    out = [_distance_sentence(o) for i, o in enumerate(new)
           if all(o.scenario.layout != x.scenario.layout for x in new[:i])]               # her yerleşim bir kez
    out.extend(_side_by_side(ranked))
    for o in new:
        same = next((x for x in old if o.scenario.changes_resources and _adds(x.scenario) == _adds(o.scenario)), None)
        if same:
            d = _pair(same, o)
            out.append(f"{same.scenario.name} varken yeni yerleşimin ({_label(o)}) " + (
                f"ek katkısı {signed(d.mean)} adet/saat ({_range(d)})." if d.significant else "verime anlamlı ek katkısı yok."))
    return out


def _label(o: ScenarioOutcome) -> str:
    return o.scenario.layout_label or o.scenario.layout.name


def _distance_sentence(o: ScenarioOutcome) -> str:
    c = o.layout_change
    d0, d1 = c.baseline_distance_m_per_hour, c.distance_m_per_hour
    share = f"%{_tr(abs(d0 - d1) / d0 * 100, 0)} " if d0 > 0 else ""
    return (f"Yeni yerleşim ({_label(o)}) yüklü taşıma mesafesini {share}{'azaltıyor' if d1 <= d0 else 'artırıyor'} "
            f"({_tr(d0, 0)} m/saatten {_tr(d1, 0)} m/saate); {len(c.moved_station_ids)} istasyon yer değiştiriyor.")


def _machine_does_not_help(names: dict[str, str], base: SimResult, ranked: list[ScenarioOutcome]) -> list[str]:
    """Darboğaz görünen istasyona tek başına makine eklemek verimi artırmadıysa bunu açıkça söyler."""
    bid = base.bottleneck_station_id
    for o in ranked:
        d, sc = o.delta("throughput_per_hour"), o.scenario
        only_machine = sc.layout is None and not any(sc.vehicle_delta.values()) and {s for s, n in sc.station_capacity_delta.items() if n > 0} == {bid}
        if bid and only_machine and not (d.significant and d.mean > 0):
            return [f"Darboğaz görünen {names.get(bid, bid)} istasyonuna tek başına makine eklemek verimi artırmıyor."]
    return []


def _machine_on_top(names: dict[str, str], ranked: list[ScenarioOutcome]) -> list[str]:
    """Operatör veya araçla birlikte eklenen makinenin kendi katkısı: aynı ekleme makinesiz de denendiyse farkları."""
    out = []
    for o in ranked:
        vehicles, machines = _adds(o.scenario)
        same = next((x for x in ranked if vehicles and x.scenario.layout == o.scenario.layout and _adds(x.scenario) == (vehicles, {})), None)
        if same is None or not machines or min(machines.values()) < 0:
            continue
        extra = ", ".join(f"{n:+d} makine ({names.get(s, s)})" for s, n in machines.items())
        d = _pair(same, o)
        effect = ("verime anlamlı ek katkı sağlamıyor" if not d.significant else
                  f"verime {signed(d.mean)} adet/saat daha katıyor ({_range(d)})" if d.mean > 0 else
                  f"verimi {signed(-d.mean)[1:]} adet/saat düşürüyor ({_range(d)})")
        out.append(f"{same.scenario.name} varken {extra} {effect}.")
    return out


def _notes(config: ScenarioExperimentConfig, base: SimResult, outcomes: list[ScenarioOutcome]) -> list[str]:
    seed = base.seed
    out = [f"{config.replications} tekrar, seed {seed}–{seed + config.replications - 1}; her senaryo mevcut durumla aynı "
           "varış ve işlem süresi akışını kullanır. Aralıklar eşleştirilmiş %95 t aralığıdır (senaryo başına; "
           "çoklu karşılaştırma düzeltmesi yapılmadı)."]
    if config.processing_variability != "deterministic":
        out.append("İşlem süreleri ±%20 üçgen dağılımla değişir; bu bir varsayımdır ve sonuçlar Simulation sayfasındaki "
                   "tek koşudan bu yüzden farklı olabilir.")
    if any(any(s.station_capacity_delta.values()) for s in config.scenarios):
        out.append("Eklenen makine aynı istasyonda paralel çalışır; kapladığı alan yerleşimde kontrol edilmez.")
    out.append("Bu tablo yalnız üretimi gösterir. İşçilik, yatırım, istasyon taşıma ve duruş maliyeti, girilen değerlerle "
               "Maliyet ve kazanç bölümünde hesaplanır.")
    if failures_modelled(base):
        out.append("Arızalar eşleştirilir: aynı parti her senaryoda aynı arızayı yaşar, eklenen makine de aynı değerlerle bozulur.")
    out.append(f"Modellenmeyenler: {', '.join(base.not_modelled)}.")
    missing = "Boş dönüş rotası bulunamadı"
    out.extend(n for n in base.notes if n.startswith((missing, "Makine arızaları", "Arıza değeri girilen")))
    out.extend(f"{o.scenario.name}: {n}" for o in outcomes if o.scenario.layout is not None for n in o.sim.notes if n.startswith(missing))
    return out
