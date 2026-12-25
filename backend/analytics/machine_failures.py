"""Makine arızası girdilerinin ve sonuçlarının ortak okunuşu (motor notu, ekran, rapor, asistan). Hesap motorda yapılır."""
from __future__ import annotations

from backend.analytics.number_format import exact
from backend.schemas import Layout, MachineFailure, SimResult

NOT_MODELLED = "arıza"                                                   # değer girilmediyse SimResult.not_modelled'da durur
LEFT_OUT = ["araç arızası", "planlı bakım", "bakım ekibi sayısı"]        # makine arızası modellenince de dışarıda kalanlar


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
