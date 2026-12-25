"""[Frontend&Reporting Engineer] Raporda gösterilen Türkçe adlar (yalnız gösterim; veri anahtarları değişmez)."""
from __future__ import annotations

import re

from backend.analytics.bottleneck import BREAKDOWN_LABELS
from backend.analytics.kpi_labels import KPI_LABELS
from backend.optimization.engine import ALGO_LABEL

_VEHICLE = {"operator": "Operatör", "forklift": "Forklift", "agv": "AGV"}
_KIND = {
    "raw_material": "Hammadde", "machine": "Makine", "assembly": "Montaj", "quality": "Kalite kontrol",
    "packaging": "Paketleme", "shipping": "Sevkiyat", "warehouse": "Depo", "operator_area": "Operatör alanı",
}
_EVENT = {
    "entity_created": "Ürün oluşturuldu", "queue_entered": "Kuyruğa giriş", "process_started": "İşlem başladı",
    "process_finished": "İşlem bitti", "transport_requested": "Taşıma istendi",
    "empty_travel_started": "Boş gidiş başladı", "empty_travel_completed": "Boş gidiş bitti",
    "transport_started": "Taşıma başladı", "transport_completed": "Taşıma tamamlandı",
    "machine_failed": "Makine bozuldu", "machine_repaired": "Tamir bitti", "process_resumed": "İşleme devam edildi",
    "entity_completed": "Ürün tamamlandı",
}
_MODE = {"network": "koridor ağı", "euclidean": "kuş uçuşu", "manhattan": "Manhattan"}
_SEVERITY = {"error": "hata", "warning": "uyarı", "info": "bilgi"}
_ARRIVAL = {"poisson": "Poisson (rastgele)", "deterministic": "Sabit aralıklı"}
_VARIABILITY = {"deterministic": "Sabit", "triangular": "Üçgen dağılım (±%20)"}
_WEIGHT = {"distance": "mesafe", "walking": "yürüyüş", "adjacency": "yakınlık", "area": "alan"}

# Domain modüllerinin ürettiği açıklama metinlerindeki iç/İngilizce terimler (sayılara dokunulmaz).
_TERMS: list[tuple[str, str]] = [
    (r"Lead time = cycle time", "Temin süresi = çevrim süresi"),
    (r"empty_travel_m", "boş seyir mesafesi"),
    (r"max_wip", "en büyük WIP"),
    (r"FlowMetrics", "akış metrikleri"),
    (r"\(validate\+", "(doğrulama+"),
    (r"\bbaseline'dan\b", "mevcut durumdan"),
    (r"\bBaseline\b", "Mevcut durum"),
    (r"\bbaseline\b", "mevcut durum"),
    (r"\bthroughput'u\b", "verimi"),
    (r"\bthroughput\b", "verim"),
    (r"\blead time\b", "temin süresi"),
    (r"\boperator\b", "operatör"),
    (r"\bagv\b", "AGV"),
]


def tr_text(text: str) -> str:
    """Domain açıklama/not metnini gösterim için Türkçeleştirir. Kullanıcı verisine uygulanmaz."""
    for name in sorted(KPI_LABELS, key=len, reverse=True):
        if "_" in name:
            text = re.sub(rf"(?<![\w.]){re.escape(name)}(?!\w)", KPI_LABELS[name], text)
    for pattern, repl in _TERMS:
        text = re.sub(pattern, repl, text)
    return text


def vehicle_label(code: str) -> str:
    return _VEHICLE.get(code, code)


def kind_label(code: str) -> str:
    return _KIND.get(code, code)


def event_label(code: str) -> str:
    return _EVENT.get(code, code)


def mode_label(code: str) -> str:
    return _MODE.get(code, code)


def severity_label(code: str) -> str:
    return _SEVERITY.get(code, code)


def arrival_label(code: str) -> str:
    return _ARRIVAL.get(code, code)


def variability_label(code: str) -> str:
    return _VARIABILITY.get(code, code)


def algorithm_label(code: str) -> str:
    return ALGO_LABEL.get(code, code)


def breakdown_label(code: str) -> str:
    return BREAKDOWN_LABELS.get(code, code)


def weights_label(weights: dict[str, float]) -> str:
    return ", ".join(f"{_WEIGHT.get(k, k)}={v:g}" for k, v in weights.items())
