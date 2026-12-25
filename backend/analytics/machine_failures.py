"""Makine arızası girdilerinin ve sonuçlarının ortak okunuşu (motor notu, ekran, rapor, asistan). Hesap motorda yapılır."""
from __future__ import annotations

from backend.analytics.number_format import exact
from backend.schemas import Layout, MachineFailure, Project, SimResult, StationKind, Workstation

NOT_MODELLED = "arıza"                                                   # değer girilmediyse SimResult.not_modelled'da durur
LEFT_OUT = ["araç arızası", "planlı bakım", "bakım ekibi sayısı"]        # makine arızası modellenince de dışarıda kalanlar
OUTDATED = "Makine arıza değerleri değişti; bu sonuç eski değerlerle hesaplandı."
EVERY, REPAIR = "kaç saatte bir bozulur", "tamir kaç dakika sürer"        # giriş alanlarının adı; hata mesajı da bunları kullanır
_NOT_MACHINES = {StationKind.RAW_MATERIAL, StationKind.SHIPPING, StationKind.WAREHOUSE, StationKind.OPERATOR_AREA}


def failures_modelled(r: SimResult) -> bool:
    return bool(r.config.failures) and NOT_MODELLED not in r.not_modelled


def in_layout(layout: Layout, failures: dict[str, MachineFailure]) -> dict[str, MachineFailure]:
    """Yerleşimdeki istasyonların değerleri, istasyon sırasıyla."""
    return {w.id: failures[w.id] for w in layout.workstations if w.id in failures}


def describe(layout: Layout, failures: dict[str, MachineFailure]) -> str:
    """'Cutting 7,5 saatte bir, tamir 30 dakika; Drilling ...'"""
    names = {w.id: w.name for w in layout.workstations}
    return "; ".join(f"{names[i]} {exact(f.mtbf_s / 3600)} saatte bir, tamir {exact(f.mttr_s / 60)} dakika"
                     for i, f in in_layout(layout, failures).items())


def outdated(sim: SimResult, project: Project) -> bool:
    """Sonuç, projedeki güncel arıza değerlerinden başka değerlerle mi hesaplandı?"""
    return in_layout(project.layout, sim.config.failures) != in_layout(project.layout, project.sim_config.failures)


SINGLE_RUN = ("Tek koşuda arıza sayısı ve verime etkisi şansa bağlıdır. Karar için tekrarlı koşulan senaryo deneyine bakın "
              "(Scenario Comparison).")


def total_failures(sim: SimResult) -> float:
    """Koşudaki arıza sayısı; birden çok tekrarda tekrar başına ortalama."""
    return sum(s.failures for s in sim.stations)


def total_down_hours(sim: SimResult, layout: Layout) -> float:
    """Makinelerin istatistik penceresinde arızada geçirdiği toplam süre (makine saati); çok tekrarda tekrar başına ortalama."""
    capacity = {w.id: w.capacity for w in layout.workstations}
    window = sim.config.duration_s - sim.config.warmup_s
    return sum(s.down_share * capacity.get(s.station_id, 0) for s in sim.stations) * window / 3600


def summary(sim: SimResult, layout: Layout) -> str:
    """'3 arıza, toplam 2,3 makine saati duruş'"""
    mean = "tekrar başına ortalama " if sim.config.replications > 1 else ""
    return (f"{mean}{exact(round(total_failures(sim), 1))} arıza, toplam {exact(round(total_down_hours(sim, layout), 1))} "
            "makine saati duruş")


def station_down(sim: SimResult) -> dict[str, tuple[float, float]]:
    """Değer girilen istasyon -> (arızada geçen pay, arıza sayısı). Değer girilmeyen istasyonun arızası bilinmez, 0 sayılmaz."""
    if not failures_modelled(sim):
        return {}
    return {s.station_id: (s.down_share, s.failures) for s in sim.stations if s.station_id in sim.config.failures}


# ------------------------------------------------------------------ giriş formu (saat ve dakika)
def failure_stations(project: Project) -> list[Workstation]:
    """Arıza değeri sorulan istasyonlar: makineler ve değeri zaten girilmiş olanlar."""
    return [w for w in project.layout.workstations
            if w.kind not in _NOT_MACHINES or w.id in project.sim_config.failures]


def to_entry(f: MachineFailure | None) -> tuple[float | None, float | None]:
    return (f.mtbf_s / 3600, f.mttr_s / 60) if f else (None, None)


def read_entries(layout: Layout, entries: dict[str, tuple[float | None, float | None]]) -> dict[str, MachineFailure]:
    """(saat, dakika) girdilerini saniyeye çevirir. İki alanı da boş makine bozulmaz; yarım değer tahminle tamamlanmaz, hata verir."""
    out = {}
    for w in layout.workstations:
        hours, minutes = entries.get(w.id, (None, None))
        if hours is None and minutes is None:
            continue
        if hours is None or minutes is None:
            raise ValueError(f'{w.name}: "{EVERY if hours is None else REPAIR}" boş. İki değeri birlikte girin ya da ikisini de boş bırakın.')
        if hours * 60 < 1 or minutes <= 0:
            raise ValueError(f"{w.name}: arıza aralığı en az 1 dakika, tamir süresi 0'dan büyük olmalı.")
        out[w.id] = MachineFailure(mtbf_s=round(hours * 3600, 6), mttr_s=round(minutes * 60, 6))      # gidiş dönüşte aynı değer kalsın
    return out
