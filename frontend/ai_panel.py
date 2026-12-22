"""[Frontend] Sağ panel: Gemini AI asistanı, araç geçmişi, önerilen eylemler, bekleyen onaylar, bağlantı durumu.

AI modülü (backend.agent.orchestrator) yoksa dürüstçe "henüz hazır değil" gösterilir; sahte yanıt üretilmez.
"""
from __future__ import annotations

import importlib
from typing import Any

import streamlit as st

from backend import services
from backend.config import get_settings
from frontend import labels, state


def load_orchestrator() -> Any | None:
    """backend.agent.orchestrator modülünü yükler; yoksa None."""
    try:
        return importlib.import_module("backend.agent.orchestrator")
    except ImportError:
        return None


def get_agent() -> Any | None:
    """Oturum boyunca TEK FactoryFlowAgent (bekleyen onaylar executor'da bellekte tutulur)."""
    mod = load_orchestrator()
    if mod is None:
        return None
    agent = st.session_state.get("_agent")
    if agent is None:
        from backend.agent.gemini_client import GeminiClient

        try:
            client = GeminiClient()
        except Exception:  # noqa: BLE001 - anahtar yok/SDK hatası: agent çevrimdışı modda çalışır
            client = None
        agent = mod.FactoryFlowAgent(client=client)
        st.session_state["_agent"] = agent
    return agent


def ask_agent(text: str, project_id: str | None) -> tuple[Any | None, str | None]:
    """(AgentReply, hata). Hata Türkçe mesajdır."""
    agent = get_agent()
    if agent is None:
        return None, "AI modülü bulunamadı (backend.agent.orchestrator)."
    try:
        return agent.handle(text, project_id), None
    except Exception as exc:  # noqa: BLE001
        return None, f"AI isteği başarısız: {state.explain_error(exc)}"


def gemini_status_text() -> tuple[str, str]:
    """(durum, açıklama) — .env ayarlarından; gerçek bağlantı doğrulaması yapılmadıysa söylenir."""
    agent = st.session_state.get("_agent")
    if agent is not None and agent.client is not None and agent.client.status.value != "Connected":
        return agent.client.status.value, "Gemini kullanılamıyor; çevrimdışı analiz çalışır."
    s = get_settings()
    if not s.gemini_enabled:
        return "Disabled", "Gemini .env ile kapatılmış."
    if not s.gemini_configured:
        return "API Key Missing", "GEMINI_API_KEY tanımlı değil; mühendislik arayüzü ve çevrimdışı analiz çalışır."
    return "Yapılandırıldı", "Anahtar tanımlı; ilk başarılı çağrıya kadar bağlantı doğrulanmış sayılmaz."


def _render_reply(reply: Any) -> str:
    text = getattr(reply, "text", None)
    return text if isinstance(text, str) else str(reply)


def offline_analysis(project_id: str) -> None:
    """Deterministik 'Bu tesisi analiz et' (backend.pipeline) — Gemini gerektirmez."""
    from backend.pipeline import analyze_facility

    project = services.get_project(project_id)
    notes: list[str] = []
    try:
        res = analyze_facility(project, optimize=True)
    except NotImplementedError:
        notes.append("Optimizasyon motoru henüz uygulanmadı; analiz optimizasyon olmadan yapıldı.")
        try:
            res = analyze_facility(project, optimize=False)
        except Exception as exc:  # noqa: BLE001
            st.session_state.setdefault("chat", []).append(("assistant", f"Analiz başarısız: {state.explain_error(exc)}"))
            return
    except Exception as exc:  # noqa: BLE001
        st.session_state.setdefault("chat", []).append(("assistant", f"Analiz başarısız: {state.explain_error(exc)}"))
        return
    lines = [f"- {'OK' if s.ok else 'HATA'} {s.step}: {s.detail}" for s in res.steps]
    if res.bottlenecks.get("findings"):
        lines += [f"- {f}" for f in res.bottlenecks["findings"]]
    st.session_state.setdefault("chat", []).append(
        ("assistant", "Çevrimdışı analiz (hesaplanmış sonuçlar):\n" + "\n".join(lines + notes)))


def _answer(chat: list[tuple[str, str]], prompt: str, project_id: str) -> None:
    """Sohbet çubuğundan gelen soruyu yanıtlar; cevap (veya hata) sohbet geçmişine eklenir."""
    reply, err = ask_agent(prompt, project_id)
    if err:
        chat.append(("assistant", f"Hata: {err}"))
        return
    chat.append(("assistant", _render_reply(reply)))
    if getattr(reply, "pending_changes", None):
        st.session_state["pending_changes"] = True


def close_panel() -> None:
    """Dar ekrandaki 'Kapat': üst satırdaki 'Asistan' anahtarıyla aynı oturum tercihini değiştirir."""
    twin = st.session_state.get("page") == "Digital Twin"
    st.session_state["_ai_open_twin" if twin else "_ai_open"] = False


def render_panel(ctx: state.Ctx, prompt: str | None = None) -> None:
    pid = ctx.project.id if ctx.project else None
    st.subheader("AI Asistanı")
    if st.button("Kapat", key="assistant_close", type="tertiary"):
        close_panel()
        st.rerun()
    status, detail = gemini_status_text()
    mod = load_orchestrator()
    st.caption(f"Gemini: **{status}** — {detail}")
    if mod is None:
        st.info("AI modülü henüz hazır değil. Çevrimdışı analiz kullanılabilir.")

    chat: list[tuple[str, str]] = st.session_state.setdefault("chat", [])
    if prompt and pid:
        chat.append(("user", prompt))
    box = st.container(height=260, autoscroll=True)
    with box:
        if not chat:
            st.caption("Henüz mesaj yok. Sorunuzu alttaki çubuğa yazın.")
        for role, text in chat[-20:]:
            with st.chat_message(role, avatar=":material/person:" if role == "user" else ":material/smart_toy:"):
                st.markdown(text)
        if prompt and pid:
            with st.spinner("Asistan çalışıyor..."):
                _answer(chat, prompt, pid)
            st.rerun()

    if pid and st.button("Tesisi analiz et (çevrimdışı)", key="ai_offline"):
        chat.append(("user", "Bu tesisi analiz et"))
        with st.spinner("Analiz çalışıyor..."):
            offline_analysis(pid)
        st.rerun()

    with st.expander("Önerilen eylemler", expanded=True):
        if ctx.project is None:
            st.caption("Önce bir proje yükleyin.")
        else:
            shown = False
            if ctx.sim is None and st.button("Simülasyon çalıştır", key="sugg_sim"):
                state.action_run_simulation(ctx.project.id)
                st.rerun()
            if ctx.sim is None:
                shown = True
            if ctx.opt is None and st.button("Optimize et", key="sugg_opt"):
                state.action_optimize(ctx.project.id)
                st.rerun()
            if ctx.opt is None:
                shown = True
            if not shown:
                st.caption("Bekleyen öneri yok: simülasyon ve optimizasyon sonuçları mevcut.")

    with st.expander("Bekleyen onaylar", expanded=bool(st.session_state.get("pending_changes"))):
        agent = st.session_state.get("_agent")
        pend = agent.executor.pending_changes() if agent is not None else []
        if not pend:
            st.caption("Onay bekleyen değişiklik yok.")
        for p in pend:
            st.write(f"**{p.tool}** — {p.description}")
            c1, c2 = st.columns(2)
            if c1.button("Onayla", key=f"appr_{p.id}"):
                r = agent.approve_change(p.id)
                chat.append(("assistant", f"Onay sonucu: {r.status.value}" + (f" — {r.error}" if r.error else "")))
                st.rerun()
            if c2.button("Reddet", key=f"rej_{p.id}"):
                r = agent.reject_change(p.id)
                chat.append(("assistant", f"Değişiklik reddedildi: {r.status.value}"))
                st.rerun()

    with st.expander("Araç çalıştırma geçmişi", expanded=False):
        if pid is None:
            st.caption("Proje yok.")
        else:
            try:
                tasks = services.list_agent_tasks(pid)[-5:]
                rows = []
                for t in tasks:
                    for c in services.get_agent_task(t["id"])["tool_calls"]:
                        rows.append({"görev": t["id"][:8], "araç": c.get("tool"), "durum": labels.TOOL_STATUS.get(c.get("status"), c.get("status")),
                                     "süre (ms)": c.get("duration_ms"), "özet": c.get("output_summary", "")})
                if rows:
                    st.dataframe(rows, hide_index=True)
                else:
                    st.caption("Kayıtlı araç çağrısı yok.")
            except Exception as exc:  # noqa: BLE001
                st.caption(f"Geçmiş okunamadı: {state.explain_error(exc)}")
