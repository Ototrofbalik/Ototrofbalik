"""[Master sözleşmesi] Kaynak senaryosu deneyi (operatör / araç / makine ekleme). DONDURULDU."""
from __future__ import annotations

from pydantic import Field, model_validator

from .common import Strict, VehicleType
from .simulation import SimKPIs, SimResult


class ResourceScenario(Strict):
    """Mevcut duruma göre adet farkları. Örn. {operator: +1} ve {drill: +1} (paralel makine)."""
    id: str
    name: str
    vehicle_delta: dict[VehicleType, int] = Field(default_factory=dict)
    station_capacity_delta: dict[str, int] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _not_empty(self) -> ResourceScenario:
        if not any(self.vehicle_delta.values()) and not any(self.station_capacity_delta.values()):
            raise ValueError(f"Senaryo {self.name!r}: en az bir adet değişikliği gerekir.")
        return self


class ScenarioExperimentConfig(Strict):
    scenarios: list[ResourceScenario] = Field(min_length=1, max_length=12)
    replications: int = Field(default=20, ge=2, le=100)        # eşleştirilmiş güven aralığı için en az 2
    processing_variability: str = "triangular(±%20)"           # sabit süreler yapay faz kilitlenmesi yaratabilir


class PairedDelta(Strict):
    """Aynı seed'li replikasyon çiftlerinin farkı (senaryo - mevcut) ve %95 eşleştirilmiş t aralığı."""
    name: str                      # SimKPIs alan adı
    unit: str
    baseline: float
    scenario: float
    mean: float
    lo: float
    hi: float
    pct: float | None
    significant: bool              # aralık sıfırı içermiyor
    better: bool | None            # None = yön belirsiz veya fark anlamlı değil


class ScenarioOutcome(Strict):
    scenario: ResourceScenario | None      # None = mevcut durum
    sim: SimResult                         # olay logu boş; replication_kpis ve ci95 dolu
    deltas: list[PairedDelta] = Field(default_factory=list)

    @property
    def kpis(self) -> SimKPIs:
        return self.sim.kpis

    def delta(self, name: str) -> PairedDelta | None:
        return next((d for d in self.deltas if d.name == name), None)


class ScenarioExperiment(Strict):
    project_id: str
    layout_id: str
    config: ScenarioExperimentConfig
    baseline: ScenarioOutcome
    outcomes: list[ScenarioOutcome]
    ranking: list[str]                     # senaryo id'leri, ortalama verim farkına göre büyükten küçüğe
    findings: list[str] = Field(default_factory=list)   # yalnız hesaplanmış sayılardan üretilen Türkçe cümleler
    notes: list[str] = Field(default_factory=list)      # varsayımlar / sınırlar
