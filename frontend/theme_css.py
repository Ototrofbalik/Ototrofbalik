"""[Frontend] Tek global CSS. Renk/yazı/yarıçap/geçiş backend.theme belirteçlerinden gelir (docs/design_system.md).

Yalnız kararlı seçiciler kullanılır ([data-testid], .st-key-<key>, data-baseweb); hash'li sınıf adı yok.
"""
from __future__ import annotations

import streamlit as st

from backend import theme as t

NAV_HEIGHT_PX = 56
CHAT_SPACE_PX = 104      # içerik, alta sabit sohbet çubuğunun arkasında kalmasın
CHAT_BAR_PX = 72


def _alpha(hex_color: str, alpha: float) -> str:
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r}, {g}, {b}, {alpha})"


def global_css() -> str:
    button = '[data-testid^="stBaseButton-"]'
    fade = f"color {t.TRANSITION}, background-color {t.TRANSITION}, border-color {t.TRANSITION}"
    return f"""<style>
/* ---- çerçeve ---- */
[data-testid="stMainBlockContainer"] {{max-width: 100%; padding: 0 1.5rem {CHAT_SPACE_PX}px 1.5rem;}}
[data-testid="stHeader"] {{background: transparent; pointer-events: none; height: {NAV_HEIGHT_PX}px;}}
[data-testid="stHeader"] button, [data-testid="stHeader"] [data-testid="stStatusWidget"] {{pointer-events: auto;}}
/* yalnız stil taşıyan boş blok yer kaplamasın */
[data-testid="stElementContainer"]:has(> [data-testid="stHtml"] > style:only-child) {{display: none;}}

/* ---- üst menü ---- */
[data-testid="stLayoutWrapper"]:has(> .st-key-nav) {{position: sticky; top: 0; z-index: 999;
  margin: 0 -1.5rem; width: calc(100% + 3rem) !important; max-width: none;
  background: {_alpha(t.WHITE, 0.75)}; -webkit-backdrop-filter: blur(12px); backdrop-filter: blur(12px);}}
.st-key-nav {{min-height: {NAV_HEIGHT_PX}px; padding: 0 3.5rem 0 1.5rem; gap: 1rem; flex-wrap: nowrap; overflow: clip;}}
.ff-wordmark {{font-family: {t.FONT_DISPLAY}; font-size: 17px; font-weight: 500; color: {t.CARBON}; white-space: nowrap;}}
.st-key-nav [data-testid="stElementContainer"]:has(.ff-wordmark) {{flex: 0 0 auto; width: auto;}}
.st-key-nav .st-key-page {{flex: 1 1 0; min-width: 0; width: auto;}}
.st-key-page [data-testid="stRadio"], .st-key-page [data-testid="stRadio"] > div {{width: 100%; min-width: 0;}}
.st-key-page [role="radiogroup"] {{flex-wrap: nowrap; overflow-x: auto; gap: 0; scrollbar-width: none;
  padding: 4px; max-width: 100%;}}
.st-key-page [role="radiogroup"] label {{position: relative; flex: 0 0 auto; margin: 0; padding: 0 10px; min-height: 32px;
  display: flex; align-items: center; justify-content: center; border-radius: {t.RADIUS_PX}px; cursor: pointer;
  background: transparent; transition: color {t.TRANSITION};}}
/* radyo dairesi gizlenir; input klavye için DOM'da kalır */
.st-key-page [data-testid="stWidgetLabel"] {{display: none;}}
.st-key-page [role="radiogroup"] > div {{flex: 0 0 auto;}}
.st-key-page [data-testid="stRadioOption"] > div {{margin: 0; padding: 0;}}
.st-key-page [data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"]) {{display: none;}}
.st-key-page [role="radiogroup"] label p {{font-size: 14px; font-weight: 500; color: {t.CARBON}; white-space: nowrap;
  transition: color {t.TRANSITION};}}
.st-key-page [role="radiogroup"] label:hover p {{color: {t.BLUE};}}
.st-key-page [role="radiogroup"] label:has(input:checked) {{background: {t.ASH};}}
.st-key-page [role="radiogroup"] label:has(input:checked) p {{color: {t.CARBON};}}
.st-key-page [data-testid="stRadioOption"][data-focus-visible] {{outline: 2px solid {t.BLUE}; outline-offset: -2px;}}

/* ---- bağlam satırı ve veri etiketi ---- */
.st-key-context {{padding-top: .5rem;}}
.st-key-context [data-baseweb="select"] > div {{background: transparent; border-color: transparent;}}
.st-key-context [data-baseweb="select"] > div:hover {{background: {t.ASH};}}
.st-key-context [data-baseweb="select"]:focus-within > div {{outline: 2px solid {t.BLUE};}}
.st-key-data_label [data-testid="stCaptionContainer"] {{opacity: 1;}}
[data-testid="stLayoutWrapper"]:has(> .st-key-notices:empty) {{display: none;}}
.st-key-data_label p {{color: {t.PEWTER}; font-size: 14px;}}

/* ---- düğmeler ---- */
{button} {{min-height: 40px; border-radius: {t.RADIUS_PX}px; border: 1px solid transparent; box-shadow: none;
  font-weight: 500; transition: {fade};}}
{button} p {{font-size: 14px; font-weight: 500;}}
{button}:focus-visible {{outline: 2px solid {t.BLUE}; outline-offset: 2px; box-shadow: none;}}
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] {{
  background: {t.BLUE}; color: {t.WHITE};}}
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseButton-primaryFormSubmit"]:hover {{
  background: color-mix(in srgb, {t.BLUE} 88%, {t.CARBON}); color: {t.WHITE}; border-color: transparent;}}
[data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-secondaryFormSubmit"] {{
  background: {t.ASH}; color: {t.GRAPHITE};}}
[data-testid="stBaseButton-secondary"]:hover, [data-testid="stBaseButton-secondaryFormSubmit"]:hover {{
  background: {t.CLOUD}; color: {t.CARBON}; border-color: transparent;}}
[data-testid="stBaseButton-tertiary"] {{padding: 0; color: {t.PEWTER}; background: transparent;}}
[data-testid="stBaseButton-tertiary"] p {{font-weight: 400;}}
[data-testid="stBaseButton-tertiary"]:hover {{color: {t.CARBON}; text-decoration: underline;}}
{button}:disabled, {button}:disabled:hover {{color: {t.FOG}; background: {t.ASH}; text-decoration: none;}}
[data-testid="stBaseButton-tertiary"]:disabled, [data-testid="stBaseButton-tertiary"]:disabled:hover {{
  background: transparent;}}

/* ---- giriş alanları ---- */
[data-testid="stTextInputRootElement"], [data-testid="stNumberInputContainer"], [data-testid="stTextAreaRootElement"],
[data-baseweb="select"] > div {{background: {t.ASH}; border-color: transparent; border-radius: {t.RADIUS_PX}px;
  box-shadow: none; transition: {fade};}}
[data-testid="stTextInputRootElement"]:focus-within, [data-testid="stNumberInputContainer"]:focus-within,
[data-testid="stTextAreaRootElement"]:focus-within {{border-color: {t.BLUE};}}
[data-testid="stMultiSelect"] [data-tag] {{background: {t.CLOUD} !important; color: {t.CARBON} !important;}}
[data-testid="stMultiSelect"] [data-tag] * {{color: {t.CARBON} !important; fill: {t.CARBON};}}
input::placeholder, textarea::placeholder {{color: {t.FOG};}}

[data-testid="stForm"] {{border: none; padding: 0;}}
[data-testid="stChatMessage"] {{padding: 0; gap: .5rem; background: transparent;}}
[data-testid="stMarkdownContainer"] strong {{font-weight: 500;}}
[data-testid="stMarkdownContainer"] code {{color: {t.GRAPHITE}; background: {t.ASH};}}
.st-key-assistant_close {{display: none;}}

/* ---- sekme, açılır bölüm, uyarı, ölçüm, tablo ---- */
[data-baseweb="tab"] p {{font-weight: 500;}}
[data-testid="stExpander"] details {{border: none; border-top: 1px solid {t.CLOUD}; border-radius: 0; box-shadow: none;}}
[data-testid="stExpander"] summary {{padding-left: 0; padding-right: 0;}}
[data-testid="stExpanderDetails"] {{padding-left: 0; padding-right: 0;}}
[data-testid="stAlertContainer"] {{background: {t.ASH}; color: {t.GRAPHITE}; border: none;
  border-radius: {t.RADIUS_PX}px; box-shadow: none;}}
[data-testid="stAlertContainer"] p, [data-testid="stAlertContainer"] li {{color: {t.GRAPHITE};}}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) {{background: transparent;
  border-left: 2px solid {t.ALERT}; border-radius: 0;}}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) p {{color: {t.ALERT};}}
[data-testid="stMetric"] {{background: transparent; border: none; box-shadow: none; padding: 0;}}
[data-testid="stDataFrame"], [data-testid="stTable"] {{box-shadow: none;}}
/* senaryo tablosu: dar ekranda sözcük sözcük kırılmasın, tablo yatay kaysın */
.st-key-sc_table td:nth-child(1) {{min-width: 170px;}}
.st-key-sc_table td:nth-child(3) {{min-width: 170px;}}
.st-key-cost_table td:nth-child(1), .st-key-cost_table td:nth-child(5) {{min-width: 170px;}}
.st-key-cost_table td:nth-child(7) {{min-width: 110px;}}

/* ---- asistan paneli: geniş ekranda görünür kalır, dar ekranda içeriğin üstüne gelir ---- */
[data-testid="stColumn"]:has(.st-key-assistant) {{position: sticky; top: {NAV_HEIGHT_PX}px; align-self: flex-start;
  max-height: calc(100vh - {NAV_HEIGHT_PX}px - 110px); overflow-y: auto;}}
@media (max-width: 640px) {{
  /* dar ekran: panel, sohbet çubuğunun üstünde alt sayfa olarak açılır; cevap kaydırma konumundan bağımsız görünür */
  [data-testid="stColumn"]:has(.st-key-assistant) {{position: fixed; top: auto; left: 0; right: 0; bottom: {CHAT_BAR_PX}px;
    z-index: 997; max-height: 50vh; width: 100%; padding: .5rem 1rem; background: {t.WHITE};
    border-top: 1px solid {t.SILVER};}}
  .st-key-assistant_close {{display: block;}}
  [data-testid="stMain"]:has(.st-key-assistant) [data-testid="stMainBlockContainer"] {{
    padding-bottom: calc(50vh + {CHAT_SPACE_PX}px);}}
  [data-testid="stMainBlockContainer"] {{padding-left: 1rem; padding-right: 1rem;}}
  .st-key-chatbar {{padding-left: 1rem; padding-right: 1rem;}}
  [data-testid="stLayoutWrapper"]:has(> .st-key-nav) {{margin: 0 -1rem; width: calc(100% + 2rem) !important;}}
  .st-key-nav {{padding-left: 1rem; gap: .75rem;}}
  /* saatlik ısı haritaları: hücreler yazıdan dar kalır, değerler üst üste biner; renk ölçeği ve dokununca çıkan değer yeter */
  [class*="st-key-sim_hm"] g.heatmap-label, [class*="st-key-cmp_hm"] g.heatmap-label {{display: none;}}
}}

/* ---- alta sabit sohbet çubuğu ----
   Girdi bir konteyner içinde çizilip CSS ile sabitlenir: üst düzey st.chat_input, Streamlit'in "alta kaydır"
   görünümünü açıyor ve sayfalar en alttan başlıyordu. */
[data-testid="stLayoutWrapper"]:has(> .st-key-chatbar) {{position: fixed; left: 0; right: 0; bottom: 0; z-index: 998;
  width: 100%; background: {t.WHITE};}}
.st-key-chatbar {{padding: .5rem 1.5rem 1rem 1.5rem;}}
[data-testid="stChatInput"] > div {{background: {t.ASH}; border-color: transparent; border-radius: {t.RADIUS_PX}px;}}
[data-testid="stChatInput"] > div:focus-within {{border-color: {t.BLUE};}}

@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{transition: none !important; scroll-behavior: auto !important;}}
}}
</style>"""


def inject() -> None:
    st.html(global_css())
