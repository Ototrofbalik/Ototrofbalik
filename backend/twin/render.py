"""[Frontend] Digital Twin -> tek dosya HTML oynatıcı. Harici kaynak yok; kullanıcı metni yalnız JSON olarak gömülür."""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from backend import theme
from backend.twin.schema import TwinData

ASSET = Path(__file__).resolve().parent / "assets" / "player.html"
MAX_HTML_BYTES = 15 * 1024 * 1024


def _embed_json(data: TwinData) -> str:
    """JSON'u <script type=application/json> içine güvenle gömer (</script>, <!--, U+2028/2029 kaçışlı)."""
    s = json.dumps(data.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
    return (s.replace("</", "<\\/").replace("<!--", "<\\u0021--")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _tokens() -> dict[str, str]:
    """Oynatıcının kullandığı krom belirteçleri (CSS değişkeni adı -> değer)."""
    names = ("BLUE", "WHITE", "ASH", "CARBON", "GRAPHITE", "PEWTER", "FOG", "CLOUD", "SILVER", "ALERT")
    return {n.lower(): getattr(theme, n) for n in names}


def _css_vars() -> str:
    v = {**_tokens(), "font": theme.FONT, "radius": f"{theme.RADIUS_PX}px", "transition": theme.TRANSITION}
    return ";".join(f"--{k}:{x}" for k, x in v.items())


def _js_theme() -> str:
    """Canvas çizimi için aynı belirteçler; yalnız theme.py sabitleri (kullanıcı verisi yok)."""
    return json.dumps({**_tokens(), "font": theme.FONT, "station": theme.STATION_STATE, "vehicle": theme.VEHICLE},
                      separators=(",", ":"))


def render_twin_html(data: TwinData, title: str) -> str:
    """Tek dosya, bağımsız (CDN/fetch yok) oynatıcı HTML'i üretir."""
    template = ASSET.read_text(encoding="utf-8")
    payload = {"__TWIN_TITLE__": html.escape(title, quote=True), "__TWIN_JSON__": _embed_json(data),
               "__TWIN_CSS_VARS__": _css_vars(), "__TWIN_THEME__": _js_theme()}
    out = re.sub("|".join(payload), lambda m: payload[m.group(0)], template)   # tek geçiş
    if len(out.encode("utf-8")) > MAX_HTML_BYTES:
        raise ValueError("Digital Twin HTML 15 MB sınırını aşıyor; window_s ile pencereyi daraltın.")
    return out
