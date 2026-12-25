# Simülasyon Metodolojisi (SimPy)

Kod: `backend/simulation/engine.py`, `backend/simulation/experiments.py`, `backend/analytics/bottleneck.py`. Birimler: metre, saniye.

## 1. Model

- **Varlık = parti (lot).** `Product.arrival_rate_per_hour` birim/saat; parti varış hızı `rate / batch_size`. İşlem süreleri parti başınadır. `completed` ve `throughput_per_hour` birim cinsindendir (parti x batch_size); WIP ve çevrim süresi parti bazlıdır.
- **İstasyon:** `simpy.Resource(capacity)`; FIFO kuyruk. İşlem süresi = `RouteStep` değeri, yoksa `Workstation` değeri; hazırlık (setup) her işlemde bir kez uygulanır (sıra bağımlı değil).
- **Kuyruk kapasitesi (`queue_capacity`):** `capacity + queue_capacity` büyüklüğünde ek bir kabul kaynağı ile modellenir. Sonraki istasyonda yer yoksa varlık *mevcut istasyonu tutarak* bekler (blokaj); bu süre kuyruk süresine yazılır. Taşımadaki varlık da hedefte yer rezerve eder. Döngüsel rota + dar kuyruk kilitlenmeye (deadlock) yol açabilir; uyarı verilmez.
- **Operatör:** `requires_operator` istasyonlar işlem (hazırlık dahil) boyunca havuzdan bir operatör tutar; makineyi önce alır, sonra operatörü bekler (bu bekleme *kaynak bekleme*dir, makine bu sürede dolu sayılır ama "kullanım"a girmez). Operatör taşımaları **aynı havuzu** kullanır.
- **Taşıma:** her geçiş için `transport_in` araç havuzundan (kimlikli `simpy.Store`, ör. `forklift-1`) bir araç alınır; süre = `mesafe / hız + yükleme + boşaltma`. Mesafe yalnız `RouteSet.get(from, to, vehicle).distance_m`'den okunur. Rota yok/`reachable=False`, araç kaynağı tanımsız/0, `RouteSet.layout_id` uyuşmazlığı, bilinmeyen istasyon => **simülasyon başlamadan** `RouteUnavailableError` / `SimulationError` (ikisi `ValueError`); sessizce 0 kullanılmaz. Aynı istasyona ardışık adım: taşıma yok.
- **Boş seyir (`SimConfig.empty_travel`, varsayılan açık):** her aracın ve operatörün son bulunduğu istasyon tutulur. Yeni iş için oradan boş gider; süre = `boş rota / hız`.
  - *Konum:* taşıma bitince hedef istasyonun giriş noktası, işlem bitince istasyonun giriş noktası. *Yük almaya* (`leg=pickup`) giriş -> hedefin **çıkış** noktası; *işlem yapmaya* (`leg=work`, operatör) giriş -> hedefin **giriş** noktası.
  - *Rota:* `backend/routing/engine.py: EmptyRouter`, yüklü rotalarla aynı koridor ağı ve kurallar (tek yön, araç izni, engel). Kullanılan rotalar `SimResult.empty_routes`'ta.
  - *Hangi kaynak gider:* boşta birden çok kaynak varsa işe **en yakın** olanı (eşitlikte en uzun süredir boşta olan). Kaynak bekleyen işler geliş sırasıyla (FIFO) karşılanır.
  - *Muhasebe:* kaynak boş giderken tahsislidir (doluluğa girer); parti bu süreyi `avg_empty_wait_s` olarak bekler. Mesafe `empty_travel_distance_m` / `ResourceStats.empty_travel_m`; yüklü mesafeye (`total_travel_distance_m`) **karışmaz**.
  - *Varsayımlar:* kaynağın ilk işinde başlangıç yeri bilinmez, boş seyir 0; aynı istasyon içinde giriş-çıkış arası hareket 0; iş bitince kaynak olduğu yerde bekler (park yerine dönüş yok).
  - *Dönüş rotası yoksa* (ör. dönüşsüz tek yön koridor): o görevde boş seyir hesaba katılmaz ve kaç görevde olduğu `notes`'a yazılır.
  - Kapatılırsa (`empty_travel=False`) kaynak işin başında belirir ve sonuç "boş seyir"i `not_modelled`'da listeler.
- **Makine arızası (`SimConfig.failures`, varsayılan boş = hiç bozulmaz):** makine yalnız çalışırken (hazırlık + işlem) bozulur; arızalar arası çalışma süresi ve tamir süresi üstel dağılır. Parti makinede kalır, operatör tamir boyunca serbesttir, tamirden sonra iş kaldığı yerden sürer. Girdiler, gerekçe ve sınırlar: `docs/machine_breakdowns.md`.
- **Varış:** `poisson` (üstel aralık) veya `deterministic` (aralık sabit, ilk varış t=0). `max_wip` aşılırsa varış reddedilir (kayıp) ve notes'a yazılır.
- **İşlem değişkenliği:** `deterministic` veya `triangular...` (çarpan ~ Triangular(0.8, 1.0, 1.2), ortalama 1).
- **Olay logu:** ENTITY_CREATED, QUEUE_ENTERED (her istasyon varışında; `queue_len` = kuyruktaki bekleyen sayısı, kendisi dahil bekliyorsa), PROCESS_STARTED/FINISHED (hazırlık+işlem), MACHINE_FAILED, MACHINE_REPAIRED ve PROCESS_RESUMED (işin ortasında; operatör gerekiyorsa RESUMED o geldikten sonradır), TRANSPORT_REQUESTED, EMPTY_TRAVEL_STARTED/COMPLETED (yalnız mesafe > 0 ise; `station_id` doluysa işleme yürüyüş, boşsa yük almaya gidiş), TRANSPORT_STARTED (araç geldi, yükleme başlar), TRANSPORT_COMPLETED (boşaltma bitti), ENTITY_COMPLETED. Yalnız replikasyon 0; en çok 100 000 kayıt, aşılırsa kesilir ve `notes`'a yazılır (KPI'lar etkilenmez).

## 2. Rastgelelik ve CRN

Her ürün için bağımsız `numpy.random.Generator` akışları: varış `SeedSequence([seed, 0, ürün_idx])`, işlem süresi çarpanları `SeedSequence([seed, 1, ürün_idx])`, arıza değeri girildiyse ilk arızanın zamanı `SeedSequence([seed, 2, ürün_idx])` (rotadaki her adım için bir sayı, adımın istasyonunda arıza değeri olmasa da) ve arıza gerçekleşen işte tamir süresi ile sonraki arızalar `SeedSequence([seed, 3, ürün_idx, parti, adım])`. Çekilişler varlık oluşturulurken yapılır; böylece akış rota/yerleşim/kaynak sayısından bağımsızdır: aynı seed => iki senaryoda aynı varış zamanları, aynı işlem süreleri ve aynı partide aynı arıza. Bir istasyona arıza değeri girmek varışları, işlem sürelerini ve diğer istasyonların arızalarını değiştirmez. Replikasyon `i` için seed = `config.seed + i`.

## 3. Ölçüm penceresi ve KPI'lar

Simülasyon `duration_s`'ye kadar koşar; istatistikler `[warmup_s, duration_s]` penceresinde toplanır (`warmup_s < duration_s`).

- **Throughput:** pencerede tamamlanan birim / pencere saati. **Cycle time** = tamamlanma - oluşturulma (sistemde kalış), pencerede tamamlananların ortalaması. **Lead time = cycle time** (siparişe-serbest bırakma gecikmesi modellenmedi).
- **WIP:** sistemdeki parti sayısının zaman-ağırlıklı ortalaması (integral / pencere). Little yasası `L = λW` testle doğrulanır.
- **Utilization:** istasyon = meşgul sunucu-saniyesi / (capacity x pencere) (yalnız hazırlık+işlem; arızada geçen süre `down_share` olarak ayrı tutulur, tamirden sonra operatör beklenen süre ikisine de girmez). Araç türü = tutulan araç-saniyesi / (count x pencere); operatör kullanımı işlem + taşıma (yükleme/boşaltma dahil) + boş yürüyüş süresini içerir.
- **Zaman ayrışımı (ürün başına ortalama):** işlem, hazırlık, taşıma (seyir), yükleme/boşaltma, kaynak bekleme (boşta araç/operatör bekleme), aracın boş gelişini bekleme, kuyruk (istasyon kuyruğu + blokaj/kabul beklemesi), tamir bekleme (yalnız arıza modellendiyse). Toplamı **tam olarak** cycle time'a eşittir (test: `rel=1e-9`).
- `avg_queue_wait_s`: istasyon ziyareti başına ortalama kuyruk bekleme (blokaj hariç). `avg_queue_s`: varlık başına toplam kuyruk süresi (blokaj dahil). `max_queue_len`: pencerede görülen en büyük kuyruk.
- Mesafe/seyir süresi, bacağın seyir aralığının pencereyle kesişimi oranında sayılır.

## 4. Replikasyon ve güven aralığı

`replications = n` => seed, seed+1, ... Ana KPI'lar replikasyon ortalamasıdır (`completed` yuvarlanmış ortalama, `max_queue_len` replikasyonlar arası maksimum). `ci95[kpi]` = ortalama ± t(0.975, n-1) x s / sqrt(n) (scipy); n=1 ise boş. Tüm `SimKPIs` alanları için verilir.

## 5. Darboğaz ve karşılaştırma

`analyze_bottlenecks`: skor = 0.5 x (kullanım + arızada geçen pay) + 0.3 x (ort. kuyruk bekleme / en büyük) + 0.2 x (maks. kuyruk / en büyük); arıza modellendiyse bekleme terimi `avg_wait_so_far_s` ile hesaplanır (süre sonunda hâlâ kuyrukta olanların o ana kadarki beklemesi dahil; bozuk makinenin önündekiler işlenmeye hiç başlamadığı için `avg_queue_wait_s` onları görmez); en yüksek skorlu istasyon, kullanım + arızada geçen payı >= %5 ise `bottleneck_station_id`. Ayrıca kaynak (operatör/forklift) doygunluğu (>= %85) ve süre ayrışımı payları raporlanır. Darboğaz *istasyon* bazlıdır; ortak operatör havuzu kısıtı `resource_constraints` altında ayrıca görünür.

`compare_results`: her KPI için `KpiDelta` (mutlak, yüzde, `better`: verim/tamamlanan yüksek iyi; süre, WIP, kuyruk, mesafe düşük iyi; işlem/hazırlık süresi için yön belirsiz = `None`). Opsiyonel `FlowMetrics` deltaları `flow.*`. `same_seed` = iki sonucun seed'i eşit. **Tasarruf yalnız `project.cost` varsa** hesaplanır: katedilen mesafe (yüklü + boş, m/saat) x `cost_per_meter` farkı; işgücü maliyeti dahil değildir.

**Karşılaştırılabilirlik:** iki koşudan yalnız birinde boş seyir modellendiyse (ör. güncellemeden önceki kayıt) veya koşuların arıza değerleri farklıysa `comparable=False` olur (nedeni `mismatch`); farklar gösterilir ama iyi/kötü yönü ve tasarruf **verilmez**. Kaynak adetleri, varış ya da değişkenlik ayarı farklıysa ve karşılaştırma tek koşuysa `notes` bunu söyler. Sabit işlem süreli tek koşu farkı abartabilir: demoda en iyi yerleşimin verim etkisi tek koşuda +2,4 adet/saat, 20 tekrar ve ±%20 değişken süreyle +0,72'dir (%95: +0,61 ile +0,84).

## 6. Modellenmeyenler (`not_modelled`)

arıza (hiçbir istasyona değer girilmediyse), trafik çakışması / koridor kapasitesi, vardiya, iş öncelikleri (geliş sırası, FIFO). Arıza değeri girildiyse "arıza" yerine dışarıda kalanlar yazılır: araç arızası, planlı bakım, bakım ekibi sayısı. Boş seyir kapatılırsa o da listelenir. Ayrıca: sıra bağımlı hazırlık, ürün karması önceliği, park yerine dönüş, araçların işleri birleştirmesi.
Rota modu `network` değilse (`euclidean`/`manhattan`) sonuç notlarında mesafelerin yaklaşık olduğu belirtilir.

## 7. Kaynak ve yerleşim senaryoları (`experiments.py`)

Soru: "bir operatör / araç / makine eklersem ya da yerleşimi değiştirirsem ne olur?" Senaryo, mevcut duruma göre adet farkı (`ResourceScenario`: araç türü ve istasyon başına), yeni bir yerleşim veya ikisi birdendir.

- **Yeni yerleşim**, son optimizasyonun bir alternatifidir ve senaryoda tam olarak saklanır; aynı kimlikli alternatif sonradan değişirse eski sonuç yenisine mal edilmez (`layouts_outdated`, `layout_effect` birebir eşitlik arar). Rotalar ve D_total bu yerleşim için yeniden hesaplanır (`LayoutChange`).
- Yerleşim hiçbir koşu başlamadan denetlenir: `validate_layout` hatasız olmalı ve istasyonların yalnız konumu/yönü farklı olmalı. Kapasite veya süre de değişmişse etki yerleşime yazılamaz, senaryo reddedilir.
- **Yan yana fark:** iki senaryo da aynı seed'lerle koştuğu için "+1 operatör mü, yeni yerleşim mi" farkı ve "operatör ekliyken yerleşimin ek katkısı" doğrudan replikasyon çiftlerinden hesaplanır; iki ayrı aralığın karşılaştırılmasından çıkarılmaz.

- Mevcut durum ve her senaryo **aynı seed'lerle** `n` replikasyon koşulur (varsayılan 20). Replikasyon `i`'de varışlar ve işlem süresi çarpanları iki tarafta aynıdır (CRN).
- Fark, replikasyon çiftleri üzerinden hesaplanır: `d_i = senaryo_i - mevcut_i`; aralık = ortalama(d) ± t(0.975, n-1) x s_d / sqrt(n). Aralık sıfırı içeriyorsa fark "belirsiz"dir, iyi/kötü denmez.
- İşlem süreleri varsayılan olarak ±%20 üçgen dağılımla değişir. Sabit süreler operatör havuzu doyduğunda yapay bir faz kilitlenmesi yaratabilir (demoda aynı sistem sabit sürelerle 5,63, değişken sürelerle 6,19 adet/saat verir).
- Toplam mesafeler üretimle birlikte büyüdüğü için senaryoda iyi/kötü sayılmaz.
- `findings` cümleleri yalnız hesaplanmış sayılardan kurulur: en çok artıran, daha az değişiklikle kazancın en az %80'ini veren (yerleşim değişikliği yalnız en iyi senaryonun da parçasıysa daha az sayılır), yerleşimin mesafe etkisi ve yan yana farklar, darboğaz görünen istasyona makine eklemenin işe yaramaması, operatör veya araç eklendikten sonra makinenin verdiği ek katkı, en çok arızada kalan istasyon, anlamlı fark olmayanlar.
- Deney yalnız üretimi ölçer. İşçilik, yatırım, istasyon taşıma ve duruş maliyeti kayıtlı deneyin üstüne ayrıca hesaplanır: `docs/scenario_costs.md`.
- Sınırlar: eklenen makinenin kapladığı alan yerleşimde kontrol edilmez; aralıklar senaryo başınadır (çoklu karşılaştırma düzeltmesi yok); vardiya boş sistemle başlar.
- Deney `scenario_experiments` tablosuna yazılır; `simulation_runs`'a yazılmaz, böylece son simülasyon mevcut durum olarak kalır. Proje ayarı değişmez.
