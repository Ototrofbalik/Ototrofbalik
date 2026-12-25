# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

FactoryFlow AI, fabrika yerleşimini tasarlar, malzeme akışını SimPy ile simüle eder, yerleşimi optimize eder, rapor üretir ve Gemini
asistanıyla yönetilir. Arayüz Streamlit, API FastAPI, kayıt SQLite. Arayüz metni, belgeler ve kod açıklamaları Türkçe; kod adları ve
commit iletileri İngilizcedir (`feat(ui): ...`).

## Komutlar

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
streamlit run frontend/streamlit_app.py                      # arayüz
uvicorn backend.main:app --reload                            # API (/docs)
ruff check .
python -m pytest tests/test_simulation.py                    # tek dosya
python -m pytest tests/test_simulation.py -k warmup          # tek test
ls tests/test_*.py tests/qa/test_*.py tests/manual/test_*.py | xargs -n1 -P4 python -m pytest    # hepsi, 4 süreçte ~10 dk
```

- `pyproject.toml` zaten `-q` verir; bir `-q` daha eklenince pytest özet satırını yazmaz.
- Uygulamayı kullanıcının veritabanına dokunmadan denemek: `DATABASE_URL=sqlite:////tmp/deneme.db streamlit run ...`
- Rapor üretimi, grafikler için Chrome veya Edge gibi Chromium tabanlı bir tarayıcı ister (kaleido); yoksa hata verir.

## Mimari

- **`backend/services.py` ortak kapıdır.** Arayüz, API ve asistan araçları koşu ve kaydı onun üzerinden yapar. Domain modülleri (`layout`,
  `routing`, `simulation`, `analytics`, `optimization`, `reporting`, `twin`) saf fonksiyonlardır: yalnız `backend/schemas` tipleriyle
  konuşur, veritabanı ve HTTP bilmez. Arayüz, kayıt gerektirmeyenleri (doğrulama, figür, karşılaştırma) doğrudan da çağırır.
- **Bir koşunun yolu:** `derive_flow_edges` → `compute_routes` → `run_simulation` → `analyze_bottlenecks` / `compare_results`. Spaghetti
  çizimi ve simülasyon aynı `RouteSet`'i kullanır. `optimize_layout` yalnız `validate_layout`'tan geçen yerleşimleri önerir.
  `simulation/experiments.py` operatör, makine ve yerleşim senaryolarını tekrarlı koşar.
- **Raporun bütün sayıları** `reporting/builder.py::build_report_context` içinde sonuç nesnelerinden okunur; `reporting/exporters.py` yalnız
  biçimlendirir. Digital Twin, simülasyonun olay logunu yeniden oynatır (`twin/build.py`, `twin/assets/player.html`).
- **Yerleşimler sürümlenir:** her değişiklik yeni sürümdür, sonuçlar `layout_id`'ye bağlıdır. Maliyetler (`Project.cost`) ve arıza değerleri
  (`Project.sim_config.failures`) projede durur ve yeni sürüm açmaz.
- **Sonuçlar JSON olarak saklanır ve göç (migration) yoktur.** Şemalar bilinmeyen alanı reddeder. Bu yüzden yeni alanın varsayılanı olmalı,
  var olan alan silinmemeli ve adı değişmemelidir; yoksa eski kayıtlar açılmaz. Yeni tablo kendiliğinden oluşur, var olan tabloya eklenen
  sütun ise eski veritabanında oluşmaz ve proje listesi hata verir. Yeni alan bu yüzden var olan bir JSON sütununa konur.
- **Arayüz:** `streamlit_app.py` her çalışmada `state.load_ctx()` ile ortak durumu okur, sonra `views.PAGE_FUNCS[sayfa](ctx)` çizer.
- **Asistan:** Gemini hesap yapmaz, `agent/tool_registry.py` araçlarını çağırır. Kalıcı değişiklik yapan araç `Proposal` döner ve kullanıcı
  onaylamadan kaydedilmez. Anahtar yoksa `agent/offline.py` aynı analizi Gemini'siz yapar. Testler `tests/fakes/` kullanır.

## Bozulmaması gereken kurallar

- Sahte KPI, uydurma sonuç ve çalışmayan düğme olmaz. `tests/qa/test_fake_kpi_hunt.py` ve `test_frontend_buttons.py` kodu bunun için tarar:
  seed'siz rastgelelik, KPI'ya yazılmış sabit sayı, arayüzde KPI hesabı ve iş yapmayan düğme testi düşürür. Düğme doğrudan `if` içinde
  ya da düz bir değişkende olmalıdır.
- Girilmeyen değer 0 değildir: "girilmedi", "—" veya "modellenmedi" yazılır. Eksik değer tahminle doldurulmaz; örnek yalnız gri yer tutucuda
  durur ("ör. 40").
- Yeni bir girdi eklenince, onu girmeyen projenin sonuçları eskisiyle birebir aynı kalır. Simülasyona eklenen rastgelelik bu yüzden kendi
  seed akışını alır (`simulation/engine.py`, `SeedSequence`); var olan akıştan fazladan sayı çekilmez.
- Senaryolar mevcut durumla aynı seed'lerle koşar ve fark eşleştirilmiş %95 aralıkla verilir. Aralık sıfırı içeriyorsa "belirsiz" yazılır.
  Tek koşudan gelen farkın yanında bunun şansa bağlı olduğu söylenir.
- Modeli farklı iki koşunun farkına iyi veya kötü denmez (`ScenarioComparison.comparable`, `mismatch`). Girdisi değişmiş eski sonuç uyarıyla
  gösterilir (`machine_failures.outdated`, `experiments.layouts_outdated`).
- Modellenmeyenler listesi (`not_modelled`) ve demodaki "ÖRNEK / VARSAYIMSAL VERİ" etiketi kaldırılmaz.
- Tesis verisi Gemini'ye yalnız `EXTERNAL_DATA_CONSENT=true` iken gider. Model adı koda yazılmaz, ücretli modele kendiliğinden geçilmez.

## Arayüz

- Tasarım kuralları `docs/design_system.md`, renkler yalnız `backend/theme.py`. Ekranda tek mavi birincil düğme vardır; kırmızı yalnız
  darboğaz, geçersiz yerleşim, tutarsızlık ve kötüleşme içindir.
- Sayfa ve üst düğme adları İngilizce kalır (Dashboard … Settings, Run Simulation, Optimize, Export Report).
- `st.form` içindeki değer formun dışındaki düğmeye ulaşmaz. Simulation sayfası bu yüzden form kullanmaz.
- Boşaltılabilen sayı alanının başlangıç değeri `st.session_state`'e yazılır ve `value=None` verilir (`views._failure_input`, `views._cost_form`).
  Değer `value=` ile verilirse kullanıcı sildiğinde geri gelir.

## Belgeler

- Simülasyon modeli, KPI tanımları, darboğaz puanı: `docs/simulation_methodology.md`
- Makine arızaları: `docs/machine_breakdowns.md` · Maliyet ve geri ödeme: `docs/scenario_costs.md` · Digital Twin: `docs/twin_spec.md`
- Veri sözleşmeleri: `docs/data_model.md` · Modül sınırları ve `.claude/agents/` rolleri: `ARCHITECTURE.md`
- Yapılanların sırası `TASKS.md`, sayıların nasıl doğrulandığı `QA_REPORT.md`. Biten her özellik ikisine de eklenir.
