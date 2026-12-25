"""[Master sözleşmesi] Senaryo deneyi (operatör / araç / makine ekleme, yeni yerleşim). DONDURULDU."""
from __future__ import annotations

from pydantic import Field, model_validator

from .common import Strict, VehicleType
from .layout import Layout
from .simulation import SimKPIs, SimResult


class ResourceScenario(Strict):
    """Mevcut duruma göre farklar: adet ({operator: +1}, {drill: +1} = paralel makine) ve/veya yeni yerleşim."""
    id: str
    name: str
    vehicle_delta: dict[VehicleType, int] = Field(default_factory=dict)
    station_capacity_delta: dict[str, int] = Field(default_factory=dict)
    layout: Layout | None = None             # None = mevcut yerleşim. Tamamı saklanır: aynı kimlikli alternatif sonra değişebilir
    layout_label: str | None = None          # ör. "Alternatif 2"

    @property
    def changes_resources(self) -> bool:
        return any(self.vehicle_delta.values()) or any(self.station_capacity_delta.values())

    @model_validator(mode="after")
    def _not_empty(self) -> ResourceScenario:
        if not self.changes_resources and self.layout is None:
            raise ValueError(f"Senaryo {self.name!r}: en az bir adet değişikliği veya yeni yerleşim gerekir.")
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


class LayoutChange(Strict):
    """Yeni yerleşimin akış hesabından gelen etkisi (rastgelelik içermez; yalnız yüklü taşıma, D_total)."""
    moved_station_ids: list[str]
    baseline_distance_m_per_hour: float
    distance_m_per_hour: float


class ScenarioOutcome(Strict):
    scenario: ResourceScenario | None      # None = mevcut durum
    sim: SimResult                         # olay logu boş; replication_kpis ve ci95 dolu
    deltas: list[PairedDelta] = Field(default_factory=list)
    layout_change: LayoutChange | None = None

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


class Interval(Strict):
    mean: float
    lo: float
    hi: float
    significant: bool          # aralık sıfırı içermiyor


class ScenarioCost(Strict):
    """Bir senaryonun mevcut duruma göre parasal etkisi (artı = kazanç, eksi = maliyet). İlk üç kalemin toplamı net kazançtır.
    None = gereken maliyet girilmedi (`missing`)."""
    scenario_id: str
    output_per_hour: float | None              # ek üretimin katkı payı
    resources_per_hour: float | None           # eklenen/çıkarılan operatör ve araç
    travel_per_hour: float                     # yol maliyetindeki değişim
    net_per_hour: Interval | None              # tekrar çiftlerinden %95 aralık
    one_off: float | None                      # makine, istasyon taşıma ve duruş
    payback_days: Interval | None              # yalnız tek seferlik maliyet varsa ve net kazanç anlamlı biçimde artıysa
    break_even_margin: float | None            # saatlik maliyeti karşılayan katkı payı; üretim artışı anlamlı değilse None
    missing: list[str]


class ScenarioCosts(Strict):
    """Kayıtlı deneyin, projedeki güncel maliyetlerle hesaplanan parasal sonucu (saklanmaz)."""
    currency: str
    assumed: bool
    work_hours_per_day: float
    entered: bool                              # yol maliyeti dışında en az bir maliyet girildi
    rows: list[ScenarioCost]                   # net kazanca göre azalan; hesaplanamayanlar sonda
    headline: list[str]                        # findings'in rapor özetine giren kısmı
    findings: list[str]
    notes: list[str]
