"""Türkçe sayı yazımı (bulgu cümleleri, grafik ve rapor ortak kullanır)."""
from __future__ import annotations


def signed(x: float, nd: int = 2) -> str:
    """Türkçe ondalıklı, işaretli sayı (+3,66). Sıfıra yuvarlanan küçük fark bir basamak fazla yazılır."""
    if x and not round(x, nd) and nd == 2:
        nd = 3
    return f"{x:+.{nd}f}".replace(".", ",")
