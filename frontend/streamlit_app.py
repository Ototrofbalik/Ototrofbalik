"""FactoryFlow AI — Streamlit arayüzü. Çalıştırma (repo kökünden): `streamlit run frontend/streamlit_app.py`."""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

import streamlit as st  # noqa: E402

from backend import services  # noqa: E402
from frontend import actions, ai_panel, state, theme_css, views  # noqa: E402

CHAT_PLACEHOLDER = 'Bir soru sorun: "Bu tesisi analiz et"'


def _ai_slot(page: str) -> str:
    """Panel tercihinin oturum anahtarı; Digital Twin geniş alan istediği için ayrı tutulur."""
    return "_ai_open_twin" if page == "Digital Twin" else "_ai_open"


def _ai_panel_toggle(page: str) -> bool:
    """Asistan panelini aç/kapa. Varsayılan kapalı; tercih oturumda kalır."""
    slot = _ai_slot(page)
    st.session_state.setdefault(slot, False)
    st.session_state["ai_toggle"] = st.session_state[slot]

    def remember() -> None:
        st.session_state[slot] = st.session_state["ai_toggle"]

    return st.toggle("Asistan", key="ai_toggle", on_change=remember,
                     help="Sağdaki asistan panelini aç/kapat. Kapalıyken içerik tüm genişliği kullanır.")


def _nav() -> str:
    with st.container(key="nav", horizontal=True, wrap=False, vertical_alignment="center"):
        st.html('<span class="ff-wordmark">FactoryFlow</span>', width="content")
        return st.radio("Menü", state.PAGES, key="page", horizontal=True, label_visibility="collapsed",
                        width="stretch")


def _chat_bar(ctx: state.Ctx, page: str) -> str | None:
    """Alta sabit tek soru girişi. Gönderilince panel açılır; cevap panelde üretilir."""
    if ctx.project is None:
        placeholder, disabled = "Soru sormak için önce bir proje yükleyin (Demo yükle).", True
    elif ai_panel.load_orchestrator() is None:
        placeholder, disabled = "AI modülü henüz hazır değil; soru gönderilemiyor.", True
    else:
        placeholder, disabled = CHAT_PLACEHOLDER, False
    with st.container(key="chatbar"):   # konteyner içinde: sayfa en alta kaydırılmaz; CSS ile alta sabitlenir
        text = st.chat_input(placeholder, key="ai_chat", disabled=disabled)
    if disabled or not (text or "").strip():
        return None
    st.session_state[_ai_slot(page)] = True
    return text.strip()


def main() -> None:
    st.set_page_config(page_title="FactoryFlow AI", page_icon=":material/factory:", layout="wide")
    theme_css.inject()
    ctx = state.load_ctx()
    page = _nav()
    prompt = _chat_bar(ctx, page)

    # ---- bağlam satırı. Eylemler konteynerin DIŞINDA çalışır; yoksa ilerleme göstergesi ve hata
    # mesajları düğmelerin arasına girer.
    has = ctx.project is not None
    load_demo = False
    scenario_pick: str | None = None
    run_sim = run_opt = False
    with st.container(key="context", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        with st.container(key="context_pick", horizontal=True, vertical_alignment="center", width="content"):
            ids = [p["id"] for p in ctx.projects]
            if ids:
                names = {p["id"]: p["name"] for p in ctx.projects}
                st.selectbox("Proje", ids, format_func=names.get, key="project_id", width=240,
                             label_visibility="collapsed")
            else:
                st.caption("Kayıtlı proje yok.", width="content")
                load_demo = st.button("Demo yükle", key="top_demo")
            if ctx.project and ctx.layout_versions:
                active = ctx.project.layout.id
                vids = [v["id"] for v in ctx.layout_versions]
                labels = {v["id"]: f"v{v['version']} — {v['name']}" for v in ctx.layout_versions}
                pick = st.selectbox("Aktif senaryo (layout sürümü)", vids, index=vids.index(active),
                                    format_func=labels.get, key=f"scenario_{ctx.project.id}_{active}", width=320,
                                    label_visibility="collapsed")
                scenario_pick = pick if pick != active else None
        with st.container(key="context_actions", horizontal=True, vertical_alignment="center", width="content"):
            if page != "Dashboard":      # Dashboard'da birincil çifti kahraman bölüm çizer
                run_sim, run_opt = actions.render_primary_actions(ctx)
            export = st.button("Export Report", key="top_export", type="tertiary", disabled=not has)
            panel_open = _ai_panel_toggle(page)

    if ctx.project and ctx.project.data_label:
        with st.container(key="data_label"):
            st.caption(ctx.project.data_label)

    if load_demo:
        state.action_load_demo()
        st.rerun()
    if scenario_pick:
        ok, _ = state.guarded("Senaryo değiştirme", services.activate_layout_version, ctx.project.id, scenario_pick)
        if ok:
            st.rerun()
    ctx.run_sim = run_sim and page == "Simulation"      # bu sayfada iki düğme de sayfadaki değerlerle çalıştırır
    actions.run_primary_actions(ctx, run_sim and not ctx.run_sim, run_opt)
    if export:
        if state.generate_report(ctx.project.id, ["HTML", "PDF", "Excel", "PNG"]):  # type: ignore[union-attr]
            st.rerun()
    # Bildirimler hep aynı konteynerde: içerik sütunlarının konumu mesaj var/yok diye kaymaz.
    with st.container(key="notices"):
        state.show_notice()
        agent = st.session_state.get("_agent")
        pending = len(agent.executor.pending_changes()) if agent is not None else 0
        if pending and not panel_open:
            st.warning(f"Onay bekleyen {pending} değişiklik var; görmek için 'Asistan' anahtarını açın.")

    # ---- içerik + asistan paneli. Her iki durumda st.columns: ana sütun aynı konumda kalır, panel açılırken
    # (ve asistan yanıt üretirken) eski tam genişlik içeriğin gölgesi üst üste binmez.
    cols = st.columns([3, 1.1] if panel_open else 1)
    main_col, right_col = cols[0], (cols[1] if panel_open else None)
    with main_col:
        if page != "Dashboard":          # Dashboard başlığını kahraman bölüm çizer
            st.header(page)
        views.PAGE_FUNCS[page](ctx)
        views.bottom_panel(ctx, page)
    if right_col is not None:
        with right_col:
            with st.container(key="assistant"):
                ai_panel.render_panel(ctx, prompt)


main()
