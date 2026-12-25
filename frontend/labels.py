"""[Frontend] İç adların Türkçe gösterimi ve tablo satırları. Hesap yapılmaz; sayılar kaynak nesnelerden gelir."""
from __future__ import annotations

from typing import Any

from backend.analytics.bottleneck import (
    _FLOW_META,
    _KPI_META,  # birimlerin tek kaynağı
    down_text,
    empty_travel_modelled,
    empty_travel_share,
    kpi_meta,
)
from backend.analytics.kpi_labels import kpi_label
from backend.analytics.machine_failures import station_down
from backend.optimization.engine import ALGO_LABEL
from backend.schemas import (
    EventRecord,
    Layout,
    LayoutAlternative,
    ScenarioComparison,
    SimResult,
    StationKind,
    VehicleType,
)

VEHICLE = {VehicleType.OPERATOR: "Operatör", VehicleType.FORKLIFT: "Forklift", VehicleType.AGV: "AGV"}
STATION_KIND = {
    StationKind.RAW_MATERIAL: "Hammadde", StationKind.MACHINE: "Makine", StationKind.ASSEMBLY: "Montaj",
    StationKind.QUALITY: "Kalite kontrol", StationKind.PACKAGING: "Paketleme", StationKind.SHIPPING: "Sevkiyat",
    StationKind.WAREHOUSE: "Depo", StationKind.OPERATOR_AREA: "Operatör alanı",
}
EVENT = {
    "entity_created": "Parti oluşturuldu", "queue_entered": "Kuyruğa girdi", "process_started": "İşlem başladı",
    "process_finished": "İşlem bitti", "transport_requested": "Taşıma istendi",
    "empty_travel_started": "Boş gidiş başladı", "empty_travel_completed": "Boş gidiş bitti",
    "transport_started": "Taşıma başladı", "transport_completed": "Taşıma bitti",
    "machine_failed": "Makine bozuldu", "machine_repaired": "Tamir bitti", "process_resumed": "İşleme devam edildi",
    "entity_completed": "Parti tamamlandı",
}
TIME_SHARE = {
    "processing_s": "işlem", "setup_s": "hazırlık", "transport_s": "taşıma", "loadunload_s": "yükleme/boşaltma",
    "resource_wait_s": "kaynak bekleme", "empty_wait_s": "aracın boş gelişini bekleme",
    "queue_s": "kuyruk", "repair_wait_s": "tamir bekleme",
}
TOOL_STATUS = {"ok": "başarılı", "error": "hata", "needs_approval": "onay bekliyor", "rejected": "reddedildi"}


def station_names(layout: Layout) -> dict[str, str]:
    return {w.id: w.name for w in layout.workstations}


def vehicle_label(v: VehicleType | str) -> str:
    return VEHICLE.get(v, str(v))


def alt_label(alt: LayoutAlternative) -> str:
    """Kısa alternatif etiketi (grafik başlığı/tablo); tam ad alt.name'de durur."""
    algo = ALGO_LABEL.get(alt.algorithm, alt.algorithm)
    if not algo.startswith("OR-"):
        algo = algo[0].lower() + algo[1:]
    return f"Alternatif {alt.id.rsplit('-', 1)[-1]} ({algo})"


def algo_label(name: str) -> str:
    return ALGO_LABEL.get(name, name)


def _num(v: float) -> float:
    return round(float(v), 2)


def _unit(name: str) -> str:
    if name.startswith("flow."):
        return _FLOW_META.get(name[5:], ("", 0))[0]
    return _KPI_META.get(name, ("", 0))[0]


def kpi_rows(sim: SimResult) -> list[dict[str, Any]]:
    shown = kpi_meta(sim)
    return [{"KPI": kpi_label(n), "Değer": _num(v), "Birim": _unit(n)} for n, v in sim.kpis.model_dump().items() if n in shown]


def comparison_rows(cmp: ScenarioComparison) -> list[dict[str, Any]]:
    better = {True: "Evet", False: "Hayır", None: "—"}
    return [{"KPI": kpi_label(d.name), "Birim": d.unit, "Baseline": _num(d.baseline), "Senaryo": _num(d.scenario),
             "Fark": _num(d.delta_abs), "Fark (%)": "—" if d.delta_pct is None else f"{d.delta_pct:+.2f}",
             "Daha iyi": better[d.better]} for d in cmp.deltas]


def station_rows(sim: SimResult, layout: Layout) -> list[dict[str, Any]]:
    names, down = station_names(layout), station_down(sim)            # modellenmediyse sütun yok; "Modellenmeyenler" söyler

    def breakdowns(sid: str) -> dict[str, float | None]:
        share, n = down.get(sid, (None, None))
        return {"Arızada (%)": None if share is None else round(share * 100, 1), "Arıza sayısı": None if n is None else round(n, 1)}

    return [{"İstasyon": names.get(s.station_id, s.station_id), "Doluluk (%)": round(s.utilization * 100, 1),
             **(breakdowns(s.station_id) if down else {}),
             "Ort. kuyruk bekleme (s)": round(s.avg_queue_wait_s, 1), "Maks. kuyruk": s.max_queue_len,
             "İşlenen": s.processed, "Ort. işlem (s)": round(s.avg_process_s, 1),
             "Ort. hazırlık (s)": round(s.avg_setup_s, 1), "Kod": s.station_id} for s in sim.stations]


def resource_rows(sim: SimResult) -> list[dict[str, Any]]:
    show_empty = empty_travel_modelled(sim)  # modellenmediyse sütun yok; notta belirtilir
    rows = []
    for r in sim.resources:
        row = {"Kaynak": vehicle_label(r.vehicle), "Doluluk (%)": round(r.utilization * 100, 1),
               "Yüklü mesafe (m)": round(r.distance_m, 1), "Meşgul süre (s)": round(r.busy_s, 1)}
        if show_empty:
            row["Boş seyir (m)"] = round(r.empty_travel_m, 1)
            row["Boş seyir payı (%)"] = round(empty_travel_share(r.distance_m, r.empty_travel_m) * 100, 1)
        rows.append(row)
    return rows


def event_rows(events: list[EventRecord], layout: Layout) -> list[dict[str, Any]]:
    names = station_names(layout)

    def st_name(sid: str | None) -> str:
        return names.get(sid, sid) if sid else ""

    return [{"Zaman (s)": round(e.t, 1), "Olay": EVENT.get(e.type.value, e.type.value), "Parti": e.entity_id,
             "Ürün": e.product_id, "İstasyon": st_name(e.station_id), "Nereden": st_name(e.from_id),
             "Nereye": st_name(e.to_id), "Araç": vehicle_label(e.vehicle) if e.vehicle else "",
             "Kaynak": e.resource_id or "", "Mesafe (m)": "" if e.distance_m is None else f"{e.distance_m:g}",
             "Kuyruk": "" if e.queue_len is None else str(e.queue_len)} for e in events]


def bottleneck_findings(bn: dict, layout: Layout) -> list[str]:
    """analyze_bottlenecks'in yapısal çıktısından istasyon adlı, Türkçe bulgular."""
    names = station_names(layout)
    out = []
    bid = bn["bottleneck_station_id"]
    if bid:
        t = bn["ranking"][0]
        out.append(f"Darboğaz adayı: {names.get(bid, bid)} (kullanım %{t['utilization'] * 100:.1f}{down_text(t)}, ort. kuyruk "
                   f"bekleme {t['avg_queue_wait_s']:.0f} s, maks. kuyruk {t['max_queue_len']}).")
    for rc in bn["resource_constraints"]:
        if rc["saturated"]:
            out.append(f"Kaynak {vehicle_label(rc['vehicle'])} doygun (kullanım %{rc['utilization'] * 100:.1f}).")
    shares = bn["time_breakdown_share"]
    if sum(bn["time_breakdown_s"].values()) > 0:
        dom = max(shares, key=shares.get)
        out.append(f"Ürün başına süre dağılımında en büyük pay: {TIME_SHARE.get(dom, dom)} "
                   f"(%{shares[dom] * 100:.1f}).")
    return out


def sim_note(note: str) -> str:
    """Motorun teknik notlarını sade Türkçeye çevirir; tanınmayan not aynen gösterilir (bilgi gizlenmez)."""
    if note.startswith("Lead time = cycle time"):
        return ("Temin süresi çevrim süresine eşit alınır (sipariş serbest bırakma ve bitmiş ürün gecikmesi "
                "modellenmedi).")
    if "empty_travel_m = 0" in note:
        return "Boş (yüksüz) araç seyri modellenmedi; boş seyir mesafesi 0 alınır."
    return note
