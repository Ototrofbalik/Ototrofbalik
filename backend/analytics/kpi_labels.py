"""[Master sözleşmesi] KPI iç adı -> kullanıcıya gösterilen Türkçe ad. Rapor, Excel ve arayüz buradan okur.

İç adlar (KpiDelta.name, SimKPIs alanları) veri anahtarı olarak DEĞİŞMEZ; yalnız gösterim çevrilir.
"""
from __future__ import annotations

KPI_LABELS: dict[str, str] = {
    "throughput_per_hour": "Verim",
    "completed": "Tamamlanan ürün",
    "avg_cycle_time_s": "Ort. çevrim süresi",
    "avg_lead_time_s": "Ort. temin süresi",
    "avg_wip": "Ort. WIP (süreçteki ürün)",
    "avg_queue_wait_s": "Ort. kuyruk bekleme (ziyaret başına)",
    "max_queue_len": "Maks. kuyruk uzunluğu",
    "total_travel_distance_m": "Toplam taşıma mesafesi (simülasyon)",
    "total_travel_time_s": "Toplam taşıma süresi (simülasyon)",
    "empty_travel_distance_m": "Boş seyir mesafesi (simülasyon)",
    "avg_processing_s": "Ürün başına işlem süresi",
    "avg_setup_s": "Ürün başına hazırlık süresi",
    "avg_transport_s": "Ürün başına taşıma süresi",
    "avg_loadunload_s": "Ürün başına yükleme/boşaltma süresi",
    "avg_resource_wait_s": "Ürün başına kaynak bekleme",
    "avg_empty_wait_s": "Ürün başına aracın boş gelişini bekleme",
    "avg_queue_s": "Ürün başına kuyruk süresi",
    "avg_repair_wait_s": "Ürün başına tamir bekleme",
    "flow.total_distance_m_per_hour": "Taşıma mesafesi (akış)",
    "flow.distance_per_unit_m": "Ürün başına taşıma mesafesi",
    "flow.operator_walking_m_per_hour": "Operatör yürüyüşü",
    "flow.forklift_m_per_hour": "Forklift mesafesi",
    "flow.agv_m_per_hour": "AGV mesafesi",
    "flow.transport_time_s_per_hour": "Taşıma süresi (akış)",
}


def kpi_label(name: str) -> str:
    """Türkçe ad; sözlükte yoksa iç adı aynen döner (bilgi gizlenmez)."""
    return KPI_LABELS.get(name, name)
