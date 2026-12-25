"""Türkçe sayı yazımı (bulgu cümleleri, grafik ve rapor ortak kullanır)."""
from __future__ import annotations

_TR = str.maketrans(",.", ".,")


def signed(x: float, nd: int = 2) -> str:
    """Türkçe ondalıklı, işaretli sayı (+3,66). Sıfıra yuvarlanan küçük fark bir basamak fazla yazılır."""
    if x and not round(x, nd) and nd == 2:
        nd = 3
    return f"{x:+.{nd}f}".replace(".", ",")


def decimals(*xs: float) -> int:
    """Birlikte okunan tutarların ortak basamağı: en büyüğü 100 veya üstüyse kuruşsuz, değilse iki basamak."""
    return 0 if max((abs(x) for x in xs), default=0.0) >= 100 else 2


def exact(x: float) -> str:
    """Kullanıcının girdiği değer, yuvarlanmadan: 1.500.000 / 0,005 / 8."""
    return f"{x:,.10f}".rstrip("0").rstrip(".").translate(_TR)


def money(x: float, sign: bool = False, nd: int | None = None) -> str:
    """Türkçe yazımlı tutar: 1.234 / 84,50 / +142. Sıfıra yuvarlanan tutar işaretsiz "0" yazılır."""
    nd = decimals(x) if nd is None else nd
    if not round(x, nd):
        return "0"
    return f"{x:{'+' if sign else ''},.{nd}f}".translate(_TR)
