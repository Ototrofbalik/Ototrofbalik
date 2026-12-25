# QA_REPORT — FactoryFlow AI (commit 9c75f6a)

Bağımsız doğrulama; üretim koduna dokunulmadı. Testler: `tests/test_end_to_end.py`, `tests/qa/*`.
Bilinen kusurlar `xfail(strict=True, raises=...)` ile kodlandı: düzeltilince test "XPASS" ile kırmızı olur ve işaret kaldırılmalıdır.

## Çalıştırma
```
PYTHONPATH=. /home/user/Ototrofbalik/.venv/bin/python -m pytest tests -q -p no:cacheprovider --show-capture=no -rxX
```
Gerçek sonuç (tam paket, dev testleri + QA, ~6 dk): 282 test; hepsi geçti, 10 xfail (aşağıdaki F-01..F-06), 0 hata. `ruff check tests/test_end_to_end.py tests/qa` temiz.
Ek: `uvicorn backend.main:app` ve `streamlit run frontend/streamlit_app.py --server.headless true` anahtarsız başlatıldı; `/health` => `{"status":"ok"}`, `/_stcore/health` => `ok`.

## Kontrol listesi
| # | Kontrol | Sonuç | Kanıt (test / çıktı) |
|---|---|---|---|
| 1 | Uçtan uca (pipeline, FakeGemini zinciri, offline) | PASS (+F-01) | `analyze_facility(demo)` 7 adım ok, 15 sn. FakeGemini ile 6 generate / 11 tool: validate, flow, spaghetti, sim, bottleneck, optimize(apply_best), compare, savings, report html+pdf, excel; hepsi gerçek çalıştı (`test_chain_*`); sayılar bağımsız pipeline ile eşleşti; dosyalar var (PDF `%PDF-`, xlsx zip). Offline (`client=None` ve anahtarsız GeminiClient): metin D_total=1540.0, seed=42, darboğaz drill; SDK hiç yaratılmadı. KUSUR: offline analiz rapor üretmiyor/DB'ye yazmıyor (F-01). |
| 2 | El hesabı | PASS | D_total: 31+19+28+18+17+27=140 m/ürün x 11 = 1540 (testte geometriden elle yeniden hesaplandı, her bacak eşleşti; operatör 385, forklift 1155). Little: olay logundan L=ΣW/T == avg_wip (rel 1e-6); deterministik senaryoda 48 tamam, çevrim 164 s, WIP=48*164/28800 tam. Kapasite: olay tekrar oynatmada istasyon/araç eşzamanlılığı ≤ kapasite, tek kaynak kimliği çakışmıyor. Seed: aynı seed bire bir aynı, farklı seed farklı. CRN: baseline ve 3 alternatifte `entity_created` zamanları birebir aynı; işlem varyasyonu/kaynak değişse de varışlar aynı. |
| 3 | Optimizasyon | PASS | 3 alternatif, hepsi `validate_layout` geçti VE bağımsız elle geometri kontrolü (sınır/istasyon/engel) temiz; mesafe iddiaları yeniden hesapla eşleşti; fixed (raw,ship,drill) hiç taşınmadı; %99 hedef => `target_met=False` + not, en iyi azalma %65.7; %20 hedef karşılandı; 4 algoritmanın hepsi yalnız geçerli sonuç; aynı seed deterministik; girdi proje mutasyona uğramadı. |
| 4 | Rapor↔hesap | PASS (+F-02) | HTML tabloları (KPI, From-To, istasyon, darboğaz, karşılaştırma, alternatifler, metodoloji) metinden ayrıştırılıp SimResult/FlowMetrics/ScenarioComparison ile eşleşti; 14 bölüm sırayla; ≥8 gömülü PNG. Excel hücreleri ham değerlerle eşleşti. PDF `pdftotext` ile okundu (sayılar, 14 başlık, etiket); sayfa >=5 ve >=8 görsel. `cost=None`: "Tasarruf ve ROI hesaplanamadı", tasarruf tablosu yok, tool `NO_COST_CONFIG`. Optimizasyonsuz rapor "çalıştırılmadı" diyor. KUSUR: ai_summary maskelenmeden yazılıyor (F-02). |
| 5 | Sahte KPI avı | PASS | AST: `random` importu yok, seedsiz rng yok, mock/fake/dummy tanımlayıcı yok (yalnız tests/fakes), `NotImplementedError` raise yok, boş gövdeli stub yok, KPI alanlarına sabit sayı atanmıyor, demo çıktı değerleri (1540/7.75/62...) kodda literal değil. Duyarlılık: varış 11→5 => D_total 700; operatör 2→4 throughput 7.75→9.875; drill 300→100 (4 operatörle) throughput artar. 18 tool'un hepsi gerçekten çalıştırıldı (MODULE_NOT_READY yok). |
| 6 | Ölü buton avı | PASS (+F-06) | Statik: tüm `st.button/form_submit_button` (>=20) işleyicisi service/state/editing/agent çağırıyor (tek istisna `reset_draft`: yerel taslağı atar, dinamik testle doğrulandı); download_button'lar gerçek dosya baytı. AppTest: 10 sayfa (simülasyon öncesi/sonrası) istisnasız/hatasız; top_demo, top_sim (DB'de run, throughput 7.75), top_opt/sugg_opt, top_export (html/pdf/xlsx/png satır+dosya), rep_go, sim_form (seed/süre parametresi DB'ye yansıdı), opt_form (iterasyon/hedef; %99 hedefte UI "Hedef sağlanamadı" gösteriyor), Layout Designer ekle/taşı/sil/kaydet/at, geçersiz taslak "yine de kaydet" olmadan kaydedilmiyor, ai_offline, sohbet formu, ai_page_offline, Onayla/Reddet (FakeGemini önerisiyle) çalışıyor. KUSUR: yeni sürüm aktif kalmıyor (F-06). |
| 7 | Güvenlik | PASS (+F-02, F-04) | update/add_workstation, import_factory_layout, optimize(apply_best) => NEEDS_APPROVAL, kayıtlı layout birebir değişmedi, reddet sonrası da değişmedi, onay yeni sürüm ekler (eskisi korunur), eski öneri STALE_CHANGE. approve/reject tool listesinde yok; `approve_change` çağrısı TOOL_NOT_ALLOWED; konuşma içinde model onaylamayı dener => layout değişmez; `approved` argümanı INVALID_ARGS. Tool sınırı: executor 3'te keser; orchestrator 3 istekte durur. 37 geçersiz parametre INVALID_ARGS ve etkisiz; fiziksel olarak geçersiz değişiklikler (sınır dışı, çakışma, engel, yinelenen id, fixed) REJECTED. Sır taraması: log (DEBUG), DB satırları + ham sqlite baytları, yanıt, tool kayıtları, artefaktlar anahtar içermiyor; Settings/GeminiClient repr gizli. `.env` izlenmiyor + gitignore, `.env.example` yalnız yer tutucu, izlenen dosya ve tüm git geçmişinde `AIza...` yok. Model adı kodda yok (boş model => INVALID_MODEL). Consent yokken FakeGemini'ye 0 çağrı. |
| 8 | Offline + API | PASS (+F-03) | Anahtarsız: `/health`, `/projects/demo`, `POST simulations` (201, KPI == bağımsız pipeline), `optimizations` (201, ≥3 geçerli alternatif), latest/list/apply (yeni sürüm), JSON/Excel round-trip; hiçbir uç 501 değil. 404/422 eşlemeleri doğru. KUSUR: bazı domain hataları 500 (F-03). |
| 9 | Kenar durumlar | PASS (+F-05) | Erişilemeyen rota: validate NO_CORRIDOR_ACCESS, flow `UnreachableFlowError`, sim `RouteUnavailableError`, pipeline erken durur, offline metin sayı üretmez. Boş layout (ürünsüz): açık "Projede ürün yok". Tek istasyon: çalışır, 0 alternatif + dürüst gerekçe, iyileştirme iddiası yok. 0 kaynak: taşıma gerekiyorsa açık SimulationError, gerekmiyorsa çalışır. 400 saatlik koşu: olay logu 100000'de kesilir, not "KPI'lar tüm olaylardan hesaplandı", completed log'dan büyük (KPI log'dan hesaplanmıyor). Isınma penceresi çalışıyor. Ürün rotası var olmayan istasyona işaret ederse ham KeyError (F-05). |
| 10 | §21 ve §16 (10 adım) | PASS (kısmen: F-01) | `test_s16_ten_steps_each_have_evidence`: 1 doğrula, 2 akış (1540), 3 spaghetti HTML, 4 SimPy 62 tamam, 5 darboğaz drill, 6 ≥1 (3) alternatif, 7 aynı seed CRN sim, 8 KPI karşılaştırma, 9 özet metin, 10 HTML+PDF (+xlsx) rapor — rapor adımı Gemini zincirinde ve UI'da çalışır; Gemini'siz "Bu tesisi analiz et" yolunda adım 10 YOK (F-01). §21: Gemini zinciri tüm maddeleri karşılıyor (doğrulama, gerçek tool'lar, SimPy, spaghetti, alternatif, karşılaştırma, KPI, açıklama, indirilebilir rapor). Gerçek Gemini ile test DOĞRULANAMADI (anahtar/ağ yok); `tests/manual/test_gemini_live.py` çalıştırılmadı. |

## Bulgular (gerçek hatalar)

**F-06 — YÜKSEK — Yeni layout sürümü aktif kalmıyor (UI).** Sahip: frontend-reporting-engineer (`frontend/streamlit_app.py`, "Aktif senaryo" selectbox, ~satır 38-50).
Yeniden üretim: demo yükle > Layout Designer > istasyon ekle > "Taslağı yeni layout sürümü olarak kaydet". DB'de v2 oluşur ama `active=False`; selectbox `key=f"scenario_{project.id}"` eski değeri tutar, `pick != active` olduğundan `activate_layout_version(eski)` çağrılıp yeni sürüm hemen geri alınır. Aynı etki "Bu alternatifi ... uygula" ve (aynı mekanizma, kod okuması) AI paneli "Onayla" sonrası için geçerli. Testler: `test_saved_draft_stays_active_after_rerun`, `test_applied_optimization_alternative_stays_active` (xfail). Öneri: widget değerini aktif layout değiştiğinde session_state'ten sıfırlayın veya key'e aktif layout id'sini ekleyin. (Onay-düğmesi yolunun aktif kalmasını ayrıca test etmedim: DOĞRULANAMADI, yalnız sürümün oluştuğu doğrulandı.)

**F-03 — ORTA — Domain hataları HTTP 500.** Sahip: backend-engineer (`backend/api/app.py` hata işleyicileri / `services._call_domain`).
Yeniden üretim: `POST /projects/demo`; layout'tan `cut` silinip PUT; `POST /projects/demo-project/simulations` ve `/optimizations` => 500 (KeyError 'cut'). Ayrıca `{"resources": []}` simülasyonu (SimulationError) ve çakışan layout (RouteUnavailableError / UnreachableFlowError) => 500. Mesajlar servis katmanında dürüst, ama HTTP'de 4xx (422/409) olmalı. PUT layout geçersiz layout'u da kabul ediyor (kullanıcı eylemi; validate ayrı uç).

**F-01 — ORTA — Gemini'siz "Bu tesisi analiz et" §16 adım 10'u ve kalıcılığı sağlamıyor.** Sahip: master-architect (`backend/pipeline.py`) / gemini-engineer (`backend/agent/offline.py`).
`analyze_facility` saf fonksiyon: sim/optimizasyon DB'ye yazılmıyor, rapor üretilmiyor (yalnız spaghetti HTML). Kullanıcı sonra Raporlar sayfasında "önce simülasyon çalıştırın" mesajı alır ve her şeyi yeniden çalıştırır. (ARCHITECTURE §5 yalnız adım 1-9'u vaat ediyor; master prompt §16 adım 10'u Gemini'ye atfediyor.) Testler: `test_offline_analysis_*` (xfail).

**F-02 — DÜŞÜK — `ai_summary` raporda maskelenmiyor.** Sahip: gemini-engineer (`tool_registry._report`) / frontend-reporting (builder). Sır içeren ai_summary/AI yorumu HTML'e olduğu gibi yazılır (log, DB ve yanıtlar maskeli; rapor değil). Ayrıca AI metnindeki sayıların hesaplananlarla eşleştirilmesi (§13 madde 10) yapılmıyor: metin olduğu gibi eklenir ve rapor bunu etiketler; doğrulanamadı/kapsam dışı. Test: `test_secret_in_ai_summary_is_masked_in_report_file`.

**F-04 — DÜŞÜK — Proje id'si yol ayracı içerebilir.** Sahip: backend-engineer (`schemas/project.py` id doğrulaması yok; `POST /projects` id `../../etc/x` ile 201) ve frontend (`REPORT_DIR / project_id`). Yerel tek kullanıcılı araçta etkisi sınırlı; gerçek bir dosya yazma kaçışı gösterilmedi (DOĞRULANAMADI), yalnız kabul edilmesi kanıtlandı. Test: xfail.

**F-05 — DÜŞÜK — Ürün rotası olmayan istasyona işaret ederse ham `KeyError`.** Sahip: master-architect (`pipeline.py`) / layout (`validate_layout` proje bağlamını görmez; `UNKNOWN_STATION` kodu hiç üretilmiyor). Yeniden üretim: boş layout + demo ürünleri => `analyze_facility` KeyError('raw'). API'de F-03 olarak 500.

**F-07 — DÜŞÜK — Üretilmiş artefakt depoda izleniyor.** `data/artifacts/spaghetti_demo-layout-v1.html` commit'lenmiş (dec4cf8); `ToolContext.artifact_dir` varsayılanı `data/artifacts` olduğundan her çalıştırma izlenen dosyayı değiştiriyor. `.gitignore` bu klasörü içermiyor. Sahip: master-architect (.gitignore) / gemini-engineer. (QA bunu `git checkout` ile geri aldı, commit'e dahil etmedi.)

## Gözlemler (hata değil)
- Demo'da gerçek kısıt çoklu: drill (%91) ve operatör havuzu (%91.2, 2 kişi) birlikte doygun. Drill hızlandırmak yalnız yetmez (62 tamamlanan sabit kalır); analiz her ikisini de raporluyor. Operatör 2→4 ile throughput 7.75→9.875.
- En iyi alternatif (alt-2) mesafeyi %65.7 azaltır ama throughput yalnız 7.75→8.00 (+%3.2): rapor bunu "yerleşim tek başına darboğazı kaldırmaz" notuyla dürüstçe belirtiyor. Tüm 7 istasyon taşınıyor (pratik taşıma maliyeti modellenmiyor; ROI "hesaplanamadı").
- Tek replikasyon (demo): güven aralığı yok; replikasyon>1 testte CI doğrulandı.
- UI'da "Geçersiz layout'u yine de kaydet" kutusu bilinçli kullanıcı kararı olarak çalışıyor.
- README yok (Master'ın işi, bu dalgada yoktu); `docs/simulation_methodology.md` mevcut (içeriği incelenmedi).

## DOĞRULANAMADI
- Gerçek Gemini bağlantısı, kota/backoff davranışı gerçek API'de (anahtar/ağ yok).
- Streamlit'in gerçek tarayıcıda görsel doğruluğu (yalnız AppTest ve sunucu sağlık ucu).
- PNG/HTML grafiklerin görsel içeriği (yalnız geçerli PNG ve sayı/başlık metinleri).

---
## Master Architect düzeltme notu
F-01…F-07 bulguları düzeltildi; `xfail(strict)` işaretleri kaldırılıp testler normal regresyon testine çevrildi (tam paket `pytest tests` → çıkış kodu 0).
- F-06: senaryo seçici widget anahtarı aktif sürümü içeriyor (`frontend/streamlit_app.py`).
- F-03: `ValueError`/`KeyError` → HTTP 422 (`backend/api/app.py`). F-04: `Project.id` deseni. F-05: `UNKNOWN_STATION` (`backend/pipeline.py`).
- F-01: çevrimdışı analiz HTML+PDF rapor üretir, sim/optimizasyon/rapor kaydı DB'ye yazılır. F-02: AI metni maskelenir. F-07: `data/artifacts/` ignore.
Hâlâ DOĞRULANAMADI: gerçek Gemini (kota/backoff), Streamlit görsel doğruluğu, PNG/grafik görsel içeriği.

---
## Dalga 4 — boş seyir ve kaynak senaryoları
Yukarıdaki bölümler ilk sürümün denetimidir; oradaki 7.75 adet/saat, 62 ürün gibi demo değerleri boş seyrin modellenmediği motora aittir.
`SimConfig(empty_travel=False)` ile aynı değerler bugün de çıkar (`test_empty_travel.py`). Yeni varsayılan (seed 42, 8 saat, tek koşu):

| | Boş seyir yok | Boş seyir var |
|---|---|---|
| Verim (adet/saat) | 7.75 | 5.25 |
| Tamamlanan | 62 | 42 |
| Ort. çevrim (s) | 6618 | 7971.55 |
| Boş seyir (m) | modellenmedi | 9209 |

Verim düşüşü hata değil: operatör havuzu %91 dolu ve boş yürüyüş bu havuzun süresini yer. Araç hızı büyüdükçe sonuç eski değere yaklaşır (`test_result_converges_to_no_empty_travel_as_speed_grows`).
Tek koşu düşüşü abartır. 20 tekrar ve ±%20 sürelerle verim 2 operatörde 7.19'dan 6.19'a iner; 3 operatörde 9.87'ye karşı 9.85, yani kayıp neredeyse yoktur (tek seferlik ölçüm).

| Kontrol | Kanıt |
|---|---|
| Boş gidiş el hesabı, en yakın boştaki kaynak, ilk konum bilinmiyor = 0 | `tests/test_empty_travel.py` |
| Konum sürekliliği (araç bir yerde bitip başka yerden başlamaz) ve süre muhasebesi, rastgele tesislerde | `tests/test_empty_travel_invariants.py`; ayrıca 150 rastgele tesislik tek seferlik tarama temiz |
| Testlerin hatayı yakaladığı | Motora bilerek konan 6 hatanın 6'sı yakalandı (tek seferlik deneme) |
| Eşleştirilmiş %95 t aralığı el hesabıyla; anlamsız farkta iyi/kötü denmemesi | `tests/test_scenario_experiments.py` |
| İkizde ışınlanma 0, yol dışı örnek 0 | `tests/test_twin*.py`; bağımsız örnekleme 6740 nokta |
| Ekrandaki ve rapordaki senaryo sayıları deney nesnesiyle birebir | `tests/test_scenario_ui.py`, `tests/test_scenario_figures.py`, `tests/test_reports.py` |

Demo senaryo sonucu (20 tekrar, seed 42–61, işlem süreleri ±%20): mevcut 6.19 adet/saat; +1 operatör +3.66 [3.35, 3.98]; +1 forklift ve +1 makine (Drilling) belirsiz; +1 operatör ve +1 makine +4.07 [3.67, 4.47].

Tek koşu yanıltabilir: en iyi yerleşimin verim etkisi seed 42'de +2.4 adet/saat görünür, 20 tekrarda (±%20 süreler) +0.72 [0.61, 0.84] çıkar. Arayüz ve rapor bu yüzden tek koşu uyarısı gösterir.

Kapsam dışı: eklenen makinenin kapladığı alan, yatırım ve işçilik maliyeti, araçların iş bitince park yerine dönmesi, trafik çakışması, arıza, vardiya.

Son koşu (24 Aralık 2026): `ruff check .` temiz; `tests/` ve `tests/qa/` altındaki 35 dosyada 551 testin hepsi geçti (dosya başına ayrı süreç, 4 paralel).
Tarayıcı kontrolü: 1440 ve 390 px genişlikte Dashboard, Simulation, Digital Twin (yalnız 1440), Optimization, Scenario Comparison ve Reports açıldı; JS hatası ve yatay taşma yok.
Önceki sürümle (1744d87) oluşturulan veritabanı yeni kodda açıldı: eski kayıtlar "boş seyir modellenmedi" diye okunuyor, eski-yeni karşılaştırması `comparable=False` veriyor.
Çalıştırılmadı: `tests/manual/test_gemini_live.py` (gerçek Gemini anahtarı ister).

## Dalga 5 — yerleşimin senaryo olarak denenmesi
Demo sonucu (20 tekrar, seed 42–61, işlem süreleri ±%20; mevcut 6.19 adet/saat, D_total 1540 m/saat):

| Senaryo | Verim farkı (adet/saat) [%95 aralık] |
|---|---|
| Yeni yerleşim (Alternatif 2; D_total 528 m/saat, 7 istasyon taşınır) | +0.72 [0.61, 0.84] |
| +1 operatör | +3.66 [3.35, 3.98] |
| +1 operatör ve yeni yerleşim | +3.69 [3.38, 4.00] |
| Doğrudan fark: +1 operatör eksi yeni yerleşim | +2.94 [2.62, 3.25] |
| Yerleşimin, operatör ekliyken ek katkısı | +0.03 [0.001, 0.05] |

Bu sayılar deney kodu kullanılmadan yeniden hesaplandı: senaryolar elle kuruldu, aralık SciPy'nin eşleştirilmiş t testinden (`ttest_rel`) alındı. Tarayıcıdan kaydedilen deneyle en büyük fark 4e-16.

| Kontrol | Kanıt |
|---|---|
| Yerleşimli senaryo, o yerleşimle elle kurulan simülasyonla ve akış metriğiyle birebir | `tests/test_scenario_layout.py` |
| İki senaryo arasındaki fark, iki ayrı aralıktan değil replikasyon çiftlerinden; cümleler elle verilen sayılarla sınanır | `tests/test_scenario_layout.py` |
| Geçersiz veya istasyon özelliği de değişmiş yerleşim, koşu başlamadan adıyla reddedilir | `tests/test_scenario_layout.py` |
| Tekrarlı sonuç yalnız birebir aynı yerleşime yazılır; eski optimizasyondan gelen yerleşim uyarıyla gösterilir | `tests/test_scenario_ui.py`, `tests/test_reports.py` |
| Testlerin hatayı yakaladığı | Bilerek konan 20 hatanın (8 hesap, 12 arayüz ve rapor) hepsi yakalandı; biri ilk denemede kaçtı, test genişletildi (tek seferlik deneme) |

Bu sırada bulunan ve düzeltilen hatalar:
- Asistanın ürettiği rapor, uygulanmış alternatifi yeniden "en iyi alternatif" diye öneriyordu (880 -> 880 m/saat). Başka yerleşimin optimizasyonunu artık rapor kurucusu eler.
- Raporun 11. bölümü tek koşudaki verim artışını (+%45) uyarısız tekrarlıyordu. Uyarı ve varsa 20 tekrarlı sonuç eklendi; özet bölümü de deneyin ana bulgularını yazar.

Kapsam dışı: istasyonları taşımanın maliyeti ve taşıma sırasındaki üretim duruşu.
Bilinen tutarsızlık: rapor ve ekran tabloları ondalığı noktayla (7,971.55), senaryo bölümü virgülle (+4,07) yazar.

Son koşu (25 Aralık 2026): `ruff check .` temiz; 36 dosyada 576 testin hepsi geçti (dosya başına ayrı süreç, 4 paralel).
Tarayıcı kontrolü: 1440 ve 390 px genişlikte Scenario Comparison ve Optimization, ayrıca 390 px'te Reports açıldı; JS hatası ve yatay taşma yok.
Önceki sürümle (3457699) oluşturulan veritabanı yeni kodda açıldı; eski senaryo kayıtları ekranda ve raporda sorunsuz.
Çalıştırılmadı: `tests/manual/test_gemini_live.py` (gerçek Gemini anahtarı ister).

## Dalga 6 — senaryoların maliyeti ve kazancı
Demo sonucu **örnek maliyetlerle** (denetim için yazıldı, gerçek fiyat değildir: katkı payı 150 TRY/adet, operatör 250 ve forklift 600 TRY/saat,
makine 1.500.000 TRY, istasyon taşıma 20.000 TRY, duruş 16 saat, forklift yolu 0,02 TRY/m, günde 8 saat; 20 tekrar):

| Senaryo | Net kazanç (TRY/saat) [%95 aralık] | Tek seferlik (TRY) | Geri ödeme (iş günü) |
|---|---|---|---|
| +1 operatör, +1 makine | +356 [296, 415] | 1.500.000 | 527 |
| +1 operatör, yeni yerleşim | +320 [273, 366] | 154.850 | 61 |
| +1 operatör | +295 [248, 342] | 0 | hemen |
| Yeni yerleşim | +127 [111, 144] | 154.850 | 152 |
| +1 makine | -13 [-27, 0,4], belirsiz | 1.500.000 | belirsiz |
| +1 forklift | -603 [-617, -589] | 0 | kazandırmıyor |

Tek başına bakınca makineli seçenek 527 günde kendini öder görünür. Kazancın çoğu operatörden geldiği için makinenin kendi parası 3.105 iş gününde döner; ekran ve rapor bunu ayrı cümleyle söyler.

| Kontrol | Kanıt |
|---|---|
| Net kazanç, tek seferlik maliyet, geri ödeme, başabaş payı ve cümleler elle kurulan sayılarla | `tests/test_scenario_costs.py` |
| Tarayıcıda kaydedilen sonuç, veritabanındaki ham kayıtlardan uygulamanın maliyet kodu kullanılmadan (SciPy `ttest_rel`) yeniden hesaplandı | En büyük göreli fark 7e-15 (tek seferlik deneme) |
| Girilmeyen maliyet 0 sayılmaz; ekranda, raporda, API'de ve asistanda sayı yerine eksik girdinin adı yazar | `tests/test_scenario_costs.py`, `tests/test_cost_ui.py`, `tests/test_cost_report.py` |
| Maliyet değişince simülasyon yeniden çalışmaz, yeni yerleşim sürümü açılmaz | `tests/test_scenario_costs.py`, `tests/test_cost_ui.py` |
| HTML, PDF ve Excel ekranla aynı tabloyu verir; 11. bölümdeki geri ödeme yalnız birebir o yerleşim denendiyse yazılır | `tests/test_cost_report.py` |
| Testlerin hatayı yakaladığı | Bilerek konan 32 hatanın 27'si ilk denemede yakalandı; kaçan 5'i için testler genişletildi, sonra 32'si de yakalandı (tek seferlik deneme) |

Bu sırada bulunan ve düzeltilen hatalar:
- Demodaki varsayımsal yol maliyeti (forklift 0,20, operatör 0,05 TRY/m) saatte 1.800 TRY'lik forklift hareketi demekti ve "operatör mü, yerleşim mi" cevabını tersine çeviriyordu. Yalnız enerji ve aşınmayı karşılayan 0,02 ve 0 yapıldı. Önceki sürümle açılmış demo kaydında eski değer durur; formdan değiştirilebilir ve notlar saatlik karşılığını yazar.
- En yüksek ortalamalı senaryo belirsiz, ikincisi anlamlıysa bulgular "hiçbiri verimi artırmadı" diyordu; artık anlamlı artıran en iyi seçeneği yazar.

Kapsam dışı ve sınırlar: `docs/scenario_costs.md`.

Son koşu (25 Aralık 2026): `ruff check .` temiz; 39 dosyada 626 testin hepsi geçti (4 paralel süreç).
Tarayıcı kontrolü: 1440 px'te demo, simülasyon, optimizasyon, senaryolar ve maliyet formu baştan sona; kaydedilen değerler sayfa yenilenince durur, silinen alan "girilmedi" olur. 390 px'te aynı bölüm açıldı. JS hatası ve yatay taşma yok.
Önceki sürümle (e88d36b) oluşturulan veritabanı yeni kodda açıldı: eski deney için maliyet yerine "senaryoları yeniden çalıştırın" yazar, yeniden çalıştırınca form gelir.
Çalıştırılmadı: `tests/manual/test_gemini_live.py` (gerçek Gemini anahtarı ister).

## Dalga 7 — makine arızaları
Demo sonucu **örnek arıza değerleriyle** (denetim için yazıldı, gerçek makineye ait değildir: Cutting ve Drilling 4 çalışma saatinde bir bozulur,
tamir 60 dakika; 20 tekrar, seed 42–61, işlem süreleri ±%20):

| Senaryo | Arızasız: verim farkı (adet/saat) [%95 aralık] | Arızalı: verim farkı [%95 aralık] |
|---|---|---|
| Mevcut durum (verim) | 6.19 | 5.79 |
| +1 operatör | +3.66 [3.35, 3.98] | +2.21 [1.56, 2.85] |
| +1 makine (Drilling) | -0.09 [-0.18, 0.00], belirsiz | +0.19 [-0.20, 0.57], belirsiz |
| +1 operatör, +1 makine | +4.07 [3.67, 4.47] | +3.52 [2.96, 4.09] |
| Operatör varken makinenin ek katkısı | +0.41 [0.26, 0.55] | +1.32 [0.79, 1.84] |

Arıza hesaba katılınca operatörün üstüne eklenen makinenin değeri bu örnekte yaklaşık üç katına çıkıyor. Makine tek başına iki durumda da işe yaramıyor, çünkü kısıt operatörde.
Tek koşu yanıltabilir: seed 42 ile arızalı koşu 5.75, arızasız koşu 5.25 adet/saat verir; 20 tekrarın ortalaması tersini söyler. Ekran ve rapor bunu yazar.

| Kontrol | Kanıt |
|---|---|
| Duran iş, iki arıza, hazırlıkta arıza, operatörün tamirde başka işe gitmesi ve geri yürümesi, iki makineli istasyon, ısınma penceresi: elle hesaplanan olay zamanları | `tests/test_machine_failures.py` |
| Hiç boş kalmayan makinenin çalışma payı MTBF/(MTBF+MTTR); arıza aralığı ve tamir süresi üstel | `tests/test_machine_failures.py` |
| Aynı parti her kaynak ve yerleşim senaryosunda aynı arızayı yaşar | `tests/test_machine_failures.py` |
| Yukarıdaki tablo deney kodu kullanılmadan yeniden hesaplandı: senaryolar elle kuruldu, her seed ayrı koştu, aralık SciPy `ttest_rel` | En büyük fark 4e-16 (tek seferlik deneme) |
| Girilen ortalamalar gerçekleşiyor: 300 vardiyanın olay logundan arıza aralığı 4.15 ve 3.76 saat (%95: 3.77–4.59 ve 3.42–4.13), tamir 59 dakika (55–64) | Tek seferlik deneme |
| Değer girilmeyen projede sonuç önceki sürümle (3aaa5a3) aynı | 341.842 sayı karşılaştırıldı, hepsi birebir (tek seferlik deneme); `tests/test_machine_failures.py` |
| Darboğaz puanı, makine eklemenin en çok kazandırdığı istasyonu gösterir: operatörü bol 14 düzen (biri arızasız), 12 tekrar | 13'ünde aynı istasyon, birinde iki istasyon 0.03 adet/saat farkla başa baş (tek seferlik deneme) |
| Saatlik haritalar ve dijital ikiz, istasyon istatistikleriyle aynı payı verir; bozuk makine oynatıcıda görünür | `tests/test_failure_playback.py` |
| Yarım girilen değer kaydedilmez, silinen değer kalkar, başka yerden kaydedilen değerin üstüne yazılmaz; eski değerli sonuçta hangi hesabın yenileneceği yazar | `tests/test_failure_ui.py` |
| API ve asistan: bilinmeyen istasyon ve yarım değer reddedilir, asistanın önerisi onaysız kaydedilmez | `tests/test_failure_services.py` |
| Rapor ve Excel koşunun kendi değerlerini yazar; girilmeyen istasyonda sayı yerine "—" | `tests/test_failure_report.py` |
| Testlerin hatayı yakaladığı | Bilerek konan 85 hatanın 9'u ilk denemede kaçtı; testler genişletildi, şimdi 85'i de yakalanıyor (tek seferlik deneme) |

Bu sırada bulunan ve düzeltilen hatalar:
- Simulation sayfasında değerleri yazıp üst çubuktaki "Run Simulation" düğmesine basınca koşu yazılanları kullanmıyordu; değerler ekranda kaldığı için fark edilmiyordu. Sayfadaki süre, seed ve kaynak alanlarında da aynı sorun vardı. Artık iki düğme de sayfadaki değerlerle çalışır.
- Makine vardiyanın çoğunda bozukken darboğaz başka istasyon görünüyor ya da "belirgin bir darboğaz yok" yazıyordu. Önünde hâlâ bekleyen partiler ortalama beklemeye girmediği için puanı düşük kalıyordu.
- Değerler değişince Digital Twin ve Optimization sayfaları, KPI tablosu, rapor özeti ve asistan eski sonucu uyarısız veriyordu. Artık hepsi söylüyor; Reports sayfası da hangi sonuçların eski olduğunu rapor üretilmeden yazıyor.
- 1,1 saat gibi bir değer ekrandan ve asistandan girilince saklanan sayılar milyarda birin altında farklı çıkabiliyor, sonuç boşuna "eski değerlerle hesaplandı" diye işaretlenebiliyordu.

Kapsam dışı ve sınırlar: `docs/machine_breakdowns.md`.

Son koşu (25 Aralık 2026): `ruff check .` temiz; 46 dosyada 739 testin 738'i geçti (4 paralel süreç). Atlanan tek test `tests/manual/test_gemini_live.py`; gerçek Gemini anahtarı ister.
Tarayıcı kontrolü: 1440 px'te demo, simülasyon, optimizasyon, arıza formu (yarım, dolu, silinmiş), senaryolar, dijital ikiz ve rapor üretimi baştan sona; 390 px'te rapor üretimi hariç aynı yol. Kaydedilen değerler sayfa yenilenince durur. JS hatası ve yatay taşma yok.
Önceki sürümle (3aaa5a3) oluşturulan veritabanı yeni kodda açıldı: 11 sayfada hata yok, eski sonuçlar "arıza modellenmedi" diye okunur. Değer girilip simülasyon çalıştırılınca eski senaryo sonucu yeniden çalıştırılması gerektiğini yazar.
