"""[Master Architect] Senaryoların parasal sonucu: saatlik net kazanç, tek seferlik maliyet ve geri ödeme.

Kayıtlı deney ile projedeki `CostConfig` kullanılır; simülasyon yeniden çalışmaz. Girilmeyen maliyete bağlı sonuç
hesaplanmaz (None) ve eksik girdi adıyla bildirilir. Formüller ve sınırlar: docs/scenario_costs.md
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from backend.analytics.machine_failures import failures_modelled
from backend.analytics.number_format import decimals, money
from backend.schemas import (
    CostConfig,
    Interval,
    Layout,
    Project,
    ResourceScenario,
    ScenarioCost,
    ScenarioCosts,
    ScenarioExperiment,
    ScenarioOutcome,
    SimResult,
    VehicleType,
)
from backend.simulation.engine import VEHICLE_TR
from backend.simulation.experiments import (
    layout_only,
    layout_trial,
    paired_interval,
    scenario_name,
    single_addition,
)

MARGIN, WAGE, HOURS = "margin_per_unit", "labor_cost_per_hour", "work_hours_per_day"
RELOCATION, DOWNTIME = "relocation_cost_per_station", "relocation_downtime_h"
NEEDS_RERUN = "Bu sonuç maliyet hesabından önce kaydedildi. Net kazanç için senaryoları yeniden çalıştırın."
NOT_ENTERED = "Maliyet girilmedi; net kazanç ve geri ödeme hesaplanmadı."


# --------------------------------------------------------------------------- girdiler
@dataclass(frozen=True)
class CostField:
    """Kullanıcının girdiği bir maliyet. `key`, CostConfig'teki yeridir ("machine_price.drill")."""
    key: str
    label: str
    help: str
    example: float
    step: float

    @property
    def optional(self) -> bool:
        """Girilmese de sonuç hesaplanır: yol maliyeti (not düşülür) ve günlük çalışma (varsayılanı var)."""
        return self.key == HOURS or self.key.startswith("cost_per_meter.")


def _title(v: VehicleType) -> str:
    return VEHICLE_TR[v][0].upper() + VEHICLE_TR[v][1:]


def _hourly_key(v: VehicleType) -> str:
    return WAGE if v == VehicleType.OPERATOR else f"vehicle_cost_per_hour.{v.value}"


def cost_fields(exp: ScenarioExperiment, project: Project) -> list[CostField]:
    """Yalnız bu deneydeki senaryoların gerektirdiği girdiler, ekrandaki sırayla."""
    cur = (project.cost or CostConfig()).currency
    scenarios = [o.scenario for o in exp.outcomes]
    changed = {v for s in scenarios for v, n in s.vehicle_delta.items() if n}
    bought = {w for s in scenarios for w, n in s.station_capacity_delta.items() if n > 0}
    out = [CostField(MARGIN, f"Ürün başına katkı payı ({cur}/adet)", "Satış fiyatı eksi ürün başına değişen maliyet (malzeme gibi). "
                     "İşçilik ve yol maliyetini düşmeyin; onlar ayrıca hesaplanır.", 150, 10)]
    if VehicleType.OPERATOR in changed:
        out.append(CostField(WAGE, f"Operatör ({cur}/saat)", "Bir operatörün işverene saatlik toplam maliyeti.", 250, 10))
    out += [CostField(_hourly_key(v), f"{_title(v)} ({cur}/saat)", "Kira veya amortisman, sürücü ve bakım.", 600, 10)
            for v in VehicleType if v in changed and v != VehicleType.OPERATOR]
    out += [CostField(f"machine_price.{w.id}", f"Ek makine: {w.name} ({cur}/adet)", "Satın alma ve kurulum; bir kez ödenir.", 1_500_000, 10_000)
            for w in project.layout.workstations if w.id in bought]
    if any(s.layout is not None for s in scenarios):
        out += [CostField(RELOCATION, f"İstasyon taşıma ({cur}/istasyon)", "Sökme, taşıma, bağlantı ve ayar; bir kez ödenir.", 20_000, 1000),
                CostField(DOWNTIME, "Taşıma sırasında duruş (saat)", "Taşıma boyunca üretimin durduğu toplam süre; duruş yoksa 0.", 16, 1)]
    out += [CostField(f"cost_per_meter.{r.vehicle.value}", f"{_title(r.vehicle)} yolu ({cur}/m)", "İsteğe bağlı. Yalnız enerji ve aşınma; "
                      "saatlik maliyete yazdığınız gideri buraya yazarsanız iki kez sayılır.", 0.02, 0.01)
            for r in project.sim_config.resources if r.count > 0 or r.vehicle in changed]
    out.append(CostField(HOURS, "Günlük çalışma (saat)", "Geri ödeme süresini iş gününe çevirmek için.", 8, 1))
    return out


def read_cost(cost: CostConfig | None, key: str) -> float | None:
    """`key` alanının hesapta kullanılan değeri; girilmediyse None (günlük çalışmanın varsayılanı vardır)."""
    name, _, item = key.partition(".")
    value = getattr(cost or CostConfig(), name)
    return value.get(item) if item else value


def with_costs(cost: CostConfig | None, values: dict[str, float | None], assumed: bool) -> CostConfig:
    """Verilen alanları değiştirir, diğerlerini korur; None alanı siler. Geçersiz değer => ValidationError."""
    data = (cost or CostConfig()).model_dump()
    for key, value in values.items():
        name, _, item = key.partition(".")
        target, k = (data[name], item) if item else (data, name)
        target.pop(k, None)
        if value is not None:
            target[k] = value
    return CostConfig.model_validate({**data, "assumed": assumed})


# --------------------------------------------------------------------------- hesap
def scenario_costs(exp: ScenarioExperiment, project: Project) -> ScenarioCosts | None:
    """Her senaryonun parasal sonucu; deney tekrar başına yol verisi içermiyorsa (eski kayıt) None."""
    base = exp.baseline.sim
    if not base.replication_resources:
        return None
    cost, fields = project.cost or CostConfig(), cost_fields(exp, project)
    labels = {f.key: f.label for f in fields}
    rows: list[ScenarioCost] = []
    net: dict[str, np.ndarray] = {}
    for o in exp.outcomes:
        row, series = _price(o, base, cost, labels)
        rows.append(row)
        if series is not None:
            net[row.scenario_id] = series
    rank = {i: n for n, i in enumerate(exp.ranking)}
    rows.sort(key=lambda r: (r.net_per_hour is None, -r.net_per_hour.mean if r.net_per_hour else 0.0, rank[r.scenario_id]))
    entered = any(read_cost(cost, f.key) is not None for f in fields if not f.optional)
    headline, rest = _findings(exp, project, rows, net, cost) if entered else ([], [])
    return ScenarioCosts(currency=cost.currency, assumed=cost.assumed, work_hours_per_day=cost.work_hours_per_day, entered=entered,
                         rows=rows, headline=headline, findings=headline + rest, notes=_notes(exp, project, rows, cost, fields))


def _throughput(sim: SimResult) -> np.ndarray:
    return np.array([k.throughput_per_hour for k in sim.replication_kpis])


def _travel(sim: SimResult, cost: CostConfig) -> np.ndarray:
    """Tekrar başına saatlik yol maliyeti: yüklü + boş her metre."""
    hours = (sim.config.duration_s - sim.config.warmup_s) / 3600.0
    return np.array([sum((r.distance_m + r.empty_travel_m) * cost.cost_per_meter.get(r.vehicle, 0.0) for r in rep)
                     for rep in sim.replication_resources]) / hours


def _interval(d: np.ndarray) -> Interval:
    mean, lo, hi, significant = paired_interval(d, float(np.abs(d).max()))
    return Interval(mean=mean, lo=lo, hi=hi, significant=significant)


def _price(o: ScenarioOutcome, base: SimResult, cost: CostConfig, labels: dict[str, str]) -> tuple[ScenarioCost, np.ndarray | None]:
    sc = o.scenario
    missing: list[str] = []

    def need(key: str) -> float | None:
        value = read_cost(cost, key)
        if value is None and labels[key] not in missing:
            missing.append(labels[key])
        return value

    def total(parts: list[tuple[float, str]]) -> float | None:
        """Adet x birim maliyet toplamı; birimlerden biri girilmediyse None."""
        priced = [(n, need(key)) for n, key in parts]
        return None if any(v is None for _, v in priced) else float(sum(n * v for n, v in priced))

    margin = need(MARGIN)
    resources = total([(-n, _hourly_key(v)) for v, n in sc.vehicle_delta.items() if n])
    gain = _throughput(o.sim) - _throughput(base)
    travel = _travel(base, cost) - _travel(o.sim, cost)
    series = None if margin is None or resources is None else margin * gain + resources + travel
    net = None if series is None else _interval(series)

    one_off = total([(n, f"machine_price.{w}") for w, n in sc.station_capacity_delta.items() if n > 0]
                    + ([(len(o.layout_change.moved_station_ids), RELOCATION)] if o.layout_change else []))
    if o.layout_change:
        hours = need(DOWNTIME)
        lost = hours * base.kpis.throughput_per_hour if hours is not None else None      # duruşta yapılamayan ürün
        loss = 0.0 if lost == 0 else None if lost is None or margin is None else lost * margin
        one_off = None if one_off is None or loss is None else one_off + loss

    day = cost.work_hours_per_day
    more = o.delta("throughput_per_hour")
    return ScenarioCost(
        scenario_id=sc.id, output_per_hour=None if margin is None else margin * float(gain.mean()), resources_per_hour=resources,
        travel_per_hour=float(travel.mean()), net_per_hour=net, one_off=one_off,
        payback_days=_payback(one_off, net, day),
        break_even_margin=max(0.0, -(resources + float(travel.mean()))) / more.mean
        if resources is not None and more.significant and more.mean > 0 else None,
        missing=missing), series


def _gains(net: Interval | None) -> bool:
    return net is not None and net.significant and net.mean > 0


def _payback(investment: float | None, net: Interval | None, day: float) -> Interval | None:
    """İş günü. Hızlı uç (lo) net kazancın üst sınırından gelir."""
    if not investment or not _gains(net):
        return None
    return Interval(mean=investment / net.mean / day, lo=investment / net.hi / day, hi=investment / net.lo / day, significant=True)


# --------------------------------------------------------------------------- bulgular
def _basis(assumed: bool) -> str:
    return "Tahmini maliyetlerle" if assumed else "Girilen maliyetlerle"


def _range(i: Interval, nd: int) -> str:
    return f"%95 aralık {money(i.lo, True, nd)} ile {money(i.hi, True, nd)}"


def _days(x: float) -> str:
    return money(x, nd=0 if x >= 10 else 1)


def _part_of(a: ResourceScenario, b: ResourceScenario) -> bool:
    """a'daki her değişiklik b'de de var ve b daha fazlasını yapıyor."""
    def within(x: ResourceScenario, y: ResourceScenario) -> bool:
        return (x.layout is None or x.layout == y.layout) and all(
            min(0, big.get(k, 0)) <= n <= max(0, big.get(k, 0))
            for small, big in ((x.vehicle_delta, y.vehicle_delta), (x.station_capacity_delta, y.station_capacity_delta))
            for k, n in small.items())
    return within(a, b) and not within(b, a)


def _added(project: Project, a: ResourceScenario, b: ResourceScenario) -> str:
    """b'nin a'nın üstüne eklediği değişiklikler: "+1 makine (Drilling)" veya "yeni yerleşim (Alternatif 2)"."""
    def extra(big: dict, small: dict) -> dict:
        return {k: n - small.get(k, 0) for k, n in big.items()}
    layout = (b.layout_label or b.layout.name) if b.layout is not None and a.layout is None else None
    name = scenario_name(project, extra(b.vehicle_delta, a.vehicle_delta), extra(b.station_capacity_delta, a.station_capacity_delta), layout)
    return name[0].lower() + name[1:]


def _findings(exp: ScenarioExperiment, project: Project, rows: list[ScenarioCost], net: dict[str, np.ndarray],
              cost: CostConfig) -> tuple[list[str], list[str]]:
    """(özet, diğerleri). Özet: en iyi seçenek ve onun fazladan yatırımının karşılığı."""
    sc = {o.scenario.id: o.scenario for o in exp.outcomes}
    cur, day = cost.currency, cost.work_hours_per_day
    priced = [r for r in rows if r.net_per_hour is not None]
    if not priced:
        need = [f"{sc[r.scenario_id].name} {money(r.break_even_margin)} {cur}" for r in rows if r.break_even_margin]
        return [f"Katkı payı girilmedi. Saatlik maliyetini karşılamak için ürün başına en az şu katkı payı gerekir: {'; '.join(need)}."
                ] if need and cost.margin_per_unit is None else [], []

    winners = [r for r in priced if _gains(r.net_per_hour)]
    rest: list[str] = []
    if not winners:
        top = [f"{_basis(cost.assumed)} hiçbir senaryo anlamlı net kazanç sağlamıyor."]
    else:
        r = winners[0]
        n, nd = r.net_per_hour, decimals(r.net_per_hour.lo, r.net_per_hour.hi)
        lead = f"{_basis(cost.assumed)} " + ("net kazancı en yüksek" if r is priced[0] else "anlamlı net kazanç sağlayan en iyi seçenek")
        tail = ("; tek seferlik maliyeti girilmedi." if r.one_off is None else "." if r.payback_days is None else
                f"; tek seferlik {money(r.one_off)} {cur} yaklaşık {_days(r.payback_days.mean)} iş gününde geri döner.")
        top = [f"{lead}: {sc[r.scenario_id].name} ({money(n.mean, True, nd)} {cur}/saat, {_range(n, nd)}){tail}"]

    for b in priced:                         # büyük senaryonun fazladan yatırımı, içindeki en iyi küçük senaryoya göre ne getiriyor?
        inner = [a for a in winners if _part_of(sc[a.scenario_id], sc[b.scenario_id])]
        if inner:
            a = inner[0]
            step = f"{sc[a.scenario_id].name} seçeneğine ek olarak {_added(project, sc[a.scenario_id], sc[b.scenario_id])}"
            (top if b is winners[0] else rest).append(_upgrade(step, a, b, _interval(net[b.scenario_id] - net[a.scenario_id]), cur, day))

    single = next((r for r in priced if single_addition(sc[r.scenario_id])), None)
    alone = next((r for r in priced if layout_only(sc[r.scenario_id])), None)
    if single and alone and (_gains(single.net_per_hour) or _gains(alone.net_per_hour)):
        lose, win = (alone, single) if single.net_per_hour.mean > alone.net_per_hour.mean else (single, alone)
        d = _interval(net[win.scenario_id] - net[lose.scenario_id])
        nd, names = decimals(d.lo, d.hi), [sc[r.scenario_id].name for r in (win, lose, single, alone)]
        rest.append(f"Tek seferlik maliyetler hariç, {names[0]} seçeneği {names[1]} seçeneğine göre saatte {money(d.mean, nd=nd)} {cur} "
                   f"daha fazla kazandırıyor ({_range(d, nd)})." if d.significant else
                   f"{names[2]} ile {names[3]} arasında saatlik net kazanç açısından anlamlı fark yok (tek seferlik maliyetler hariç).")
    return top, rest


def _upgrade(step: str, a: ScenarioCost, b: ScenarioCost, d: Interval, cur: str, day: float) -> str:
    """b, a'nın üstüne ne ekliyor: ek saatlik kazanç ve fazladan tek seferlik maliyetin geri dönüşü."""
    extra = None if a.one_off is None or b.one_off is None else b.one_off - a.one_off
    nd = decimals(d.lo, d.hi)
    if not d.significant:
        return f"{step} için net kazanç farkı belirsiz" + (
            f"; ek yatırımın ({money(extra)} {cur}) geri döneceği gösterilemiyor." if extra else ".")
    if d.mean < 0:
        return f"{step} saatte {money(-d.mean, nd=nd)} {cur} kaybettiriyor ({_range(d, nd)})."
    back = _payback(extra, d, day)
    return f"{step} saatte {money(d.mean, nd=nd)} {cur} daha kazandırıyor ({_range(d, nd)})" + (
        "; ek yatırım tutarı girilmedi." if extra is None else "." if back is None else
        f"; ek {money(extra)} {cur} yaklaşık {_days(back.mean)} iş gününde geri döner.")


def layout_payback(costs: ScenarioCosts | None, exp: ScenarioExperiment | None, layout: Layout) -> str:
    """Önerilen yerleşimin geri ödemesi; birebir o yerleşim denenmediyse veya maliyeti eksikse nedeni."""
    trial = layout_trial(exp, layout)
    if trial is None:
        return "ROI hesaplanamadı: bu yerleşim senaryo deneyinde denenmedi."
    if costs is None:
        return "ROI hesaplanamadı: senaryo deneyi maliyet hesabından önce kaydedildi."
    r = next(r for r in costs.rows if r.scenario_id == trial.scenario.id)
    basis, cur, n, days = _basis(costs.assumed), costs.currency, r.net_per_hour, r.payback_days
    if r.missing:
        return f"ROI hesaplanamadı: {', '.join(r.missing)} girilmedi."
    if not _gains(n):
        return f"{basis} bu yerleşim anlamlı net kazanç sağlamıyor; geri ödemesi yok."
    gain = f"{basis} bu yerleşim saatte {money(n.mean, True)} {cur} net kazandırıyor"
    return f"{gain}; tek seferlik maliyeti 0 girildi." if days is None else (
        f"{gain}; tek seferlik {money(r.one_off)} {cur} yaklaşık {_days(days.mean)} iş gününde geri döner "
        f"(%95 aralık {_days(days.lo)}–{_days(days.hi)}).")


def _notes(exp: ScenarioExperiment, project: Project, rows: list[ScenarioCost], cost: CostConfig, fields: list[CostField]) -> list[str]:
    machines = [n for o in exp.outcomes for n in o.scenario.station_capacity_delta.values()]
    road = [f.label for f in fields if f.key.startswith("cost_per_meter.") and read_cost(cost, f.key) is None]
    missing = [f.label for f in fields if any(f.label in r.missing for r in rows)]
    out = ["Net kazanç, ek üretimin katkı payından ek kaynak ve yol maliyetinin çıkarılmasıyla bulunur; tek seferlik maliyet ayrıdır. "
           "Ek üretimin satılabildiği varsayılır.",
           "Aralık yalnız simülasyondaki rastgeleliği içerir; girilen maliyetlerin belirsizliğini içermez."]
    if any(o.scenario.layout is not None for o in exp.outcomes):
        out.append("Yeni yerleşimin tek seferlik maliyetine, duruşta yapılamayan üretimin katkı payı da girer (duruş x mevcut verim).")
    if any(n > 0 for n in machines):
        out.append("Ek makinenin enerji ve bakım gideri hesaba katılmaz.")
    if failures_modelled(exp.baseline.sim):
        out.append("Tamir ve yedek parça gideri hesaba katılmaz.")
    if any(n < 0 for n in machines):
        out.append("Çıkarılan makinenin satış değeri hesaba katılmaz.")
    moving = [f"{_title(r.vehicle)} {money(c * r.speed_mps * 3600)} {cost.currency}" for r in project.sim_config.resources
              if (c := cost.cost_per_meter.get(r.vehicle, 0.0))]
    if moving:
        out.append(f"Girilen yol maliyetinin bir saatlik aralıksız harekete karşılığı: {', '.join(moving)}. "
                   "İçinde ücret veya kira varsa kazanç iki kez sayılır.")
    if road:
        out.append(f"Yol maliyeti girilmedi ve hesaba katılmadı: {', '.join(road)}.")
    if missing:
        out.append(f"Girilmedi: {', '.join(missing)}. Bunlara bağlı sonuçlar hesaplanmadı.")
    if cost.assumed:
        out.append("Maliyetler tahmini olarak işaretli.")
    return out


# --------------------------------------------------------------------------- gösterim (ekran, HTML ve PDF ortak)
def cost_columns(c: ScenarioCosts) -> list[str]:
    h = f"({c.currency}/saat)"
    return ["Senaryo", f"Ek üretim {h}", f"Ek kaynak {h}", f"Yol {h}", f"Net kazanç ve %95 aralık {h}",
            f"Tek seferlik maliyet ({c.currency})", "Geri ödeme (iş günü)"]


def payback_text(r: ScenarioCost) -> str:
    if r.net_per_hour is None:
        return "—"
    if not r.net_per_hour.significant:
        return "belirsiz"
    if r.net_per_hour.mean < 0:
        return "kazandırmıyor"
    if r.payback_days is None:
        return "—" if r.one_off is None else "hemen"
    return f"{_days(r.payback_days.mean)} ({_days(r.payback_days.lo)}–{_days(r.payback_days.hi)})"


def cost_rows(c: ScenarioCosts, exp: ScenarioExperiment) -> list[list[str]]:
    """Gösterim satırları. Aynı birimdeki sütunlar aynı basamakla yazılır, böylece satır elle toplanabilir."""
    names = {o.scenario.id: o.scenario.name for o in exp.outcomes}
    hourly = [x for r in c.rows for x in (r.output_per_hour, r.resources_per_hour, r.travel_per_hour,
                                          *((r.net_per_hour.lo, r.net_per_hour.hi) if r.net_per_hour else ())) if x is not None]
    nd, once = decimals(*hourly), decimals(*(r.one_off for r in c.rows if r.one_off is not None))

    def cell(x: float | None) -> str:
        return "girilmedi" if x is None else money(x, True, nd)

    out = []
    for r in c.rows:
        n = r.net_per_hour
        gap = "—" if n is None else f"{cell(n.mean)} [{cell(n.lo)}; {cell(n.hi)}]"
        out.append([names[r.scenario_id], cell(r.output_per_hour), cell(r.resources_per_hour), cell(r.travel_per_hour),
                    gap if n is None or n.significant else f"belirsiz: {gap}",
                    "girilmedi" if r.one_off is None else money(r.one_off, nd=once), payback_text(r)])
    return out
