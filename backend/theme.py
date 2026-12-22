"""[Master sözleşmesi — DONDURULDU] Tasarım belirteçleri. Arayüz, figürler, rapor ve Digital Twin renkleri buradan gelir.

Gerekçe ve kurallar: docs/design_system.md. Yeni renk eklenmez; ihtiyaç varsa CONTRACT REQUEST.
"""
from __future__ import annotations

# --- krom (arayüz)
BLUE = "#3E6AE1"          # tek vurgu: birincil düğme, etkin durum
WHITE = "#FFFFFF"
ASH = "#F4F4F4"           # alternatif yüzey
CARBON = "#171A20"        # başlık, menü
GRAPHITE = "#393C41"      # gövde metni
PEWTER = "#5C5E62"        # ikincil metin
FOG = "#8E8E8E"           # yer tutucu, devre dışı (gövde metni için KULLANMA: kontrast yetersiz)
CLOUD = "#EEEEEE"         # ayırıcı çizgi
SILVER = "#D0D1D2"        # ince kenarlık

# --- işlevsel istisna: yalnız geçersiz layout, darboğaz, tutarsızlık, kötüleşen KPI
ALERT = "#B3261E"

FONT = '"Universal Sans Text", -apple-system, "Segoe UI", Arial, sans-serif'
FONT_DISPLAY = '"Universal Sans Display", -apple-system, "Segoe UI", Arial, sans-serif'
FONT_FIGURE = "Arial, sans-serif"
RADIUS_PX = 4
TRANSITION = "0.33s"

# --- veri renkleri
VEHICLE = {"operator": BLUE, "forklift": CARBON, "agv": FOG}
SEQ_BLUE = [[0.0, "#F7F9FE"], [0.35, "#B4C4F4"], [0.7, BLUE], [1.0, "#1D3785"]]      # doluluk, akış
SEQ_GRAY = [[0.0, "#FAFAFA"], [0.35, "#C9CACC"], [0.7, "#6B6E73"], [1.0, CARBON]]    # kuyruk
# Digital Twin istasyon durumu: tek tonda yoğunluk (boş -> işlemde -> kuyruk>=1 -> kuyruk>=5)
STATION_STATE = {"idle": WHITE, "working": "#E6ECFC", "queue": "#B4C4F4", "queue_high": "#7F9BEC"}
KPI_BETTER, KPI_WORSE, KPI_NEUTRAL = BLUE, ALERT, SILVER
