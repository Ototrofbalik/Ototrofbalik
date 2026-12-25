# Makine arızaları

Soru: "Makineler bozulduğunda hat ne kadar üretiyor, ek makine o zaman işe yarıyor mu?"
Arıza değerleri projeye bir kez girilir; simülasyon, optimizasyon, senaryo deneyi, dijital ikiz ve rapor aynı değerleri kullanır.

## Girdiler (`SimConfig.failures`, istasyon başına)

| Girdi | Birim | Anlamı |
|---|---|---|
| Arıza aralığı | saat | Bir makinenin iki arıza arasında ortalama kaç saat **çalıştığı** (hazırlık dahil). Boş beklediği süre sayılmaz |
| Tamir süresi | dakika | Bozulmadan yeniden çalışmaya hazır olana kadar geçen ortalama süre; tamirciyi bekleme de içinde |

- İki değer birlikte girilir. Biri eksikse kaydedilmez, tahmin de edilmez.
- Değer girilmeyen istasyon hiç bozulmaz. Hiçbirine girilmediyse sonuçlar arızasız modelle birebir aynıdır ve "arıza"
  modellenmeyenler listesinde kalır. Demo projede değer yoktur.
- Değerler makine başınadır: 2 makineli istasyonda her makine kendi arızasını yaşar, diğeri çalışmaya devam eder.

## Model (`backend/simulation/engine.py`)

1. Makine yalnız çalışırken bozulur. Arızalar arası çalışma süresi ve tamir süresi üstel dağılır (yalnız ortalama bilindiğinde
   kullanılan standart dağılım).
2. Parti bozulan makinede kalır; tamirden sonra iş kaldığı yerden sürer, parça hurdaya çıkmaz.
3. İşlem operatör istiyorsa operatör tamir boyunca serbest kalır ve başka işe gider. Tamir bitince yeniden istenir ve
   gerekiyorsa makineye yürür.
4. Arızalar partinin varışında, kendi rastgele akışından çekilir. Aynı parti her senaryoda ve her yerleşimde işinin aynı
   noktasında aynı arızayı yaşar; fark arıza şansından gelmez. Üstel dağılımda bu, makine başına sayaç tutmakla aynı sonucu verir.

Olay logu: `machine_failed` → `machine_repaired` → `process_resumed`. Doluluk yalnız çalışılan süredir; arızada geçen süre ayrı tutulur.

## Sonuçlar

- İstasyon: arıza sayısı (`failures`) ve arızada geçen süre payı (`down_share`; doluluk gibi makine sayısı x pencere üzerinden).
- Ürün başına arıza bekleme (`avg_repair_wait_s`); süre ayrışımının toplamı yine çevrim süresine eşittir.
- Darboğaz skoru doluluk yerine doluluk + arıza payını kullanır: zamanının %60'ında çalışan, %30'unda bozuk duran makinenin
  boş kapasitesi yalnız %10'dur.
- Her sonuç hangi arıza değerleriyle çalıştığını saklar. Farklı değerlerle çalışmış iki koşu karşılaştırılırsa fark gösterilir
  ama iyi/kötü denmez ve tasarruf hesaplanmaz. Değerler değişince eski senaryo ve optimizasyon sonuçları uyarıyla gösterilir.

## Neden böyle

- **Seçilen:** arıza çalışma süresine bağlı. Yaygın MTBF tanımı budur (çalışma süresi / arıza sayısı) ve az çalışan makine az bozulur.
- Takvim süresine bağlı arıza (boş dururken de bozulma) ayrı bir makine süreci ister ve senaryolar arası eşleşmeyi zayıflatır.
- İşlem süresini kullanılabilirliğe bölmek en kısa yoldu ama uzun duruşların yarattığı kuyruğu ve ikinci makinenin değerini gizler.
- Değerler yerleşimde değil simülasyon ayarında durur: arıza girmek yeni yerleşim sürümü açmaz, optimizasyon alternatifleri geçerli kalır.

## Sınırlar

- Bakım ekibi sınırsız varsayılır: aynı anda bozulan iki makine aynı anda tamir edilir. Ekip beklemesi tamir süresine yazılmalıdır.
- Forklift ve AGV bozulmaz; planlı bakım ve yıpranmayla artan arıza yoktur.
- Tamir ve yedek parça gideri maliyet hesabına girmez.
