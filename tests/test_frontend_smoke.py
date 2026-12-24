"""Streamlit AppTest smoke: tüm sayfalar hatasız yüklenir; düğmeler gerçek servislere bağlıdır."""
from __future__ import annotations

from pathlib import Path

import pytest
import streamlit.components.v1 as components
from streamlit.testing.v1 import AppTest

from backend import services
from backend.analytics.kpi_labels import KPI_LABELS
from backend.database.session import configure_database
from frontend import state as fstate
from frontend.state import PAGES

APP = str(Path(__file__).resolve().parent.parent / "frontend" / "streamlit_app.py")


@pytest.fixture()
def app(tmp_path, monkeypatch):
    configure_database("sqlite:///:memory:")
    monkeypatch.setattr(fstate, "REPORT_DIR", tmp_path / "reports")
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    return at


def _btn(at, key):
    return next(b for b in at.button if b.key == key)


def _go(at, page):
    at.radio(key="page").set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]


def _open_panel(at):
    at.toggle(key="ai_toggle").set_value(True).run()
    assert not at.exception and _ai_panel_visible(at)


def _ai_panel_visible(at) -> bool:
    return any(s.value == "AI Asistanı" for s in at.subheader)


def _demo(at):
    _btn(at, "top_demo").click().run()
    assert not at.exception


def _top(at, key):
    """Üst birincil çift Dashboard'da kahraman bölüme aittir; kabuk davranışı başka sayfadan sınanır."""
    if at.radio(key="page").value == "Dashboard":
        _go(at, "Simulation")
    _btn(at, key).click().run()


def test_empty_state_loads_without_exception(app):
    assert not app.exception
    assert any(b.key == "top_demo" for b in app.button)
    chat = app.chat_input(key="ai_chat")
    assert chat.disabled and "proje" in chat.placeholder


def test_all_pages_load_with_demo(app):
    _btn(app, "top_demo").click().run()
    assert not app.exception
    assert app.session_state["project_id"] == "demo-project"
    for page in PAGES:
        _go(app, page)
    _open_panel(app)                      # panel açıkken de tüm sayfalar
    for page in PAGES:
        _go(app, page)


def test_run_simulation_and_report_buttons(app):
    _btn(app, "top_demo").click().run()
    _top(app, "top_sim")
    assert not app.exception and not app.error
    assert any("Simülasyon tamamlandı" in s.value for s in app.success)
    _btn(app, "top_export").click().run()
    assert not app.exception and not app.error
    assert any("rapor dosyası üretildi" in s.value for s in app.success)


def test_optimize_error_is_visible_not_hidden(app):
    _btn(app, "top_demo").click().run()
    _go(app, "Optimization")
    assert any(b.key == "top_opt" for b in app.button)
    _top(app, "top_opt")
    assert not app.exception
    # Optimizasyon motoru stub ise açık hata; uygulanmışsa başarı mesajı — sahte sonuç yok.
    assert app.error or any("Optimizasyon tamamlandı" in s.value for s in app.success)


def test_layout_designer_edit_and_validation(app):
    _btn(app, "top_demo").click().run()
    _go(app, "Layout Designer")
    assert not app.exception
    # raw istasyonunu qc ile çakışacak yere taşı -> doğrulama hatası görünür
    app.selectbox(key="mv_sid").set_value("raw").run()
    app.number_input(key="mv_x_raw").set_value(12.0).run()
    app.number_input(key="mv_y_raw").set_value(14.0).run()
    _btn(app, "mv_apply").click().run()
    assert not app.exception
    assert any("GEÇERSİZ" in e.value for e in app.error)


def test_digital_twin_page_with_and_without_sim(app):
    _btn(app, "top_demo").click().run()
    _go(app, "Digital Twin")
    assert not app.exception
    assert app.info  # simülasyon yok -> yönlendirme
    _top(app, "top_sim")
    _go(app, "Digital Twin")
    # veri modülü yoksa dürüst hata, varsa sayfa çökmeden render edilir
    assert not app.exception


# --------------------------------------------------------------------------- görsel/kullanım regresyonları
def test_ai_panel_toggle_persists_and_defaults(app):
    _demo(app)
    assert app.toggle(key="ai_toggle").value is False and not _ai_panel_visible(app)   # varsayılan kapalı
    _open_panel(app)
    _go(app, "Reports")                       # tercih sayfa değişince korunur
    assert app.toggle(key="ai_toggle").value is True and _ai_panel_visible(app)
    app.toggle(key="ai_toggle").set_value(False).run()
    _go(app, "Settings")
    assert not _ai_panel_visible(app)
    _open_panel(app)
    _go(app, "Digital Twin")                  # Digital Twin: varsayılan kapalı, ayrı tercih
    assert app.toggle(key="ai_toggle").value is False and not _ai_panel_visible(app)
    _open_panel(app)
    _go(app, "Dashboard")
    assert _ai_panel_visible(app)
    _go(app, "Digital Twin")
    assert _ai_panel_visible(app)


def test_dashboard_shell_does_not_draw_primary_pair_or_title(app, monkeypatch):
    from frontend import views

    _demo(app)
    monkeypatch.setitem(views.PAGE_FUNCS, "Dashboard", lambda ctx: None)   # yalnız kabuk kalsın
    app.run()
    keys = [b.key for b in app.button]
    assert "top_sim" not in keys and "top_opt" not in keys and "top_export" in keys
    assert not app.header
    _go(app, "Simulation")
    keys = [b.key for b in app.button]
    assert keys.count("top_sim") == 1 and keys.count("top_opt") == 1
    assert [h.value for h in app.header] == ["Simulation"]


def test_data_label_is_shown_on_every_page(app):
    _demo(app)
    label = services.get_project("demo-project").data_label
    assert label
    for page in PAGES:
        _go(app, page)
        assert any(c.value == label for c in app.caption), page


def test_question_opens_assistant_panel(app, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    _demo(app)
    assert not _ai_panel_visible(app)
    app.chat_input(key="ai_chat").set_value("Bu tesisi analiz et").run()
    assert not app.exception
    assert app.toggle(key="ai_toggle").value is True and _ai_panel_visible(app)
    chat = app.session_state["chat"]
    assert chat[0] == ("user", "Bu tesisi analiz et") and len(chat) == 2 and chat[1][0] == "assistant"
    assert len(app.chat_message) == 2                 # cevap panelde görünür
    app.run()
    assert len(app.session_state["chat"]) == 2        # yeniden çalıştırma soruyu tekrar göndermez


def test_tables_show_no_raw_internal_names(app):
    _btn(app, "top_demo").click().run()
    _top(app, "top_sim")
    _top(app, "top_opt")
    raw = set(KPI_LABELS) | {"station_id", "utilization", "vehicle", "busy_s", "empty_travel_m", "is_demo",
                             "data_label", "entity_id", "distance_m", "queue_len", "moved_station_ids"}
    raw_values = {"operator", "forklift", "agv", "raw", "drill", "asm", "entity_created"}
    tables = 0
    _open_panel(app)
    for page in PAGES:
        _go(app, page)
        for df in app.dataframe:
            frame = df.value
            tables += 1
            assert not raw & set(frame.columns), (page, list(frame.columns))
            for col in frame.columns:
                if col == "Kod":              # istasyon kodu adın yanında bilerek gösterilir
                    continue
                cells = {v for v in frame[col] if isinstance(v, str)}
                assert not (raw | raw_values) & cells, (page, col, cells)
    assert tables > 20


def test_simulation_page_keeps_not_modelled_info(app):
    _btn(app, "top_demo").click().run()
    _top(app, "top_sim")
    _go(app, "Simulation")
    text = "\n".join(i.value for i in app.info)
    for item in ("arıza", "trafik çakışması", "vardiya", "FIFO", "Temin süresi", "Boş seyir modellendi"):
        assert item in text
    missing = next(line for line in text.splitlines() if "Modellenmeyenler" in line)
    assert "boş seyir" not in missing                  # boş seyir artık modelleniyor
    assert "empty_travel_m" not in text


def test_digital_twin_iframe_is_scrollable(app, monkeypatch):
    calls = []
    real = components.html

    def spy(body, **kwargs):
        calls.append(kwargs)
        return real(body, **kwargs)

    monkeypatch.setattr(components, "html", spy)
    _btn(app, "top_demo").click().run()
    _top(app, "top_sim")
    _go(app, "Digital Twin")
    assert calls[-1] == {"height": 900, "scrolling": True}
    assert app.get("iframe")[0].proto.scrolling is True
