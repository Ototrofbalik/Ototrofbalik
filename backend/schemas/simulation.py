"""Simülasyon sözleşmeleri."""
from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from pydantic import Field, field_validator, model_validator

from .common import Strict, VehicleType
from .flow import Route


class ResourceConfig(Strict):
    vehicle: VehicleType
    count: int = Field(ge=0)
    speed_mps: float = Field(gt=0)
    load_time_s: float = Field(default=10.0, ge=0)
    unload_time_s: float = Field(default=10.0, ge=0)


Amount = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class CostConfig(Strict):
    """Opsiyonel. None veya eksik anahtar = girilmedi (0 ile aynı değil); girilmeyene bağlı sonuç HESAPLANMAZ.
    Girdilerin anlamı ve formüller: docs/scenario_costs.md"""
    cost_per_meter: dict[VehicleType, Amount] = Field(default_factory=dict)          # yol: yalnız enerji ve aşınma
    labor_cost_per_hour: Amount | None = None                                        # bir operatör
    vehicle_cost_per_hour: dict[VehicleType, Amount] = Field(default_factory=dict)   # bir forklift / AGV
    machine_price: dict[str, Amount] = Field(default_factory=dict)                   # istasyon kimliği -> bir ek makine
    relocation_cost_per_station: Amount | None = None
    relocation_downtime_h: Amount | None = None                                      # taşıma boyunca toplam üretim duruşu
    margin_per_unit: Amount | None = None                                            # satış fiyatı - ürün başına değişen maliyet
    work_hours_per_day: float = Field(default=8.0, gt=0, le=24)
    currency: str = "TRY"
    assumed: bool = True   # demo verisi varsayımsal

    @model_validator(mode="after")
    def _one_place_for_wages(self) -> CostConfig:
        if VehicleType.OPERATOR in self.vehicle_cost_per_hour:
            raise ValueError("Operatörün saatlik maliyeti labor_cost_per_hour alanına yazılır.")
        return self


class MachineFailure(Strict):
    """Bir makinenin arızası; iki değer de zorunludur (yarım girişle hesap yapılmaz). Model: docs/machine_breakdowns.md"""
    mtbf_s: float = Field(ge=60, allow_inf_nan=False)   # iki arıza arasında ortalama ÇALIŞMA süresi (boş bekleme sayılmaz)
    mttr_s: float = Field(gt=0, allow_inf_nan=False)    # bozulmadan yeniden çalışmaya hazır olana kadar ortalama süre

    @field_validator("mtbf_s", "mttr_s")
    @classmethod
    def _to_microseconds(cls, s: float) -> float:
        """Saat/dakika girişi her yoldan (ekran, API, asistan) aynı sayıyı saklasın: 1,1 * 3600 = 3960,0000000000005."""
        return max(round(s, 6), 1e-6)


class SimConfig(Strict):
    duration_s: float = Field(default=8 * 3600, gt=0)
    warmup_s: float = Field(default=0.0, ge=0)
    seed: int = 42
    replications: int = Field(default=1, ge=1)
    resources: list[ResourceConfig]
    arrival: str = "poisson"       # poisson | deterministic
    processing_variability: str = "deterministic"   # deterministic | triangular(±%20)
    empty_travel: bool = True      # araç/operatör bir sonraki işe boş gider (koridor rotası); False = anında belirir
    failures: dict[str, MachineFailure] = Field(default_factory=dict)   # istasyon kimliği -> makine başına; yoksa hiç bozulmaz


class EventType(StrEnum):
    ENTITY_CREATED = "entity_created"
    QUEUE_ENTERED = "queue_entered"
    PROCESS_STARTED = "process_started"
    PROCESS_FINISHED = "process_finished"
    MACHINE_FAILED = "machine_failed"                   # parti makinede kalır, operatör (resource_id) ayrılır
    MACHINE_REPAIRED = "machine_repaired"
    PROCESS_RESUMED = "process_resumed"                 # iş kaldığı yerden sürer (operatör gerekiyorsa geldikten sonra)
    TRANSPORT_REQUESTED = "transport_requested"
    EMPTY_TRAVEL_STARTED = "empty_travel_started"       # station_id dolu => işlem için yürüyüş; boş => yük almaya gidiş
    EMPTY_TRAVEL_COMPLETED = "empty_travel_completed"
    TRANSPORT_STARTED = "transport_started"
    TRANSPORT_COMPLETED = "transport_completed"
    ENTITY_COMPLETED = "entity_completed"


class EventRecord(Strict):
    t: float
    type: EventType
    entity_id: str
    product_id: str
    station_id: str | None = None
    from_id: str | None = None
    to_id: str | None = None
    vehicle: VehicleType | None = None
    resource_id: str | None = None
    distance_m: float | None = None
    queue_len: int | None = None


class StationStats(Strict):
    station_id: str
    utilization: float            # 0..1, busy / (capacity*T); tamir süresi dahil değil
    avg_queue_wait_s: float
    max_queue_len: int
    processed: int
    avg_process_s: float
    avg_setup_s: float
    failures: float = 0.0         # pencerede başlayan arıza sayısı; replikasyonlarda ortalama (yuvarlanmaz)
    down_share: float = 0.0       # 0..1, arızada geçen süre / (capacity*T)
    avg_wait_so_far_s: float = 0.0   # avg_queue_wait_s'e süre sonunda hâlâ kuyrukta olanların o ana kadarki beklemesi de katılırsa


class ResourceStats(Strict):
    vehicle: VehicleType
    utilization: float
    distance_m: float             # yalnız yüklü seyir
    busy_s: float                 # tahsisli süre (boş seyir dahil)
    empty_travel_m: float = 0.0   # boş seyir; modellenmediyse 0.0 (SimResult.not_modelled'da yazar)
    empty_travel_s: float = 0.0


class SimKPIs(Strict):
    throughput_per_hour: float
    completed: int
    avg_cycle_time_s: float
    avg_lead_time_s: float
    avg_wip: float
    avg_queue_wait_s: float
    max_queue_len: int
    total_travel_distance_m: float          # yüklü seyir
    total_travel_time_s: float
    empty_travel_distance_m: float = 0.0    # boş seyir (eski kayıtlarda alan yok => 0)
    # zaman ayrışımı (ürün başına ortalama, s)
    avg_processing_s: float
    avg_setup_s: float
    avg_transport_s: float
    avg_loadunload_s: float
    avg_resource_wait_s: float              # boşta araç/operatör bekleme (yolda geçen süre hariç)
    avg_empty_wait_s: float = 0.0           # tahsis edilen aracın/operatörün boş gelişini bekleme
    avg_queue_s: float
    avg_repair_wait_s: float = 0.0          # parti makinedeyken tamiri bekleme (arıza modellenmediyse 0)


class CI(Strict):
    mean: float
    lo: float
    hi: float
    n: int


class SimResult(Strict):
    layout_id: str
    config: SimConfig
    seed: int
    kpis: SimKPIs
    stations: list[StationStats]
    resources: list[ResourceStats]
    events: list[EventRecord] = Field(default_factory=list)   # replikasyon 0 (çok büyükse kısaltma notu notes'ta)
    replication_kpis: list[SimKPIs] = Field(default_factory=list)
    replication_resources: list[list[ResourceStats]] = Field(default_factory=list)   # replications>1; eski kayıtlarda boş
    ci95: dict[str, CI] = Field(default_factory=dict)         # kpi adı -> CI (replications>1)
    bottleneck_station_id: str | None = None
    empty_routes: list[Route] = Field(default_factory=list)   # replikasyon 0'da kullanılan boş seyir rotaları (leg: pickup|work)
    not_modelled: list[str] = Field(default_factory=lambda: ["arıza", "trafik çakışması", "vardiya"])
    notes: list[str] = Field(default_factory=list)
