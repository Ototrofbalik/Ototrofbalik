"""FactoryFlow AI — Streamlit arayüzü. Çalıştırma (repo kökünden): `streamlit run frontend/streamlit_app.py`."""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import streamlit as st  # noqa: E402

from backend import services  # noqa: E402
from frontend import ai_panel, state, views  # noqa: E402

# Streamlit'in geniş varsayılan kenar boşlukları içeriği daraltıyor.
_CSS = """<style>
[data-testid="stMainBlockContainer"] {padding: 3.5rem 1.5rem 2rem 1.5rem; max-width: 100%;}
</style>"""


def _ai_panel_toggle(page: str) -> bool:
    """AI paneli aç/kapa. Tercih oturumda kalır; Digital Twin ayrı tutulur ve varsayılan kapalıdır."""
    slot = "_ai_open_twin" if page == "Digital Twin" else "_ai_open"
    st.session_state.setdefault(slot, page != "Digital Twin")
    st.session_state["ai_toggle"] = st.session_state[slot]

    def remember() -> None:
        st.session_state[slot] = st.session_state["ai_toggle"]

    return st.toggle("AI paneli", key="ai_toggle", on_change=remember,
                     help="Sağdaki AI asistanı panelini aç/kapat. Kapalıyken içerik tüm genişliği kullanır.")


def main() -> None:
    st.set_page_config(page_title="FactoryFlow AI", page_icon="🏭", layout="wide", initial_sidebar_state=240)
    st.html(_CSS)
    ctx = state.load_ctx()

    with st.sidebar:
        st.subheader("🏭 FactoryFlow AI")
        page = st.radio("Menü", state.PAGES, key="page", label_visibility="collapsed")
        if ctx.project and ctx.project.data_label:
            st.warning(ctx.project.data_label)

    # ---- üst bar (dar ekranda alt satıra kayar). Eylemler konteynerin DIŞINDA çalışır; yoksa ilerleme
    # göstergesi ve hata mesajları düğmelerin arasına girer.
    has = ctx.project is not None
    load_demo = False
    scenario_pick: str | None = None
    with st.container(key="topbar", horizontal=True, vertical_alignment="bottom"):
        ids = [p["id"] for p in ctx.projects]
        if ids:
            names = {p["id"]: p["name"] for p in ctx.projects}
            st.selectbox("Proje", ids, format_func=names.get, key="project_id", width=220)
        else:
            st.caption("Kayıtlı proje yok.", width="content")
            load_demo = st.button("Demo yükle", key="top_demo")
        if ctx.project and ctx.layout_versions:
            active = ctx.project.layout.id
            vids = [v["id"] for v in ctx.layout_versions]
            labels = {v["id"]: f"v{v['version']} — {v['name']}" for v in ctx.layout_versions}
            pick = st.selectbox("Aktif senaryo (layout sürümü)", vids, index=vids.index(active),
                                format_func=labels.get, key=f"scenario_{ctx.project.id}_{active}", width=400,
                                help=labels[active])
            scenario_pick = pick if pick != active else None
        run_sim = st.button("Run Simulation", key="top_sim", disabled=not has)
        run_opt = st.button("Optimize", key="top_opt", disabled=not has)
        export = st.button("Export Report", key="top_export", disabled=not has)
        panel_open = _ai_panel_toggle(page)

    if load_demo:
        state.action_load_demo()
        st.rerun()
    if scenario_pick:
        ok, _ = state.guarded("Senaryo değiştirme", services.activate_layout_version, ctx.project.id, scenario_pick)
        if ok:
            st.rerun()
    if run_sim:
        if state.action_run_simulation(ctx.project.id):  # type: ignore[union-attr]
            st.rerun()
    if run_opt:
        if state.action_optimize(ctx.project.id):  # type: ignore[union-attr]
            st.rerun()
    if export:
        if state.generate_report(ctx.project.id, ["HTML", "PDF", "Excel", "PNG"]):  # type: ignore[union-attr]
            st.rerun()
    state.show_notice()

    # ---- orta + sağ panel
    if panel_open:
        main_col, right_col = st.columns([3, 1.1])
    else:
        main_col, right_col = st.container(), None
        agent = st.session_state.get("_agent")
        pending = len(agent.executor.pending_changes()) if agent is not None else 0
        if pending:
            st.warning(f"Onay bekleyen {pending} değişiklik var; görmek için üst çubuktan 'AI paneli'ni açın.")
    with main_col:
        st.header(page)
        views.PAGE_FUNCS[page](ctx)
        views.bottom_panel(ctx, page)
    if right_col is not None:
        with right_col:
            ai_panel.render_panel(ctx)


main()
