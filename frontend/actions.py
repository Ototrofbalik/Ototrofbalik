"""[Master sözleşmesi] Birincil eylem çifti. Dashboard'da kahraman bölüm, diğer sayfalarda bağlam satırı çizer;
aynı sayfada iki kez çizilmez (anahtarlar tekildir). Düğmeler dönüş verir, iş konteynerin DIŞINDA çalışır:
ilerleme ve hata mesajları düğmelerin arasına girmesin."""
from __future__ import annotations

import streamlit as st

from frontend import state


def render_primary_actions(ctx: state.Ctx) -> tuple[bool, bool]:
    """(run_sim, optimize) tıklandı mı. Çağıran yatay bir konteyner içinde çağırır."""
    has = ctx.project is not None
    run_sim = st.button("Run Simulation", key="top_sim", type="primary", disabled=not has, width=200)
    run_opt = st.button("Optimize", key="top_opt", disabled=not has, width=200)
    return run_sim, run_opt


def run_primary_actions(ctx: state.Ctx, run_sim: bool, run_opt: bool) -> None:
    if ctx.project is None:
        return
    if run_sim and state.action_run_simulation(ctx.project.id):
        st.rerun()
    if run_opt and state.action_optimize(ctx.project.id):
        st.rerun()
