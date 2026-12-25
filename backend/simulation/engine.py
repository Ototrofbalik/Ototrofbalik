"""[SimPy Engineer] Gerçek SimPy ayrık olay simülasyonu.

Model özeti (ayrıntı: docs/simulation_methodology.md):
- Varlık = parti (lot). `Product.arrival_rate_per_hour` birim/saat; parti varış hızı = rate / batch_size.
- İstasyon kapasitesi `simpy.Resource(capacity)`; opsiyonel `queue_capacity` bir kabul (admission) kaynağıyla
  (capacity + queue_capacity) modellenir; sonraki istasyonda yer yoksa varlık mevcut istasyonu tutarak bekler (blokaj).
- Operatör havuzu `simpy.Store` (kimlikli); hem `requires_operator` işlemleri hem operatör taşımaları aynı havuzu kullanır.
- Taşıma süresi = mesafe / hız + yükleme + boşaltma; mesafe `RouteSet`'ten okunur, rota yoksa/ulaşılamazsa hata.
- Boş seyir (`SimConfig.empty_travel`): araç/operatör son bulunduğu istasyondan yeni işe `EmptyRouter` rotasıyla boş gider;
  bu sürede tahsislidir (doluluğa girer), parti `empty_wait_s` olarak bekler. Boşta birden çok kaynak varsa işe en yakın
  olanı gider (eşitlikte en uzun süredir boşta olan); kaynak bekleyen işler geliş sırasıyla (FIFO) karşılanır.
- Makine arızası (`SimConfig.failures`, docs/machine_breakdowns.md): makine çalışırken bozulur, parti makinede kalır, operatör
  tamir boyunca başka işe gidebilir, iş kaldığı yerden sürer.
- CRN: her ürün için ayrı varış, işlem-süresi ve arıza `numpy.random.Generator` akışı (SeedSequence([seed, akış, ürün, ...])).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import inf, log1p, sqrt

import numpy as np
import simpy
from scipy import stats as sp_stats

from backend.analytics.bottleneck import analyze_bottlenecks
from backend.analytics.machine_failures import LEFT_OUT, NOT_MODELLED, describe, in_layout
from backend.routing.engine import EmptyRouter
from backend.schemas import (
    CI,
    EventRecord,
    EventType,
    MachineFailure,
    Product,
    Project,
    ResourceConfig,
    ResourceStats,
    Route,
    RouteSet,
    RouteStep,
    SimConfig,
    SimKPIs,
    SimResult,
    StationStats,
    VehicleType,
    Workstation,
)

MAX_EVENTS = 100_000   # replikasyon 0 olay logu üst sınırı
VEHICLE_TR = {VehicleType.OPERATOR: "operatör", VehicleType.FORKLIFT: "forklift", VehicleType.AGV: "AGV"}   # hata/bulgu metinleri


class SimulationError(ValueError):
    """Simülasyon girdisi çalıştırılamaz (eksik rota, kaynak, istasyon vb.)."""


class RouteUnavailableError(SimulationError):
    """Bir geçiş için RouteSet'te rota yok veya ulaşılamaz (reachable=False)."""


# --------------------------------------------------------------------------- yardımcılar
class _Level:
    """Parçalı-sabit bir seviyenin [w0, w1] penceresindeki zaman integrali."""

    def __init__(self, w0: float, w1: float) -> None:
        self.w0, self.w1 = w0, w1
        self.v = 0
        self.last = 0.0
        self.area = 0.0

    def _acc(self, t: float) -> None:
        a, b = max(self.last, self.w0), min(t, self.w1)
        if b > a:
            self.area += self.v * (b - a)
        self.last = t

    def change(self, t: float, d: int) -> None:
        self._acc(t)
        self.v += d

    def close(self) -> None:
        self._acc(self.w1)


def _overlap(a: float, b: float, w0: float, w1: float) -> float:
    return max(0.0, min(b, w1) - max(a, w0))


def _draw_failures(key: list[int], u: float, work_s: float, f: MachineFailure) -> list[tuple[float, float]]:
    """Bir işin arızaları: [(o ana kadar çalışılan süre, tamir süresi)]. `u` (0-1) ilk arızanın zamanını verir; ayrıntı akışı
    yalnız arıza varsa kurulur. Üstel dağılım belleksizdir: işleri tek tek çekmek, makine başına çalışma sayacı tutmakla aynıdır."""
    at = -log1p(-u) * f.mtbf_s
    if at >= work_s:
        return []
    rng = np.random.default_rng(np.random.SeedSequence(key))
    out = []
    while at < work_s:
        out.append((at, float(rng.exponential()) * f.mttr_s))
        at += float(rng.exponential()) * f.mtbf_s
    return out


@dataclass
class _Entity:
    id: str
    product: Product
    created: float
    mults: list[float]
    failures: list[list[tuple[float, float]]]     # adım başına arızalar
    queue_s: float = 0.0
    resource_wait_s: float = 0.0
    empty_wait_s: float = 0.0
    processing_s: float = 0.0
    setup_s: float = 0.0
    transport_s: float = 0.0
    loadunload_s: float = 0.0
    repair_s: float = 0.0
    completed: float | None = None


@dataclass
class _Station:
    ws: Workstation
    res: simpy.Resource
    admit: simpy.Resource | None
    busy: _Level
    down: _Level                                  # tamirdeki makine sayısı
    failures: int = 0
    visit_waits: list[float] = field(default_factory=list)       # işlenmeye başlayan partilerin beklemesi
    waiting: dict[str, float] = field(default_factory=dict)      # kuyruktaki parti -> varış anı
    max_q: int = 0
    processed: int = 0
    proc_sum: float = 0.0
    setup_sum: float = 0.0


@dataclass
class _Pool:
    cfg: ResourceConfig
    store: simpy.Store
    busy: _Level
    distance_m: float = 0.0
    travel_s: float = 0.0
    empty_m: float = 0.0
    empty_s: float = 0.0
    at: dict[str, str] = field(default_factory=dict)   # kaynak kimliği -> son bulunduğu istasyon (yoksa bilinmiyor)


@dataclass
class _RepOut:
    kpis: SimKPIs
    stations: list[StationStats]
    resources: list[ResourceStats]
    events: list[EventRecord]
    notes: list[str]
    empty_routes: list[Route]
    empty_unreachable: dict[tuple[str, str, VehicleType], int]


# --------------------------------------------------------------------------- doğrulama
def _validate(project: Project, routes: RouteSet, cfg: SimConfig) -> dict[VehicleType, ResourceConfig]:
    layout = project.layout
    if cfg.warmup_s >= cfg.duration_s:
        raise SimulationError("Isınma süresi toplam süreden kısa olmalıdır.")
    if cfg.arrival not in ("poisson", "deterministic"):
        raise SimulationError(f"Bilinmeyen varış modeli: {cfg.arrival!r}")
    if not (cfg.processing_variability == "deterministic" or cfg.processing_variability.startswith("triangular")):
        raise SimulationError(f"Bilinmeyen işlem süresi değişkenliği: {cfg.processing_variability!r}")
    if routes.layout_id != layout.id:
        raise SimulationError(
            f"RouteSet layout_id={routes.layout_id!r} ile proje layout_id={layout.id!r} uyuşmuyor (eski rota seti)."
        )
    if not project.products:
        raise SimulationError("Projede ürün yok.")
    res_by_v: dict[VehicleType, ResourceConfig] = {}
    for rc in cfg.resources:
        res_by_v[rc.vehicle] = rc
    ids = {w.id for w in layout.workstations}
    need_operator = False
    for p in project.products:
        for s in p.route:
            if s.station_id not in ids:
                raise SimulationError(f"Ürün {p.id!r}: bilinmeyen istasyon {s.station_id!r}.")
            if layout.station(s.station_id).requires_operator:
                need_operator = True
        for a, b in zip(p.route, p.route[1:], strict=False):
            if a.station_id == b.station_id:
                continue
            v = b.transport_in
            r = routes.get(a.station_id, b.station_id, v)
            if r is None:
                raise RouteUnavailableError(f"Rota yok: {a.station_id} -> {b.station_id} ({v.value}).")
            if not r.reachable:
                raise RouteUnavailableError(f"Rota ulaşılamaz: {a.station_id} -> {b.station_id} ({v.value}).")
            rc = res_by_v.get(v)
            if rc is None or rc.count < 1:
                raise SimulationError(f"{layout.station(a.station_id).name} -> {layout.station(b.station_id).name} taşıması için "
                                      f"{VEHICLE_TR[v]} gerekiyor ama adedi 0 veya tanımlı değil.")
    if need_operator:
        rc = res_by_v.get(VehicleType.OPERATOR)
        if rc is None or rc.count < 1:
            names = ", ".join(w.name for w in layout.workstations if w.requires_operator and any(
                s.station_id == w.id for p in project.products for s in p.route))
            raise SimulationError(f"Operatör isteyen istasyonlar ({names}) için en az 1 operatör gerekir.")
    return res_by_v


# --------------------------------------------------------------------------- bir replikasyon
class _Replication:
    def __init__(self, project: Project, routes: RouteSet, cfg: SimConfig, seed: int, record_events: bool,
                 router: EmptyRouter | None):
        self.project, self.routes, self.cfg, self.seed = project, routes, cfg, seed
        self.w0, self.w1 = cfg.warmup_s, cfg.duration_s
        self.env = simpy.Environment()
        self.record = record_events
        self.router = router
        self.used_empty: dict[tuple[str, str, VehicleType, str], Route] = {}
        self.empty_unreachable: dict[tuple[str, str, VehicleType], int] = {}
        self.events: list[EventRecord] = []
        self.events_truncated = False
        res_by_v = _validate(project, routes, cfg)
        self.stations: dict[str, _Station] = {}
        for w in project.layout.workstations:
            admit = None
            if w.queue_capacity is not None:
                admit = simpy.Resource(self.env, capacity=w.capacity + w.queue_capacity)
            self.stations[w.id] = _Station(w, simpy.Resource(self.env, capacity=w.capacity), admit,
                                           _Level(self.w0, self.w1), _Level(self.w0, self.w1))
        self.pools: dict[VehicleType, _Pool] = {}
        for v, rc in res_by_v.items():
            store = simpy.Store(self.env)
            for k in range(1, rc.count + 1):
                store.put(f"{v.value}-{k}")
            self.pools[v] = _Pool(rc, store, _Level(self.w0, self.w1))
        self.wip = _Level(self.w0, self.w1)
        self.wip_by_product: dict[str, int] = {p.id: 0 for p in project.products}
        self.done: list[_Entity] = []
        self.created = 0
        self.rejected: dict[str, int] = {p.id: 0 for p in project.products}
        self.triangular = cfg.processing_variability.startswith("triangular")

    # ---- olay logu
    def _log(self, type_: EventType, ent: _Entity, **kw) -> None:
        if not self.record:
            return
        if len(self.events) >= MAX_EVENTS:
            self.events_truncated = True
            return
        self.events.append(EventRecord(t=self.env.now, type=type_, entity_id=ent.id, product_id=ent.product.id, **kw))

    # ---- varışlar
    def _arrivals(self, idx: int, product: Product):
        arr_rng = np.random.default_rng(np.random.SeedSequence([self.seed, 0, idx]))
        proc_rng = np.random.default_rng(np.random.SeedSequence([self.seed, 1, idx]))
        fail_rng = np.random.default_rng(np.random.SeedSequence([self.seed, 2, idx])) if self.cfg.failures else None
        lot_rate_s = product.arrival_rate_per_hour / product.batch_size / 3600.0
        mean_gap = 1.0 / lot_rate_s
        n = 0
        poisson = self.cfg.arrival == "poisson"
        while True:
            if poisson:
                yield self.env.timeout(float(arr_rng.exponential(mean_gap)))
            elif n > 0:
                yield self.env.timeout(mean_gap)
            n += 1
            # işlem süresi çarpanları varışta çekilir: akış, rota/yerleşimden bağımsız (CRN)
            if self.triangular:
                mults = [float(m) for m in proc_rng.triangular(0.8, 1.0, 1.2, size=len(product.route))]
            else:
                mults = [1.0] * len(product.route)
            draws = fail_rng.random(len(product.route)) if fail_rng is not None else None
            if product.max_wip is not None and self.wip_by_product[product.id] >= product.max_wip:
                self.rejected[product.id] += 1
                continue
            failures = [[] if draws is None else self._failures(step, mults[i], float(draws[i]), [self.seed, 3, idx, n, i])
                        for i, step in enumerate(product.route)]
            ent = _Entity(f"{product.id}-{n:05d}", product, self.env.now, mults, failures)
            self.created += 1
            self.wip.change(self.env.now, +1)
            self.wip_by_product[product.id] += 1
            self._log(EventType.ENTITY_CREATED, ent, station_id=product.route[0].station_id)
            self.env.process(self._flow(ent))

    def _work(self, step: RouteStep, mult: float) -> tuple[float, float]:
        """(hazırlık, işlem) süresi; ikisi de makinenin çalışma süresidir."""
        ws = self.stations[step.station_id].ws
        base = step.processing_time_s if step.processing_time_s is not None else ws.processing_time_s
        setup = step.setup_time_s if step.setup_time_s is not None else ws.setup_time_s
        return setup, base * mult

    def _failures(self, step: RouteStep, mult: float, u: float, key: list[int]) -> list[tuple[float, float]]:
        f = self.cfg.failures.get(step.station_id)
        return [] if f is None else _draw_failures(key, u, sum(self._work(step, mult)), f)

    # ---- varlık akışı
    def _flow(self, ent: _Entity):
        env = self.env
        steps = ent.product.route
        last = len(steps) - 1
        first = self.stations[steps[0].station_id]
        adm = None
        if first.admit is not None:
            t0 = env.now
            adm = first.admit.request()
            yield adm
            ent.queue_s += env.now - t0
        for i, step in enumerate(steps):
            st = self.stations[step.station_id]
            ws = st.ws
            arrive = env.now
            sreq = st.res.request()
            qlen = len(st.res.queue)
            if env.now >= self.w0:
                st.max_q = max(st.max_q, qlen)
            self._log(EventType.QUEUE_ENTERED, ent, station_id=ws.id, queue_len=qlen)
            st.waiting[ent.id] = arrive
            yield sreq
            del st.waiting[ent.id]
            wait = env.now - arrive
            ent.queue_s += wait
            opid = yield from self._call_operator(ent, ws)
            setup, proc = self._work(step, ent.mults[i])
            start = env.now
            if start >= self.w0:
                st.visit_waits.append(wait)
            self._log(EventType.PROCESS_STARTED, ent, station_id=ws.id, resource_id=opid)
            st.busy.change(start, +1)
            worked = 0.0
            for at, repair in ent.failures[i]:
                yield env.timeout(at - worked)
                worked = at
                opid = yield from self._breakdown(ent, st, opid, repair)
            yield env.timeout(setup + proc - worked)
            st.busy.change(env.now, -1)
            self._free_operator(opid)
            self._log(EventType.PROCESS_FINISHED, ent, station_id=ws.id, resource_id=opid)
            ent.processing_s += proc
            ent.setup_s += setup
            if self.w0 <= env.now <= self.w1:
                st.processed += 1
                st.proc_sum += proc
                st.setup_sum += setup
            nadm = None
            nxt = steps[i + 1] if i < last else None
            if nxt is not None:
                nst = self.stations[nxt.station_id]
                if nst.admit is not None and nst is not st:
                    t0 = env.now
                    nadm = nst.admit.request()
                    yield nadm          # blokaj: sonraki kuyrukta yer yok -> mevcut istasyon tutulur
                    ent.queue_s += env.now - t0
            st.res.release(sreq)
            if adm is not None:
                st.admit.release(adm)
            if nxt is None:
                break
            if nxt.station_id != ws.id:
                yield from self._transport(ent, ws.id, nxt.station_id, nxt.transport_in)
            adm = nadm
        ent.completed = env.now
        self.wip.change(env.now, -1)
        self.wip_by_product[ent.product.id] -= 1
        self._log(EventType.ENTITY_COMPLETED, ent, station_id=steps[-1].station_id)
        if self.w0 <= env.now <= self.w1:
            self.done.append(ent)

    def _call_operator(self, ent: _Entity, ws: Workstation):
        """İşlem operatör istiyorsa havuzdan bir operatör alır ve makineye yürütür; kimliğini, istemiyorsa None döner."""
        if not ws.requires_operator:
            return None
        pool = self.pools[VehicleType.OPERATOR]
        t0 = self.env.now
        opid = yield self._acquire(pool, ws.id, "work")
        ent.resource_wait_s += self.env.now - t0
        pool.busy.change(self.env.now, +1)
        yield from self._reposition(ent, pool, opid, ws.id, "work")
        return opid

    def _free_operator(self, opid: str | None) -> None:
        if opid is not None:
            pool = self.pools[VehicleType.OPERATOR]
            pool.store.put(opid)
            pool.busy.change(self.env.now, -1)

    def _breakdown(self, ent: _Entity, st: _Station, opid: str | None, repair: float):
        """Makine çalışırken bozulur: parti makinede bekler, operatör serbest kalır ve tamirden sonra yeniden istenir."""
        env, sid = self.env, st.ws.id
        st.busy.change(env.now, -1)
        st.down.change(env.now, +1)
        if env.now >= self.w0:
            st.failures += 1
        self._free_operator(opid)
        self._log(EventType.MACHINE_FAILED, ent, station_id=sid, resource_id=opid)
        yield env.timeout(repair)
        st.down.change(env.now, -1)
        ent.repair_s += repair
        self._log(EventType.MACHINE_REPAIRED, ent, station_id=sid)
        opid = yield from self._call_operator(ent, st.ws)
        self._log(EventType.PROCESS_RESUMED, ent, station_id=sid, resource_id=opid)
        st.busy.change(env.now, +1)
        return opid

    def _acquire(self, pool: _Pool, target: str, leg: str):
        """Havuzdan kaynak isteği. `store.items` boşta bekleyenlerdir (en uzun boşta olan başta); doluyken bekleyen
        istek yoktur, bu yüzden en yakını başa almak yalnız bu isteği etkiler."""
        idle = pool.store.items
        if self.router is not None and len(idle) > 1:
            best = min(idle, key=lambda rid: self._distance_to(pool, rid, target, leg))
            idle.remove(best)
            idle.insert(0, best)
        return pool.store.get()

    def _distance_to(self, pool: _Pool, rid: str, target: str, leg: str) -> float:
        src = pool.at.get(rid)
        if src is None:
            return inf                 # konumu bilinmeyen kaynak yakın sayılmaz
        if src == target:
            return 0.0
        r = self.router.route(src, target, pool.cfg.vehicle, leg)
        return r.distance_m if r.reachable else inf

    def _reposition(self, ent: _Entity, pool: _Pool, rid: str, target: str, leg: str):
        """Tahsis edilen kaynağın son konumundan işe boş gidişi. Aynı istasyonda 0; ilk işte konum bilinmez, 0."""
        src = pool.at.get(rid)
        pool.at[rid] = target
        if self.router is None or src is None or src == target:
            return
        v = pool.cfg.vehicle
        r = self.router.route(src, target, v, leg)
        if not r.reachable:          # tek yönlü/kapalı ağ: sessizce geçilmez, notes'a yazılır
            k = (src, target, v)
            self.empty_unreachable[k] = self.empty_unreachable.get(k, 0) + 1
            return
        if r.distance_m <= 0:
            return
        self.used_empty[(src, target, v, leg)] = r
        kw = dict(station_id=target if leg == "work" else None, from_id=src, to_id=target, vehicle=v,
                  resource_id=rid, distance_m=r.distance_m)
        self._log(EventType.EMPTY_TRAVEL_STARTED, ent, **kw)
        dur = r.distance_m / pool.cfg.speed_mps
        ov = _overlap(self.env.now, self.env.now + dur, self.w0, self.w1)
        pool.empty_m += r.distance_m * ov / dur
        pool.empty_s += ov
        yield self.env.timeout(dur)
        ent.empty_wait_s += dur
        self._log(EventType.EMPTY_TRAVEL_COMPLETED, ent, **kw)

    def _transport(self, ent: _Entity, a: str, b: str, v: VehicleType):
        env = self.env
        pool = self.pools[v]
        route = self.routes.get(a, b, v)
        dist = route.distance_m
        rc = pool.cfg
        self._log(EventType.TRANSPORT_REQUESTED, ent, from_id=a, to_id=b, vehicle=v, distance_m=dist)
        t0 = env.now
        rid = yield self._acquire(pool, a, "pickup")
        ent.resource_wait_s += env.now - t0
        pool.busy.change(env.now, +1)
        yield from self._reposition(ent, pool, rid, a, "pickup")
        self._log(EventType.TRANSPORT_STARTED, ent, from_id=a, to_id=b, vehicle=v, resource_id=rid, distance_m=dist)
        travel = dist / rc.speed_mps
        t_start = env.now
        a_t, b_t = t_start + rc.load_time_s, t_start + rc.load_time_s + travel
        ov = _overlap(a_t, b_t, self.w0, self.w1)
        if travel > 0:
            pool.distance_m += dist * ov / travel
        pool.travel_s += ov
        yield env.timeout(rc.load_time_s + travel + rc.unload_time_s)
        pool.at[rid] = b
        pool.store.put(rid)
        pool.busy.change(env.now, -1)
        ent.transport_s += travel
        ent.loadunload_s += rc.load_time_s + rc.unload_time_s
        self._log(EventType.TRANSPORT_COMPLETED, ent, from_id=a, to_id=b, vehicle=v, resource_id=rid, distance_m=dist)

    # ---- çalıştır + KPI
    def run(self) -> _RepOut:
        for idx, p in enumerate(self.project.products):
            self.env.process(self._arrivals(idx, p))
        self.env.run(until=self.w1)
        for lv in [self.wip, *[lv for s in self.stations.values() for lv in (s.busy, s.down)], *[p.busy for p in self.pools.values()]]:
            lv.close()
        window = self.w1 - self.w0
        d = self.done
        n = len(d)

        def mean(f) -> float:
            return sum(f(e) for e in d) / n if n else 0.0

        units = sum(e.product.batch_size for e in d)
        all_waits = [w for s in self.stations.values() for w in s.visit_waits]
        kpis = SimKPIs(
            throughput_per_hour=units / (window / 3600.0),
            completed=units,
            avg_cycle_time_s=mean(lambda e: e.completed - e.created),
            avg_lead_time_s=mean(lambda e: e.completed - e.created),
            avg_wip=self.wip.area / window,
            avg_queue_wait_s=sum(all_waits) / len(all_waits) if all_waits else 0.0,
            max_queue_len=max((s.max_q for s in self.stations.values()), default=0),
            total_travel_distance_m=sum(p.distance_m for p in self.pools.values()),
            total_travel_time_s=sum(p.travel_s for p in self.pools.values()),
            empty_travel_distance_m=sum(p.empty_m for p in self.pools.values()),
            avg_processing_s=mean(lambda e: e.processing_s),
            avg_setup_s=mean(lambda e: e.setup_s),
            avg_transport_s=mean(lambda e: e.transport_s),
            avg_loadunload_s=mean(lambda e: e.loadunload_s),
            avg_resource_wait_s=mean(lambda e: e.resource_wait_s),
            avg_empty_wait_s=mean(lambda e: e.empty_wait_s),
            avg_queue_s=mean(lambda e: e.queue_s),
            avg_repair_wait_s=mean(lambda e: e.repair_s),
        )
        sts = []
        for s in self.stations.values():
            k = max(s.processed, 1)
            so_far = s.visit_waits + [self.w1 - t for t in s.waiting.values()]
            sts.append(StationStats(
                station_id=s.ws.id,
                utilization=s.busy.area / (s.ws.capacity * window),
                avg_queue_wait_s=sum(s.visit_waits) / len(s.visit_waits) if s.visit_waits else 0.0,
                max_queue_len=s.max_q,
                processed=s.processed,
                avg_process_s=s.proc_sum / k if s.processed else 0.0,
                avg_setup_s=s.setup_sum / k if s.processed else 0.0,
                failures=s.failures,
                down_share=s.down.area / (s.ws.capacity * window),
                avg_wait_so_far_s=sum(so_far) / len(so_far) if so_far else 0.0,
            ))
        rss = [
            ResourceStats(vehicle=v, utilization=p.busy.area / (p.cfg.count * window) if p.cfg.count else 0.0,
                          distance_m=p.distance_m, busy_s=p.busy.area, empty_travel_m=p.empty_m,
                          empty_travel_s=p.empty_s)
            for v, p in self.pools.items()
        ]
        notes: list[str] = []
        if self.events_truncated:
            notes.append(f"Olay logu {MAX_EVENTS} kayıtta kesildi (replikasyon 0); KPI'lar tüm olaylardan hesaplandı.")
        for pid, c in self.rejected.items():
            if c:
                notes.append(f"Ürün {pid}: max_wip sınırı nedeniyle {c} varış reddedildi (kayıp).")
        notes.append(f"Replikasyon (seed={self.seed}): {self.created} parti oluşturuldu, "
                     f"{len(self.done)} parti pencerede tamamlandı.")
        return _RepOut(kpis, sts, rss, self.events, notes, list(self.used_empty.values()), self.empty_unreachable)


# --------------------------------------------------------------------------- toplama
_INT_FIELDS = {"completed", "max_queue_len"}
_KPI_UNITS = list(SimKPIs.model_fields)


def _aggregate_kpis(reps: list[SimKPIs]) -> SimKPIs:
    out = {}
    for f in _KPI_UNITS:
        vals = [getattr(r, f) for r in reps]
        if f == "max_queue_len":
            out[f] = max(vals)
        elif f == "completed":
            out[f] = round(sum(vals) / len(vals))
        else:
            out[f] = float(np.mean(vals))
    return SimKPIs(**out)


def _ci95(reps: list[SimKPIs]) -> dict[str, CI]:
    n = len(reps)
    if n < 2:
        return {}
    tcrit = float(sp_stats.t.ppf(0.975, n - 1))
    out: dict[str, CI] = {}
    for f in _KPI_UNITS:
        vals = np.array([float(getattr(r, f)) for r in reps])
        m = float(vals.mean())
        half = tcrit * float(vals.std(ddof=1)) / sqrt(n)
        out[f] = CI(mean=m, lo=m - half, hi=m + half, n=n)
    return out


def _aggregate_stations(reps: list[list[StationStats]]) -> list[StationStats]:
    out = []
    for i, first in enumerate(reps[0]):
        col = [r[i] for r in reps]
        out.append(StationStats(
            station_id=first.station_id,
            utilization=float(np.mean([c.utilization for c in col])),
            avg_queue_wait_s=float(np.mean([c.avg_queue_wait_s for c in col])),
            max_queue_len=max(c.max_queue_len for c in col),
            processed=round(float(np.mean([c.processed for c in col]))),
            avg_process_s=float(np.mean([c.avg_process_s for c in col])),
            avg_setup_s=float(np.mean([c.avg_setup_s for c in col])),
            failures=float(np.mean([c.failures for c in col])),
            down_share=float(np.mean([c.down_share for c in col])),
            avg_wait_so_far_s=float(np.mean([c.avg_wait_so_far_s for c in col])),
        ))
    return out


def _aggregate_resources(reps: list[list[ResourceStats]]) -> list[ResourceStats]:
    out = []
    for i, first in enumerate(reps[0]):
        col = [r[i] for r in reps]
        out.append(ResourceStats(
            vehicle=first.vehicle,
            utilization=float(np.mean([c.utilization for c in col])),
            distance_m=float(np.mean([c.distance_m for c in col])),
            busy_s=float(np.mean([c.busy_s for c in col])),
            empty_travel_m=float(np.mean([c.empty_travel_m for c in col])),
            empty_travel_s=float(np.mean([c.empty_travel_s for c in col])),
        ))
    return out


def run_simulation(project: Project, routes: RouteSet, config: SimConfig | None = None,
                   record_events: bool = True) -> SimResult:
    """Rota mesafeleri `routes` içinden (gerçek ağ rotası) gelir. Replikasyonlar seed+i ile; CRN: aynı seed
    iki senaryoda aynı varış/işlem süresi akışını üretmelidir (varış ve süre akışları ayrı RNG'ler).
    Kaynaklar simpy.Resource/Store; olay logu tüm EventType'ları içerir.

    Hata: rota yok/ulaşılamaz -> RouteUnavailableError; diğer geçersiz girdi -> SimulationError (ikisi de ValueError)."""
    cfg = config or project.sim_config
    router = EmptyRouter(project.layout, routes.mode) if cfg.empty_travel else None
    reps = [_Replication(project, routes, cfg, cfg.seed + i, record_events and i == 0, router).run()
            for i in range(cfg.replications)]
    kp = [r.kpis for r in reps]
    kpis = _aggregate_kpis(kp)
    notes = list(reps[0].notes)
    if cfg.replications > 1:
        notes.append(f"{cfg.replications} replikasyon (seed={cfg.seed}..{cfg.seed + cfg.replications - 1}); "
                     "KPI'lar ortalamadır, max_queue_len replikasyonlar arası maksimumdur; olay logu yalnız replikasyon 0.")
    if cfg.warmup_s > 0:
        notes.append(f"Isınma (warmup) {cfg.warmup_s:.0f} s: istatistikler [{cfg.warmup_s:.0f}, {cfg.duration_s:.0f}] s penceresinde.")
    if routes.mode != "network":
        notes.append(f"Rota modu '{routes.mode}': mesafeler ağ rotası değil, yaklaşıktır.")
    if kpis.completed == 0:
        notes.append("Pencerede tamamlanan ürün yok; süre KPI'ları 0 gösterilir (veri yok anlamında).")
    notes.append("Lead time = cycle time (sipariş serbest bırakma/bitmiş ürün gecikmesi modellenmedi).")
    if cfg.empty_travel:
        notes.append("Boş seyir modellendi: araç ve operatör son bulunduğu istasyondan yeni işe koridor rotasıyla boş gider; "
                     "boşta birden çok kaynak varsa en yakını seçilir. Her kaynağın ilk işinde başlangıç yeri bilinmediğinden "
                     "boş seyir 0 alınır; istasyon içi hareket sayılmaz.")
        lost: dict[tuple[str, str, VehicleType], int] = {}
        for r in reps:
            for k, c in r.empty_unreachable.items():
                lost[k] = lost.get(k, 0) + c
        if lost:       # tek yönlü/kapalı ağ: hesaba katılmayan boş seyir gizlenmez
            legs = ", ".join(f"{a} -> {b} ({v.value})" for a, b, v in lost)
            scope = " (tüm replikasyonlarda)" if cfg.replications > 1 else ""
            notes.append(f"Boş dönüş rotası bulunamadı: {sum(lost.values())} görevde{scope} boş seyir hesaba katılmadı ({legs}).")
    else:
        notes.append("Boşta/boş araç seyri modellenmedi (empty_travel_m = 0).")
    fails = in_layout(project.layout, cfg.failures)
    if fails:
        notes.append(f"Makine arızaları: {describe(project.layout, cfg.failures)}. Bunlar makine başına ortalamadır; arıza aralığı "
                     "yalnız çalışılan süredir ve iki süre de rastgele değişir (üstel dağılım). Tamir boyunca parti makinede bekler, "
                     "operatör başka işe gidebilir; iş kaldığı yerden sürer. Diğer istasyonlar hiç bozulmaz.")
    if stray := sorted(cfg.failures.keys() - fails.keys()):
        notes.append(f"Arıza değeri girilen ama yerleşimde bulunmayan istasyon hesaba katılmadı: {', '.join(stray)}.")
    ci95 = _ci95(kp)
    if not fails:
        ci95.pop("avg_repair_wait_s", None)       # modellenmeyen büyüklüğe aralık verilmez
    result = SimResult(
        layout_id=project.layout.id, config=cfg, seed=cfg.seed, kpis=kpis,
        stations=_aggregate_stations([r.stations for r in reps]),
        resources=_aggregate_resources([r.resources for r in reps]),
        events=reps[0].events,
        replication_kpis=kp if cfg.replications > 1 else [],
        replication_resources=[r.resources for r in reps] if cfg.replications > 1 else [],
        ci95=ci95,
        notes=notes, empty_routes=reps[0].empty_routes,
    )
    left_out = [*(x for x in result.not_modelled if x != NOT_MODELLED), *LEFT_OUT] if fails else result.not_modelled
    result.not_modelled = [*left_out, *(["iş öncelikleri (geliş sırası, FIFO)"] if cfg.empty_travel else
                                                   ["boş seyir", "öncelik/dağıtım kuralları (FIFO varsayıldı)"])]
    result.bottleneck_station_id = analyze_bottlenecks(result)["bottleneck_station_id"]
    return result
