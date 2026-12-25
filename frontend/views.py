"""[Frontend] 10 sayfa. Her buton gerçek servis/domain fonksiyonuna bağlıdır; sahte sonuç yoktur."""
from __future__ import annotations

import html
import uuid
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from backend import services, theme
from backend.analytics.bottleneck import (
    analyze_bottlenecks,
    compare_results,
    empty_travel_modelled,
    empty_travel_share,
    scope_mismatch,
)
from backend.analytics.heatmap_figures import from_to_figure, time_grid_compare_figure, time_grid_figure
from backend.analytics.heatmaps import (
    from_to_matrix,
    station_time_down,
    station_time_queue,
    station_time_utilization,
)
from backend.analytics.kpi_labels import kpi_label
from backend.analytics.machine_failures import (
    EVERY,
    OUTDATED,
    REPAIR,
    SINGLE_RUN,
    describe,
    failure_stations,
    failures_modelled,
    in_layout,
    outdated,
    read_entries,
    to_entry,
    total_down_hours,
    total_failures,
)
from backend.analytics.scenario_costs import (
    HOURS,
    NEEDS_RERUN,
    NOT_ENTERED,
    cost_columns,
    cost_fields,
    cost_rows,
    read_cost,
    scenario_costs,
    with_costs,
)
from backend.analytics.scenario_figures import throughput_figure
from backend.config import get_settings
from backend.layout import editing
from backend.layout.validation import validate_layout
from backend.reporting import builder
from backend.reporting.labels import tr_text
from backend.routing.engine import compute_routes, derive_flow_edges
from backend.schemas import (
    OptimizationConfig,
    Point,
    ResourceScenario,
    Rotation,
    ScenarioExperimentConfig,
    SimConfig,
    StationKind,
    VehicleType,
    Workstation,
)
from backend.simulation.experiments import (
    OUTDATED_LAYOUT,
    layout_effect_sentence,
    layouts_outdated,
    make_scenario,
)
from backend.spaghetti.chart import before_after_figure, heatmap_figure, layout_figure, spaghetti_figure
from frontend import actions, ai_panel, hero, labels, state
from frontend.state import Ctx

# Alt paneli varsayılan daraltılmış gösterilen sayfalar (KPI tekrarı olmasın; panel yine erişilebilir).
COMPACT_BOTTOM = {"AI Engineer", "Reports", "Settings"}

NO_PROJECT = "Aktif proje yok. 'Demo yükle' ile örnek bir tesis açın."


def _need_project(ctx: Ctx) -> bool:
    if ctx.project is None:
        st.warning(NO_PROJECT)
        if st.button("Demo yükle", key=f"demo_{st.session_state.get('page')}"):
            state.action_load_demo()
            st.rerun()
        return False
    return True


def _chart(fig: go.Figure, key: str) -> None:
    # theme=None: Streamlit kendi Plotly temasını dayatıp başlıkları kalınlaştırmasın; stil backend.theme'den gelir
    st.plotly_chart(fig, key=key, width="stretch", theme=None)


def _space(px: int = 40) -> None:
    """Bölümler arası boşluk (ayırıcı çizgi yerine)."""
    st.html(f'<div style="height:{px}px"></div>')


def _section(title: str, gap: int = 24) -> None:
    _space(gap)
    st.subheader(title, anchor=False)


def route_order(project) -> list[str]:
    """İstasyon sırası: ürün rotalarındaki ilk görülme sırası (From-To ısı haritası için)."""
    order: list[str] = []
    for pr in project.products:
        for step in pr.route:
            if step.station_id not in order:
                order.append(step.station_id)
    return order


def _need_sim(ctx: Ctx) -> bool:
    if ctx.sim is None:
        st.info("Bu layout için kayıtlı simülasyon yok. 'Run Simulation' ile çalıştırın.")
        return False
    return True


# --------------------------------------------------------------------------- Dashboard
_HERO_CSS = f"""<style>
.ff-title {{margin:0;padding:0;text-align:center;font-family:{theme.FONT_DISPLAY};font-size:40px;line-height:48px;
  font-weight:500;color:{theme.CARBON};overflow-wrap:anywhere}}
.ff-line {{margin:4px 0 0;text-align:center;font-size:14px;line-height:20px;color:{theme.GRAPHITE}}}
.ff-note {{margin:0;text-align:center;font-size:14px;line-height:20px;color:{theme.PEWTER}}}
.ff-legend {{display:none}}
.st-key-dash_metrics [data-testid="stMetric"] {{text-align:center}}
.st-key-dash_metrics [data-testid="stMetric"] label, .st-key-dash_metrics [data-testid="stMetric"] label > div,
.st-key-dash_metrics [data-testid="stMetricValue"] {{display:flex;justify-content:center;width:100%}}
.st-key-dash_metrics [data-testid="stMetricValue"] {{font-size:28px;font-weight:500;line-height:36px;color:{theme.CARBON}}}
.st-key-dash_metrics [data-testid="stMetricLabel"] p {{color:{theme.PEWTER}}}
@media (max-width:640px) {{
  .ff-title {{font-size:28px;line-height:34px}}
  .ff-legend {{display:block;margin:8px 0 16px}}
}}
</style>"""


def _outdated_warning(sim, p, action: str) -> bool:
    """Sonuç projedeki güncel arıza değerleriyle hesaplanmadıysa neyin yeniden çalıştırılacağını söyler."""
    stale = sim is not None and outdated(sim, p)
    if stale:
        st.warning(f"{OUTDATED} {action} yeniden çalıştırın.")
    return stale


def _centered(text: str, css: str, tag: str = "p") -> str:
    return f'<{tag} class="{css}">{html.escape(text)}</{tag}>'


def _dashboard_invite() -> None:
    st.html(_HERO_CSS + _centered("Fabrikanızı burada görün", "ff-title", "h1")
            + _centered("Henüz proje yok. Örnek fabrikayla başlayın; veriler varsayımsaldır.", "ff-line"))
    with st.container(horizontal=True, horizontal_alignment="center"):
        load = st.button("Demo yükle", key=f"demo_{st.session_state.get('page')}", type="primary", width=200)
    if load:
        state.action_load_demo()
        st.rerun()


def _hero_html(layout, bottleneck: str | None) -> str:
    """Satır içi SVG için st.markdown kullanılır (st.html temizleyicisi SVG'yi atar). <div> ile başlayan tek satır:
    markdown içeriği yorumlamaz; kullanıcı metinleri hero modülünde kaçışlanır. Ad listesi dar ekranda görünür."""
    return (f'<div class="ff-hero">{hero.isometric_svg(layout, bottleneck)}</div>'
            f'<p class="ff-note ff-legend">{hero.station_legend(layout)}</p>')


def dashboard(ctx: Ctx) -> None:
    if ctx.project is None:
        _dashboard_invite()
        return
    p = ctx.project
    val = validate_layout(p.layout)
    routes, flow = state.flow_bundle(p)
    bn = analyze_bottlenecks(ctx.sim) if ctx.sim else None
    bid = bn["bottleneck_station_id"] if bn else None

    ok, sentence = state.guarded("Durum özeti", hero.status_sentence, p.layout, ctx.sim)
    head = _HERO_CSS + _centered(p.name, "ff-title", "h1")
    if ok:
        head += _centered(sentence, "ff-line")
    st.html(head)
    if not val.valid:
        errors = sum(i.severity.value == "error" for i in val.issues)
        st.error(f"Layout geçersiz: {errors} hata. Ayrıntı için Layout Designer sayfasına bakın.")
    _outdated_warning(ctx.sim, p, "Simülasyonu")
    st.markdown(_hero_html(p.layout, bid), unsafe_allow_html=True)
    with st.container(horizontal=True, horizontal_alignment="center", key="hero_actions"):
        run_sim, run_opt = actions.render_primary_actions(ctx)
    actions.run_primary_actions(ctx, run_sim, run_opt)

    _space(48)
    with st.container(key="dash_metrics"):
        c = st.columns(4)
        if ctx.sim:
            k = ctx.sim.kpis
            c[0].metric("Verim (adet/saat)", f"{k.throughput_per_hour:.2f}")
            c[1].metric("Ort. çevrim süresi (s)", f"{k.avg_cycle_time_s:.0f}")
        else:
            c[0].metric("Verim (adet/saat)", "—")
            c[1].metric("Ort. çevrim süresi (s)", "—")
        c[2].metric("D_total (m/saat)", f"{flow.total_distance_m_per_hour:.1f}")
        found = f" ({len(val.issues)} bulgu)" if val.issues else ""
        c[3].metric(f"Layout doğrulama{found}", "Geçerli" if val.valid else "GEÇERSİZ")

    # Alt alta: yan yana iki kat planı dar ekranda okunamayacak kadar sıkışıyor.
    _space(48)
    _chart(layout_figure(p.layout, val.issues), "dash_layout")
    _space(48)
    _chart(spaghetti_figure(p.layout, routes, flow), "dash_spag")
    if ctx.sim and bn:
        _section("Darboğaz bulguları", 48)
        st.markdown("\n".join(f"- {f}" for f in labels.bottleneck_findings(bn, p.layout)))
        _section("İstasyon kullanımı (%)", 48)
        _chart(_utilization_figure(ctx.sim, p.layout, bid), "dash_util")
        if failures_modelled(ctx.sim):
            st.caption("Çubuğun üstündeki gri bölüm, makinenin arızalı durduğu süredir.")
    if ctx.opt:
        _, o = ctx.opt
        best = next((a for a in o.alternatives if a.id == o.best_alternative_id), None)
        _section("Son optimizasyon", 48)
        st.write(f"{len(o.alternatives)} alternatif, en iyi: {labels.alt_label(best) if best else 'yok'}.")


def _utilization_figure(sim, layout, bottleneck: str | None) -> go.Figure:
    names, broken = labels.station_names(layout), failures_modelled(sim)
    x = [names.get(s.station_id, s.station_id) for s in sim.stations]
    mark = {"text": ["darboğaz" if s.station_id == bottleneck else "" for s in sim.stations], "textposition": "outside"}
    fig = go.Figure(go.Bar(
        x=x, y=[s.utilization * 100 for s in sim.stations],
        marker_color=[theme.ALERT if s.station_id == bottleneck else theme.BLUE for s in sim.stations],
        hovertemplate="%{x}: %%{y:.1f}" + (" çalışıyor" if broken else "") + "<extra></extra>", **({} if broken else mark)))
    if broken:                                 # üstte, gri: makinenin bozuk durduğu süre
        fig.add_bar(x=x, y=[s.down_share * 100 for s in sim.stations], marker_color=theme.FOG,
                    hovertemplate="%{x}: %%{y:.1f} arızada<extra></extra>", **mark)
        fig.update_layout(barmode="stack")
    fig.update_layout(height=320, margin={"t": 24, "b": 30, "l": 40, "r": 8}, paper_bgcolor=theme.WHITE,
                      plot_bgcolor=theme.WHITE, font={"family": theme.FONT_FIGURE, "color": theme.GRAPHITE},
                      showlegend=False, bargap=0.45)
    fig.update_yaxes(range=[0, 115], gridcolor=theme.CLOUD, zeroline=False)
    fig.update_xaxes(linecolor=theme.SILVER)
    return fig


# --------------------------------------------------------------------------- Layout Designer
def layout_designer(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    p = ctx.project
    assert p is not None
    if st.session_state.get("draft_for") != p.layout.id:
        st.session_state["draft_layout"] = p.layout
        st.session_state["draft_for"] = p.layout.id
    draft = st.session_state["draft_layout"]
    dirty = draft != p.layout
    st.caption(f"Düzenlenen layout: {draft.name} (taslak{' — kaydedilmemiş değişiklik var' if dirty else ''}). "
               "Koordinatlar metre; orijin sol-alt; (x, y) istasyonun sol-alt köşesidir.")
    rep = validate_layout(draft)
    left, right = st.columns([3, 2])
    with left:
        _chart(layout_figure(draft, rep.issues), "designer_fig")
    with right:
        summary = f"Doğrulama: {'geçerli' if rep.valid else 'GEÇERSİZ'} — {len(rep.issues)} bulgu"
        (st.write if rep.valid else st.error)(summary)
        for i in rep.issues:
            level = ":red[Hata]" if i.severity.value == "error" else "Uyarı"
            st.markdown(f"{level} · **{i.code}** — {i.message}")
    tabs = st.tabs(["İstasyon ekle", "Taşı / döndür", "Sil"])
    ids = [s.id for s in draft.workstations]
    names = labels.station_names(draft)

    def station_option(sid: str) -> str:
        return f"{names.get(sid, sid)} ({sid})"

    def apply(new_layout, msg: str) -> None:
        st.session_state["draft_layout"] = new_layout
        state.notify(msg)
        st.rerun()

    with tabs[0], st.form("add_ws"):
        c = st.columns(4)
        nid = c[0].text_input("Kod", key="add_id")
        nname = c[1].text_input("Ad", key="add_name")
        kind = c[2].selectbox("Tür", [k.value for k in StationKind], index=1, key="add_kind",
                              format_func=lambda k: labels.STATION_KIND.get(k, k))
        rot = c[3].selectbox("Dönüş (°)", [r.value for r in Rotation], key="add_rot")
        c = st.columns(4)
        x = c[0].number_input("x (m)", value=0.0, key="add_x")
        y = c[1].number_input("y (m)", value=0.0, key="add_y")
        w = c[2].number_input("Genişlik (m)", min_value=0.1, value=4.0, key="add_w")
        ln = c[3].number_input("Uzunluk (m)", min_value=0.1, value=3.0, key="add_l")
        c = st.columns(4)
        proc = c[0].number_input("İşlem süresi (s)", min_value=0.0, value=60.0, key="add_proc")
        cap = c[1].number_input("Kapasite", min_value=1, value=1, step=1, key="add_cap")
        inx = c[2].number_input("Giriş ofseti x (m)", value=-1.0, key="add_inx")
        outx = c[3].number_input("Çıkış ofseti x (m)", value=1.0, key="add_outx")
        if st.form_submit_button("Ekle"):
            try:
                ws = Workstation(id=nid.strip(), name=nname.strip() or nid.strip(), kind=StationKind(kind), x=x, y=y,
                                 width=w, length=ln, rotation=Rotation(rot), processing_time_s=proc, capacity=int(cap),
                                 input_offset=Point(x=inx, y=0.0), output_offset=Point(x=outx, y=0.0))
                if not ws.id:
                    raise ValueError("Kod boş olamaz.")
                apply(editing.add_workstation(draft, ws), f"'{ws.id}' eklendi.")
            except Exception as exc:  # noqa: BLE001
                st.error(f"Ekleme başarısız: {state.explain_error(exc)}")
    with tabs[1]:
        movable = [s for s in draft.workstations if not s.fixed]
        if not movable:
            st.info("Taşınabilir istasyon yok.")
        else:
            sid = st.selectbox("İstasyon", [s.id for s in movable], key="mv_sid", format_func=station_option)
            cur = draft.station(sid)
            c = st.columns(3)
            mx = c[0].number_input("x (m)", value=float(cur.x), key=f"mv_x_{sid}")
            my = c[1].number_input("y (m)", value=float(cur.y), key=f"mv_y_{sid}")
            mr = c[2].selectbox("Dönüş (°)", [r.value for r in Rotation],
                                index=[r.value for r in Rotation].index(cur.rotation.value), key=f"mv_r_{sid}")
            if st.button("Uygula", key="mv_apply"):
                try:
                    apply(editing.move_workstation(draft, sid, mx, my, mr), f"'{sid}' taşındı/döndürüldü.")
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Taşıma başarısız: {state.explain_error(exc)}")
    with tabs[2]:
        if not ids:
            st.info("İstasyon yok.")
        else:
            sid = st.selectbox("Silinecek istasyon", ids, key="del_sid", format_func=station_option)
            used = [pr.name for pr in p.products if any(s.station_id == sid for s in pr.route)]
            if used:
                st.warning(f"'{sid}' şu ürün rotalarında kullanılıyor: {', '.join(used)}. Silme engellendi.")
            elif st.button("Sil", key="del_apply"):
                try:
                    apply(editing.remove_workstation(draft, sid), f"'{sid}' silindi.")
                except Exception as exc:  # noqa: BLE001
                    st.error(f"Silme başarısız: {state.explain_error(exc)}")
    _space(24)
    force = st.checkbox("Geçersiz layout'u yine de kaydet", key="save_invalid", value=False)
    with st.container(horizontal=True, vertical_alignment="center"):
        save = st.button("Taslağı yeni layout sürümü olarak kaydet", key="save_draft", disabled=not dirty)
        discard = st.button("Taslağı at", key="reset_draft", type="tertiary", disabled=not dirty)
    if save:
        if not rep.valid and not force:
            st.error("Layout geçersiz; kaydetmek için düzeltin veya 'yine de kaydet'i işaretleyin.")
        else:
            new = editing.clone_layout(draft, f"{p.layout.id.split('-v')[0]}-v{uuid.uuid4().hex[:6]}",
                                       f"{p.layout.name} (düzenlendi)")
            ok, saved = state.guarded("Layout kaydı", services.save_layout_version, p.id, new)
            if ok:
                state.notify(f"Yeni layout sürümü kaydedildi: v{saved.version} ({saved.id}).")
                st.session_state.pop("draft_for", None)
                st.rerun()
    if discard:
        st.session_state["draft_layout"] = p.layout
        st.rerun()


# --------------------------------------------------------------------------- Process Flow
def process_flow(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    p = ctx.project
    assert p is not None
    routes, flow = state.flow_bundle(p)
    names = labels.station_names(p.layout)
    st.subheader("Ürün rotaları", anchor=False)
    st.dataframe([{"Ürün": pr.name, "Varış/saat": pr.arrival_rate_per_hour, "Parti": pr.batch_size,
                   "Rota": " → ".join(names.get(s.station_id, s.station_id) for s in pr.route)} for pr in p.products], hide_index=True)
    _space(24)
    c = st.columns(4)
    c[0].metric("D_total (m/saat)", f"{flow.total_distance_m_per_hour:.1f}")
    c[1].metric("Ürün başına (m)", f"{flow.distance_per_unit_m:.2f}")
    c[2].metric("Operatör yürüyüşü (m/sa)", f"{flow.operator_walking_m_per_hour:.1f}")
    c[3].metric("Forklift (m/sa)", f"{flow.forklift_m_per_hour:.1f}")
    st.caption(f"Rota modu: {'koridor ağı' if flow.mode == 'network' else flow.mode}. Taşıma süresi: {flow.transport_time_s_per_hour:.1f} s/saat. "
               + ("Taşıma maliyeti: "
                  f"{flow.material_handling_cost_per_hour:.2f}/saat." if flow.material_handling_cost_per_hour is not None
                  else "Taşıma maliyeti hesaplanamadı (maliyet verisi yok)."))
    _section("From-To tablosu")
    st.dataframe([{"Nereden": names.get(c.from_id, c.from_id), "Nereye": names.get(c.to_id, c.to_id), "Hareket/sa": c.moves_per_hour, "Mesafe (m)": c.distance_m,
                   "m/saat": c.metres_per_hour} for c in flow.cells], hide_index=True)
    _section("From-To ısı haritası")
    value_labels = {"moves": "Hareket sıklığı (hareket/sa)", "metres": "Taşıma yükü (m/sa)", "distance": "Mesafe (m)"}
    value = st.radio("Gösterilen değer", list(value_labels), format_func=value_labels.get, horizontal=True, key="pf_value")
    ok, fig = state.guarded("From-To ısı haritası", lambda: from_to_figure(
        from_to_matrix(p.layout, flow, order=route_order(p)), value))
    if ok:
        _chart(fig, "pf_matrix")
    if routes.unreachable:
        st.error("Ulaşılamayan rotalar: " + "; ".join(
            f"{names.get(a, a)}→{names.get(b, b)} ({labels.vehicle_label(v)})" for a, b, v in routes.unreachable))


# --------------------------------------------------------------------------- Spaghetti
def spaghetti(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    p = ctx.project
    assert p is not None
    routes, flow = state.flow_bundle(p)
    vehicles = st.multiselect("Araçlar", [v.value for v in VehicleType], default=[v.value for v in VehicleType],
                              key="sp_veh", format_func=labels.vehicle_label)
    sel = {VehicleType(v) for v in vehicles} or None
    tab1, tab2 = st.tabs(["Spaghetti", "Isı haritası"])
    with tab1:
        _chart(spaghetti_figure(p.layout, routes, flow, vehicles=sel), "sp_fig")
    with tab2:
        _chart(heatmap_figure(p.layout, routes, flow), "sp_heat")
    if ctx.opt and ctx.opt[1].baseline_layout_id == p.layout.id:
        _, o = ctx.opt
        best = next((a for a in o.alternatives if a.id == o.best_alternative_id), None)
        if best:
            _section(f"Önce / sonra (en iyi alternatif: {labels.alt_label(best)})")
            edges = p.flow_edges or derive_flow_edges(p)
            # Alt grafik başlıkları dar; algoritma adı üstteki satırda.
            after = best.layout.model_copy(update={"name": labels.alt_label(best).split(" (")[0]})
            _chart(before_after_figure((p.layout.model_copy(update={"name": "Mevcut"}), routes, flow),
                                       (after, compute_routes(best.layout, edges), best.flow)), "sp_ba")


# --------------------------------------------------------------------------- Simulation
def _sim_heatmaps(p, sim) -> None:
    """Saatlik doluluk ve kuyruk ısı haritaları (yalnız kayıtlı simülasyon olayları; replikasyon 0)."""
    _section("Zaman içinde istasyon ısı haritaları")
    c = st.columns(2)
    bin_min = c[0].radio("Zaman dilimi", [60, 30], format_func=lambda m: f"{m} dakika", horizontal=True,
                         key="hm_bin")
    stat = c[1].radio("Kuyruk değeri", ["avg", "max"], horizontal=True, key="hm_stat",
                      format_func=lambda x: "Ortalama kuyruk" if x == "avg" else "En büyük kuyruk")
    ok, fig = state.guarded("Doluluk ısı haritası", lambda: time_grid_figure(
        station_time_utilization(sim, p.layout, bin_min * 60.0),
        "Saatlik doluluk" if bin_min == 60 else f"Doluluk ({bin_min} dakikalık dilimler)"))
    if ok:
        _chart(fig, "sim_hm_util")
    ok, fig = state.guarded("Kuyruk ısı haritası", lambda: time_grid_figure(
        station_time_queue(sim, p.layout, bin_min * 60.0, stat),
        "Saatlik kuyruk" if bin_min == 60 else f"Kuyruk ({bin_min} dakikalık dilimler)"))
    if ok:
        _chart(fig, "sim_hm_queue")
    if not failures_modelled(sim):
        return
    ok, fig = state.guarded("Arıza ısı haritası", lambda: time_grid_figure(
        station_time_down(sim, p.layout, bin_min * 60.0),
        "Saatlik arıza" if bin_min == 60 else f"Arıza ({bin_min} dakikalık dilimler)"))
    if ok:
        _chart(fig, "sim_hm_down")


_FAILURE_INPUTS = (
    (EVERY, {"step": 1.0, "format": "%.2f", "placeholder": "ör. 40",
             "help": "İki arıza arasında ortalama kaç saat çalıştığı. Boş beklediği süre sayılmaz. İstasyonda birden çok makine varsa "
                     "makine başına girin."}),
    (REPAIR, {"step": 5.0, "format": "%.1f", "placeholder": "ör. 45",
              "help": "Bozulmadan yeniden çalışmaya hazır olana kadar geçen ortalama süre. Tamirciyi bekleme de içinde."}),
)


def _failure_fields(p) -> dict[str, tuple[float | None, float | None]]:
    """İstasyon -> (saat, dakika). Boş alan "hiç bozulmaz" demektir, 0 değildir.

    Anahtar kayıtlı değeri de taşır: değer başka yerden (asistan onayı, API) değişince alan yeni değerle açılır;
    açık duran formdaki eski değer yenisinin üstüne yazılmaz. Alanın boşaltılabilmesi için bkz. `_cost_form`."""
    stations, values = failure_stations(p), {}
    with st.expander("Makine arızaları", expanded=bool(p.sim_config.failures)):
        st.caption("Boş bırakılan makine hiç bozulmaz. Değerler simülasyonu çalıştırınca projeye kaydedilir; senaryolar ve optimizasyon da "
                   "aynı değerleri kullanır.")
        for i in range(0, len(stations), 2):
            cols = st.columns(4)
            for j, w in enumerate(stations[i:i + 2]):
                saved = to_entry(p.sim_config.failures.get(w.id))
                values[w.id] = tuple(_failure_input(cols[2 * j + k], f"{w.name}: {name}", f"mf_{p.id}_{w.id}_{k}_{saved[k]}",
                                                    saved[k], **kw) for k, (name, kw) in enumerate(_FAILURE_INPUTS))
    return values


def _failure_input(col, label: str, key: str, saved: float | None, **kw) -> float | None:
    if key not in st.session_state:
        st.session_state[key] = saved
    return col.number_input(label, min_value=0.0, value=None, key=key, **kw)


def simulation(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    p = ctx.project
    assert p is not None
    base = p.sim_config
    with st.container(key="sim_settings"):      # st.form değil: formdaki değer üst çubuktaki Run Simulation'a ulaşmaz
        c = st.columns(4)
        dur = c[0].number_input("Süre (saat)", min_value=0.1, value=base.duration_s / 3600, key="sim_dur")
        warm = c[1].number_input("Isınma (saat)", min_value=0.0, value=base.warmup_s / 3600, key="sim_warm")
        seed = c[2].number_input("Seed", value=int(base.seed), step=1, key="sim_seed")
        reps = c[3].number_input("Replikasyon", min_value=1, value=int(base.replications), step=1, key="sim_reps")
        res_inputs = []
        for r in base.resources:
            cc = st.columns(2)
            cnt = cc[0].number_input(f"{labels.vehicle_label(r.vehicle)} adedi", min_value=0, value=int(r.count), step=1,
                                     key=f"sim_cnt_{r.vehicle.value}")
            spd = cc[1].number_input(f"{labels.vehicle_label(r.vehicle)} hızı (m/s)", min_value=0.1, value=float(r.speed_mps),
                                     key=f"sim_spd_{r.vehicle.value}")
            res_inputs.append((r, int(cnt), spd))
        empty = st.checkbox("Boş seyri modelle", value=base.empty_travel, key="sim_empty",
                            help="Araç ve operatör yeni işe bulunduğu yerden boş gider.")
        entries = _failure_fields(p)
        go_ = st.button("Simülasyonu çalıştır", key="sim_run")
    if go_ or ctx.run_sim:
        failures = None
        try:
            failures = read_entries(p.layout, entries)
            cfg: SimConfig = base.model_copy(update={
                "duration_s": dur * 3600, "warmup_s": warm * 3600, "seed": int(seed), "replications": int(reps),
                "empty_travel": empty, "failures": failures,
                "resources": [r.model_copy(update={"count": n, "speed_mps": s}) for r, n, s in res_inputs]})
            SimConfig.model_validate(cfg.model_dump())
        except Exception as exc:  # noqa: BLE001
            st.error(str(exc) if failures is None else f"Geçersiz parametre: {exc}")
        else:
            saved = failures == base.failures or state.guarded("Arıza değerlerinin kaydı", services.save_failures, p.id, failures)[0]
            if saved and state.action_run_simulation(p.id, cfg):
                st.rerun()
    if not _need_sim(ctx):
        return
    sim = ctx.sim
    assert sim is not None
    k = sim.kpis
    _outdated_warning(sim, p, "Simülasyonu")
    _space(24)
    c = st.columns(4)
    c[0].metric("Verim (adet/saat)", f"{k.throughput_per_hour:.2f}")
    c[1].metric("Tamamlanan", k.completed)
    c[2].metric("Ort. çevrim (s)", f"{k.avg_cycle_time_s:.0f}")
    c[3].metric("Ort. WIP", f"{k.avg_wip:.2f}")
    if empty_travel_modelled(sim):
        c = st.columns(4)
        c[0].metric("Yüklü taşıma (m)", f"{k.total_travel_distance_m:.0f}")
        c[1].metric("Boş seyir (m)", f"{k.empty_travel_distance_m:.0f}")
        c[2].metric("Boş seyir payı (%)", f"{empty_travel_share(k.total_travel_distance_m, k.empty_travel_distance_m) * 100:.1f}")
    if failures_modelled(sim):
        c = st.columns(4)
        c[0].metric("Arıza sayısı", f"{round(total_failures(sim), 1):g}")
        c[1].metric("Arızada geçen makine saati", f"{total_down_hours(sim, p.layout):.1f}")
        if sim.config.replications == 1:
            st.caption(SINGLE_RUN)
    st.caption(f"Seed {sim.seed}, replikasyon {sim.config.replications}.")
    st.info("\n".join([f"**Modellenmeyenler:** {', '.join(sim.not_modelled)}.", ""]
                      + [f"- {labels.sim_note(n)}" for n in sim.notes]))
    _section("İstasyonlar")
    st.dataframe(labels.station_rows(sim, p.layout), hide_index=True, placeholder="—")
    _section("Kaynaklar")
    st.dataframe(labels.resource_rows(sim), hide_index=True)
    if sim.ci95:
        _section("%95 güven aralıkları")
        st.dataframe([{"KPI": kpi_label(n), "Ortalama": round(c_.mean, 2), "Alt sınır": round(c_.lo, 2),
                       "Üst sınır": round(c_.hi, 2), "n": c_.n} for n, c_ in sim.ci95.items()], hide_index=True)
    _sim_heatmaps(p, sim)
    runs = services.list_simulation_runs(p.id)
    with st.expander(f"Çalıştırma geçmişi ({len(runs)})"):
        st.dataframe([{"Kayıt": r["id"], "Layout": r["layout_id"], "Seed": r["seed"], "Replikasyon": r["replications"],
                       "Verim (adet/saat)": r["throughput_per_hour"], "Olay sayısı": r["event_count"],
                       "Tarih": r["created_at"][:16].replace("T", " ")} for r in runs], hide_index=True)


# --------------------------------------------------------------------------- Digital Twin
def _twin_scenarios(ctx: Ctx) -> list[tuple[str, object, object]]:
    """(etiket, layout, sim) listesi: 'Mevcut' + (baseline eşleşiyorsa) simülasyonu dolu optimizasyon alternatifleri."""
    p = ctx.project
    assert p is not None and ctx.sim is not None
    out: list[tuple[str, object, object]] = [("Mevcut", p.layout, ctx.sim)]
    if ctx.opt is not None and ctx.opt[1].baseline_layout_id == p.layout.id:
        for alt in ctx.opt[1].alternatives:
            if alt.sim is not None:
                out.append((f"{labels.alt_label(alt)} — mesafe %{alt.distance_reduction_pct:.1f} azalma, aynı seed",
                            alt.layout, alt.sim))
    return out


def digital_twin(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    if not _need_sim(ctx):
        return
    p = ctx.project
    assert p is not None
    try:
        from backend.twin import build_twin_data
        from backend.twin.render import render_twin_html
    except ImportError as exc:
        st.error(f"Digital Twin veri modülü henüz hazır değil ({exc}). Sahte animasyon üretilmez.")
        return
    scenarios = _twin_scenarios(ctx)
    labels = [s[0] for s in scenarios]
    pick = st.selectbox("Senaryo", labels, key="twin_scn") if len(labels) > 1 else labels[0]
    label, layout, sim = scenarios[labels.index(pick)]
    _outdated_warning(sim, p, "Simülasyonu" if sim is ctx.sim else "Optimizasyonu")
    st.caption("Olay logunun yeniden oynatımıdır (yalnız replikasyon 0). Modellenmeyenler oynatıcıda belirtilir.")
    ok, html_doc = state.guarded("Digital Twin", lambda: render_twin_html(
        build_twin_data(layout, state.flow_bundle(p, layout)[0], sim, scenario_label=label.split(" — ")[0], products=p.products),
        f"{p.name} - Digital Twin ({label})"))
    if not ok:
        return
    st.components.v1.html(html_doc, height=900, scrolling=True)
    with st.container(horizontal=True):
        st.download_button("Dijital ikizi HTML olarak indir", data=html_doc.encode("utf-8"), type="tertiary",
                           file_name=f"digital_twin_{p.id}.html", mime="text/html", key="twin_dl")
        keep = st.button("Raporlara kaydet", key="twin_save", type="tertiary")
    if keep:
        out = state.REPORT_DIR / p.id
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"digital_twin_{uuid.uuid4().hex[:8]}.html"
        path.write_text(html_doc, encoding="utf-8")
        ok2, _ = state.guarded("Rapor kaydı", services.save_report, p.id, "twin_html", str(path), f"Digital Twin - {label}")
        if ok2:
            st.write(f"Kaydedildi: {path}")


# --------------------------------------------------------------------------- Optimization
def optimization(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    p = ctx.project
    assert p is not None
    algos = ["simulated_annealing", "swap_search", "local_search", "ortools_assignment"]
    with st.form("opt_form"):
        c = st.columns([2, 1, 1, 1])
        algo = c[0].selectbox("Algoritma", algos, key="opt_algo", format_func=labels.algo_label)
        iters = c[1].number_input("İterasyon", min_value=1, value=400, step=50, key="opt_iter")
        seed = c[2].number_input("Seed", value=7, step=1, key="opt_seed")
        nalt = c[3].number_input("Alternatif sayısı", min_value=1, max_value=10, value=3, key="opt_nalt")
        c = st.columns(2)
        target = c[0].number_input("Hedef mesafe azaltma % (0 = hedefsiz)", min_value=0.0, max_value=100.0, value=0.0,
                                   key="opt_target")
        simalt = c[1].checkbox("Alternatifleri simüle et (CRN)", value=True, key="opt_sim")
        submit = st.form_submit_button("Optimizasyonu çalıştır")
    if submit:
        st.session_state["opt_config"] = OptimizationConfig(
            algorithm=algo, iterations=int(iters), seed=int(seed), n_alternatives=int(nalt),
            target_distance_reduction_pct=target or None, simulate_alternatives=simalt)
        if state.action_optimize(p.id):
            st.rerun()
    if ctx.opt is None:
        st.write("Kayıtlı optimizasyon sonucu yok. Parametreleri seçip optimizasyonu çalıştırın.")
        return
    opt_id, o = ctx.opt
    _section(f"Son sonuç (kayıt #{opt_id})")
    st.write(f"Algoritma: {labels.algo_label(o.config.algorithm)}, seed {o.config.seed}")
    for n in o.infeasibility_notes:
        st.warning(n)
    if o.target_met is not None:
        (st.write if o.target_met else st.error)(f"Hedef {'sağlandı' if o.target_met else 'sağlanamadı'}.")
    d0 = o.baseline_flow.total_distance_m_per_hour
    names = labels.station_names(p.layout)
    st.dataframe([{
        "Alternatif": labels.alt_label(a),
        "Mesafe azalması (%)": round(a.distance_reduction_pct, 1),
        "Verim (adet/saat)": f"{a.sim.kpis.throughput_per_hour:.2f}" if a.sim else "simüle edilmedi",
        "Geçerli": "Evet" if a.validation.valid else "Hayır",
        "D_total (m/sa)": round(a.flow.total_distance_m_per_hour, 1),
        "Baseline D_total (m/sa)": round(d0, 1),
        "Taşınan istasyonlar": ", ".join(names.get(i, i) for i in a.moved_station_ids),
    } for a in o.alternatives], hide_index=True)
    best = next((a for a in o.alternatives if a.id == o.best_alternative_id), None)
    if any(a.sim is not None for a in o.alternatives) and not _scope_warning(ctx, best) and p.sim_config.replications == 1:
        st.caption("Verim değerleri tek koşudan gelir; yerleşimler arasındaki farkın büyüklüğü bu rastgele akışa özeldir.")
    if best is not None and _alternatives(ctx):        # uygulanmış alternatif artık "yeni" değildir
        ok, latest = state.guarded("Senaryo sonucu", services.get_latest_scenario_experiment, p.id, p.layout.id)
        current = ok and latest and not outdated(latest[1].baseline.sim, p)
        repeated = layout_effect_sentence(latest[1], best.layout) if current else None
        st.caption(f"{labels.alt_label(best)}: {repeated}" if repeated else
                   "Verim farkını tekrarlı koşularla ve %95 aralığıyla görmek için Scenario Comparison sayfasında yeni yerleşimi deneyin.")
    if o.rationale:
        with st.expander("Teknik gerekçe (optimizasyon motorunun açıklaması)"):
            st.write(tr_text(o.rationale))
    if not o.alternatives:
        return
    by_id = {a.id: a for a in o.alternatives}
    aid = st.selectbox("Alternatif", list(by_id), format_func=lambda i: labels.alt_label(by_id[i]),
                       index=list(by_id).index(o.best_alternative_id) if o.best_alternative_id in by_id else 0,
                       key="opt_pick")
    alt = by_id[aid]
    st.caption(alt.name)
    _chart(layout_figure(alt.layout.model_copy(update={"name": labels.alt_label(alt)}), alt.validation.issues),
           "opt_layout")
    if st.button("Bu alternatifi yeni layout sürümü olarak uygula", key="opt_apply", disabled=not alt.validation.valid):
        ok, lay = state.guarded("Alternatif uygulama", services.apply_optimization_alternative, p.id, opt_id, alt.id)
        if ok:
            state.notify(f"Alternatif uygulandı: yeni layout sürümü v{lay.version} ({lay.id}) aktif.")
            st.rerun()


# --------------------------------------------------------------------------- Scenario Comparison
def _occupancy_compare(before_sim, before_layout, after_sim, after_layout, key: str,
                       labels: tuple[str, str] = ("Önce", "Sonra")) -> None:
    ok, fig = state.guarded("Doluluk karşılaştırması", lambda: time_grid_compare_figure(
        station_time_utilization(before_sim, before_layout), station_time_utilization(after_sim, after_layout),
        labels))
    if ok:
        _chart(fig, key)


def _alternatives(ctx: Ctx) -> list:
    """Son optimizasyonun denenebilir alternatifleri; başka yerleşimden türetildiyse boş."""
    if not ctx.opt or ctx.opt[1].baseline_layout_id != ctx.project.layout.id:
        return []
    return [a for a in ctx.opt[1].alternatives if a.moved_station_ids and a.validation.valid]


def _scenario_form(ctx: Ctx) -> tuple[bool, list[ResourceScenario], str | None, int]:
    """(gönderildi mi, senaryolar, form hatası, tekrar). Öneriler işaretli gelir; adet farkı veya yerleşim seçildiyse
    kullanıcının senaryosu da koşuya katılır."""
    p = ctx.project
    alts = {a.id: a for a in _alternatives(ctx)}
    best_id = ctx.opt[1].best_alternative_id if alts else None
    ok, suggested = state.guarded("Senaryo önerisi", services.suggest_resource_scenarios, p.id)
    suggested = suggested if ok else []
    names = labels.station_names(p.layout)
    with st.form("scenario_form"):
        st.markdown("Denenecek senaryolar")
        picked = [s for s in suggested
                  if st.checkbox(s.name, value=True, key=f"sc_pick_{p.id}_{p.layout.id}_{s.name}")]
        if ctx.sim is None:
            st.caption("Simülasyon çalıştırılınca darboğaz istasyonuna makine ekleme de önerilir.")
        if not alts:
            searched = ctx.opt and ctx.opt[1].baseline_layout_id == p.layout.id
            st.caption("Son optimizasyon denenebilecek yeni bir yerleşim bulamadı." if searched else
                       "Optimize çalıştırılınca bulunan yeni yerleşimler de denenebilir.")
        active = in_layout(p.layout, p.sim_config.failures)
        st.caption(f"Makine arızaları: {describe(p.layout, active)}. Değerler Simulation sayfasında girilir." if active else
                   "Makineler hiç bozulmaz kabul edilir. Arıza değerleri Simulation sayfasında girilir.")
        st.markdown("Kendi senaryonuz (mevcut adede göre fark; 0 = değişiklik yok)")
        resources = p.sim_config.resources
        c = st.columns(max(len(resources), 1))
        vehicle_delta = {}
        for col, r in zip(c, resources, strict=False):
            vehicle_delta[r.vehicle] = int(col.number_input(
                f"{labels.vehicle_label(r.vehicle)} (şu an {r.count})", min_value=-int(r.count), value=0, step=1,
                key=f"sc_delta_{p.id}_{r.vehicle.value}"))
        c = st.columns(2)
        capacity = {w.id: w.capacity for w in p.layout.workstations}
        station = c[0].selectbox("Makine eklenecek istasyon", list(capacity), index=None, placeholder="İstasyon seçin",
                                 format_func=lambda i: f"{names[i]} (şu an {capacity[i]})",
                                 key=f"sc_station_{p.id}_{p.layout.id}")
        machines = int(c[1].number_input("Makine adedi farkı", value=0, step=1, key=f"sc_machines_{p.id}"))
        c = st.columns(2)
        chosen = c[0].selectbox("Yerleşim", ["", *alts], disabled=not alts,
                                format_func=lambda i: "Mevcut yerleşim" if not i else
                                labels.alt_label(alts[i]) + (", en iyi" if i == best_id else ""),
                                key=f"sc_layout_{p.id}_{ctx.opt[0] if alts else 0}")
        reps = int(c[1].number_input("Tekrar sayısı", min_value=2, max_value=100, value=20, step=1, key="sc_reps",
                                     help="Her senaryo bu kadar tekrar koşulur; çok tekrar aralığı daraltır."))
        sent = st.form_submit_button("Senaryoları çalıştır")

    if machines and station is None:
        return sent, [], "Makine adedi farkı girdiniz; istasyonu da seçin.", reps
    vehicles = {k: n for k, n in vehicle_delta.items() if n}
    stations = {station: machines} if machines else {}
    alt = alts.get(chosen)
    scenarios = list(picked)
    if vehicles or stations or alt:
        custom = make_scenario(p, "custom", vehicles, stations, alt)
        if all((s.vehicle_delta, s.station_capacity_delta, s.layout) != (vehicles, stations, custom.layout) for s in picked):
            scenarios.append(custom)
    error = None if scenarios else "En az bir senaryo işaretleyin veya kendi senaryonuzda bir fark girin."
    return sent, scenarios, error, reps


def _scenario_results(exp, p, alternatives: list) -> None:
    layout = p.layout
    _section("Bulgular", 24)
    for stale, why in ((outdated(exp.baseline.sim, p), OUTDATED), (layouts_outdated(exp, alternatives), OUTDATED_LAYOUT)):
        if stale:
            st.warning(f"{why} Senaryoları yeniden çalıştırın.")
    st.markdown("\n".join(f"- {f}" for f in exp.findings))
    ok, fig = state.guarded("Senaryo grafiği", throughput_figure, exp, layout)
    if ok:
        _chart(fig, "sc_fig")
    with st.container(key="sc_table"):
        st.table([dict(zip(builder.SCENARIO_COLUMNS, row, strict=True))
                  for row in builder.scenario_rows(exp, layout)], hide_index=True)
    for n in exp.notes:
        st.caption(n)


def _cost_form(p, exp) -> None:
    """Yalnız denenen seçeneklerin maliyetleri. Boş alan "girilmedi" demektir, 0 değildir.

    Kayıtlı değer `value` ile verilmez: Streamlit, varsayılanı olan alanı silince varsayılana döner ve alan boşaltılamaz."""
    values: dict[str, float | None] = {}
    fields = cost_fields(exp, p)
    with st.form("cost_form"):
        for i in range(0, len(fields), 3):
            for col, f in zip(st.columns(3), fields[i:i + 3], strict=False):
                day, key = f.key == HOURS, f"cost_{p.id}_{f.key}"
                if key not in st.session_state or (day and st.session_state[key] is None):        # günlük çalışma boş kalamaz
                    st.session_state[key] = read_cost(p.cost, f.key)
                values[f.key] = col.number_input(
                    f.label, min_value=1.0 if day else 0.0, max_value=24.0 if day else None, value=None, step=float(f.step),
                    format="%.3f" if f.step < 1 else "%.0f" if f.step >= 1000 else "%.2f",
                    placeholder=f"ör. {f.example:.12g}", help=f.help, key=key)
        assumed = st.checkbox("Bu maliyetler tahmini", value=bool(p.cost and p.cost.assumed), key=f"cost_assumed_{p.id}")
        sent = st.form_submit_button("Maliyetleri kaydet")
    if sent and state.guarded("Maliyet kaydı", lambda: services.save_costs(p.id, with_costs(p.cost, values, assumed)))[0]:
        st.rerun()


def _scenario_costs(p, exp) -> None:
    _section(builder.COST_TITLE, 48)
    ok, costs = state.guarded("Maliyet hesabı", scenario_costs, exp, p)
    if not ok:
        return
    if costs is None:
        st.caption(NEEDS_RERUN)
        return
    st.write("Her senaryonun net kazancını ve geri ödeme süresini girdiğiniz maliyetlerle hesaplar. Boş bıraktığınız maliyete bağlı "
             "sonuç hesaplanmaz. Değer değiştirince simülasyon yeniden çalışmaz.")
    _cost_form(p, exp)
    if not costs.entered:
        st.caption(NOT_ENTERED)
        return
    if costs.findings:
        st.markdown("\n".join(f"- {f}" for f in costs.findings))
    with st.container(key="cost_table"):
        st.table([dict(zip(cost_columns(costs), row, strict=True)) for row in cost_rows(costs, exp)], hide_index=True)
    for n in costs.notes:
        st.caption(n)


def _resource_scenarios(ctx: Ctx) -> None:
    p = ctx.project
    assert p is not None
    _section(builder.SCENARIO_TITLE, 0)
    st.write("Operatör, araç veya makine eklemenin ya da yeni bir yerleşimin verime etkisini mevcut durumla aynı rastgelelikle "
             "karşılaştırır. Proje ayarları ve kayıtlı yerleşim değişmez.")
    sent, scenarios, error, reps = _scenario_form(ctx)
    if sent:
        if error:
            st.error(error)
        else:
            with st.spinner("Senaryolar çalışıyor..."):
                ok, _ = state.guarded("Senaryo deneyi", lambda: services.run_scenario_experiment_for(
                    p.id, ScenarioExperimentConfig(scenarios=scenarios, replications=reps)))
            if ok:
                st.rerun()
    ok, latest = state.guarded("Senaryo sonucu", services.get_latest_scenario_experiment, p.id, p.layout.id)
    if ok and latest is None:
        st.caption("Bu yerleşim için henüz senaryo sonucu yok.")
    elif ok:
        _scenario_results(latest[1], p, _alternatives(ctx))
        _scenario_costs(p, latest[1])


def scenario_comparison(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    _resource_scenarios(ctx)
    _best_occupancy(ctx)
    _section("Simülasyon kayıtlarını karşılaştır", 48)
    _run_comparison(ctx)


def _comparison_notes(cmp) -> None:
    """Model kapsamı farklıysa ilk not uyarı olarak gösterilir (iyileşme iddiası yapılamaz); diğerleri açıklamadır."""
    for i, n in enumerate(cmp.notes):
        (st.warning if i == 0 and not cmp.comparable else st.caption)(n)


def _scope_warning(ctx: Ctx, best) -> bool:
    """Son optimizasyon eski arıza değerleriyle koştuysa veya son simülasyondan farklı bir modelse uyarır; True = karşılaştırılamaz."""
    if best is None or best.sim is None:
        return False
    if _outdated_warning(best.sim, ctx.project, "Optimizasyonu"):
        return True
    why = scope_mismatch(ctx.sim, best.sim) if ctx.sim else None
    if why:
        st.warning(f"Son optimizasyon ile son simülasyon karşılaştırılamaz: {why}. Aynı ayarla ikisini de yeniden çalıştırın.")
    return why is not None


def _best_occupancy(ctx: Ctx) -> None:
    p = ctx.project
    assert p is not None
    if ctx.sim is None or not ctx.opt or ctx.opt[1].baseline_layout_id != p.layout.id:
        return
    best = next((a for a in ctx.opt[1].alternatives if a.id == ctx.opt[1].best_alternative_id), None)
    if best is not None and best.sim is not None:
        _section("Saatlik doluluk: mevcut / en iyi alternatif (ortak renk ölçeği)", 48)
        _scope_warning(ctx, best)
        _occupancy_compare(ctx.sim, p.layout, best.sim, best.layout, "cmp_hm_best", ("Mevcut", labels.alt_label(best)))


def _run_comparison(ctx: Ctx) -> None:
    p = ctx.project
    assert p is not None
    runs = services.list_simulation_runs(p.id)
    if len(runs) < 2:
        st.write("Karşılaştırma için en az iki simülasyon kaydı gerekir (farklı layout sürümleri veya parametrelerle).")
        return
    versions = {v["id"]: f"v{v['version']}" for v in ctx.layout_versions}
    run_labels = {r["id"]: f"#{r['id']} — {versions.get(r['layout_id'], r['layout_id'])} — seed {r['seed']} — "
                           f"{r['throughput_per_hour']:.2f}/sa" for r in runs}
    c = st.columns(2)
    a = c[0].selectbox("Baseline", list(run_labels), format_func=run_labels.get, key="cmp_a")
    b = c[1].selectbox("Senaryo", list(run_labels), format_func=run_labels.get, index=len(run_labels) - 1, key="cmp_b")
    if a == b:
        st.warning("Aynı kayıt seçildi.")
        return
    sa, sb = services.get_simulation(a), services.get_simulation(b)
    pa, pb = services.get_project(p.id, sa.layout_id), services.get_project(p.id, sb.layout_id)
    fa, fb = state.flow_bundle(pa)[1], state.flow_bundle(pb)[1]
    cmp = compare_results(sa, sb, fa, fb, p)
    (st.caption if cmp.same_seed else st.warning)(
        f"Ortak rastgele sayı (CRN): {'evet' if cmp.same_seed else 'HAYIR'} — seed {cmp.seed}, replikasyon {cmp.replications}")
    _comparison_notes(cmp)
    st.dataframe(labels.comparison_rows(cmp), hide_index=True, height="content")
    _chart(builder.delta_figure(cmp), "cmp_fig")
    _section("Saatlik doluluk: baseline / senaryo (ortak renk ölçeği)")
    _occupancy_compare(sa, pa.layout, sb, pb.layout, "cmp_hm_sel", ("Baseline", "Senaryo"))
    if cmp.savings is None:
        st.write(f"Tasarruf ve ROI hesaplanamadı: {cmp.mismatch or 'proje maliyet verisi yok'}.")
    else:
        st.metric("Taşıma maliyeti tasarrufu (/saat)", f"{cmp.savings['travel_cost_per_hour']:.2f}")
        st.caption(f"Yatırımın geri ödemesi senaryo deneyinden, {builder.COST_TITLE} bölümünde hesaplanır.")


# --------------------------------------------------------------------------- AI Engineer
def ai_engineer(ctx: Ctx) -> None:
    status, detail = ai_panel.gemini_status_text()
    st.write(f"Gemini durumu: **{status}** — {detail}")
    if ai_panel.load_orchestrator() is None:
        st.write("AI modülü henüz hazır değil (backend.agent.orchestrator yok). Aşağıdaki çevrimdışı analiz "
                "deterministiktir ve Gemini gerektirmez.")
    if not _need_project(ctx):
        return
    p = ctx.project
    assert p is not None
    if st.button("Bu tesisi analiz et (çevrimdışı pipeline)", key="ai_page_offline"):
        with st.spinner("Analiz çalışıyor..."):
            ai_panel.offline_analysis(p.id)
        st.rerun()
    for role, text in st.session_state.get("chat", [])[-10:]:
        with st.chat_message(role):
            st.markdown(text)
    st.caption("Sohbet için soru çubuğunu veya asistan panelini kullanın.")
    tasks = services.list_agent_tasks(p.id)
    _section(f"Agent görevleri ({len(tasks)})")
    if not tasks:
        st.caption("Henüz agent görevi yok. Asistana bir istek gönderdiğinizde burada listelenir.")
        return
    st.dataframe([{"Görev": t["id"][:8], "İstek": t["user_text"], "Durum": t["status"],
                   "Araç çağrısı": t["n_tool_calls"]} for t in tasks], hide_index=True)


# --------------------------------------------------------------------------- Reports
def reports(ctx: Ctx) -> None:
    if not _need_project(ctx):
        return
    p = ctx.project
    assert p is not None
    fmts = st.multiselect("Biçimler", ["HTML", "PDF", "Excel", "PNG"], default=["HTML", "PDF", "Excel", "PNG"], key="rep_fmt")
    ai_text = st.text_area("AI yorumu (isteğe bağlı; rapora olduğu gibi eklenir)", key="rep_ai", height=80)
    if ctx.sim is None:
        st.info("Rapor için önce bir simülasyon çalıştırın.")
    if ctx.opt is None:
        st.caption("Optimizasyon sonucu yok: ilgili bölümler 'çalıştırılmadı' olarak yazılır.")
    best, exp = services.get_best_alternative(p.id), services.get_latest_scenario_experiment(p.id, p.layout.id)
    if exp is None:
        st.caption("Senaryo deneyi yok: rapor bu bölüme 'çalıştırılmadı' yazar. "
                   "Scenario Comparison sayfasından çalıştırabilirsiniz.")
    used = {"simülasyon": ctx.sim, "optimizasyon": best and best.sim, "senaryolar": exp and exp[1].baseline.sim}
    if old := [name for name, sim in used.items() if sim and outdated(sim, p)]:
        st.warning(f"Makine arıza değerleri değişti. Eski değerlerle hesaplanan: {', '.join(old)}. Rapordan önce yeniden çalıştırın.")
    if st.button("Rapor üret", key="rep_go", disabled=not fmts):
        if state.generate_report(p.id, fmts, ai_text):
            st.rerun()
    for r in services.list_reports(p.id)[::-1][:20]:
        path = Path(r["path"])
        if path.exists():
            st.download_button(f"{path.name} ({r['created_at'][:16].replace('T', ' ')})", data=path.read_bytes(),
                               file_name=path.name, key=f"dl_{r['id']}", type="tertiary")
        else:
            st.caption(f"{path.name}: dosya bulunamadı")


# --------------------------------------------------------------------------- Settings
def settings_page(ctx: Ctx) -> None:
    s = get_settings()
    status, detail = ai_panel.gemini_status_text()
    st.subheader("Gemini / AI", anchor=False)
    st.write(f"Durum: **{status}** — {detail}")
    st.write(f"Model: `{s.gemini_model or '(tanımsız)'}` · istek/görev: {s.gemini_max_requests_per_task} · "
             f"günlük bütçe: {s.gemini_daily_request_budget}")
    st.write(f"Dış veri paylaşım onayı (.env): {'verildi' if s.external_data_consent else 'verilmedi'}")
    st.caption("Ayarlar .env dosyasından okunur; API anahtarı arayüzde gösterilmez veya saklanmaz.")
    _section("Veritabanı")
    st.code(s.database_url)
    _section("Projeler")
    st.dataframe([{"Ad": x["name"], "Açıklama": x["description"], "Demo": "Evet" if x["is_demo"] else "Hayır",
                   "Veri etiketi": x["data_label"], "Layout sürümü": x["layout_versions"],
                   "Güncellendi": x["updated_at"][:16].replace("T", " "), "Kod": x["id"]} for x in ctx.projects],
                 hide_index=True)
    if st.button("Demo yükle", key="settings_demo"):
        state.action_load_demo()
        st.rerun()


PAGE_FUNCS = {
    "Dashboard": dashboard, "Layout Designer": layout_designer, "Process Flow": process_flow,
    "Spaghetti Analysis": spaghetti, "Simulation": simulation, "Digital Twin": digital_twin, "Optimization": optimization,
    "Scenario Comparison": scenario_comparison, "AI Engineer": ai_engineer, "Reports": reports,
    "Settings": settings_page,
}


# --------------------------------------------------------------------------- alt panel
def bottom_panel(ctx: Ctx, page: str) -> None:
    if ctx.project is None:      # proje yokken boş sekmeler gösterilmez
        return
    _space(48)
    if page in COMPACT_BOTTOM:
        with st.expander("Alt panel: KPI tabloları, olay logu, karşılaştırma", expanded=False):
            _bottom_tabs(ctx)
    else:
        _bottom_tabs(ctx)


def _bottom_tabs(ctx: Ctx) -> None:
    if ctx.sim is not None and ctx.project is not None and outdated(ctx.sim, ctx.project):
        st.caption(f"{OUTDATED} Simülasyonu yeniden çalıştırın.")
    t1, t2, t3 = st.tabs(["KPI tabloları", "Olay logu", "Karşılaştırma sonuçları"])
    with t1:
        if ctx.sim is None:
            st.caption("Simülasyon sonucu yok.")
        else:
            st.dataframe(labels.kpi_rows(ctx.sim), hide_index=True, height="content")
    with t2:
        if ctx.sim is None or ctx.project is None:
            st.caption("Simülasyon sonucu yok.")
        else:
            types = sorted({e.type.value for e in ctx.sim.events})
            pick = st.multiselect("Olay tipi", types, key="ev_types", format_func=lambda t: labels.EVENT.get(t, t))
            evs = [e for e in ctx.sim.events if not pick or e.type.value in pick][:300]
            st.caption(f"Toplam {len(ctx.sim.events)} olay; ilk {len(evs)} gösteriliyor.")
            st.dataframe(labels.event_rows(evs, ctx.project.layout), hide_index=True)
    with t3:
        if ctx.opt is None or ctx.project is None:
            st.caption("Optimizasyon sonucu yok.")
        else:
            o = ctx.opt[1]
            best = next((a for a in o.alternatives if a.id == o.best_alternative_id), None)
            if best is None or best.sim is None or ctx.sim is None or o.baseline_layout_id != ctx.project.layout.id:
                st.caption("Karşılaştırılabilir en iyi alternatif/simülasyon yok.")
            else:
                cmp = compare_results(ctx.sim, best.sim, state.flow_bundle(ctx.project)[1], best.flow, ctx.project)
                st.caption(f"Baseline: mevcut layout. Senaryo: {labels.alt_label(best)}.")
                _comparison_notes(cmp)
                st.dataframe(labels.comparison_rows(cmp), hide_index=True, height="content")
