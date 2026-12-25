# Senaryo maliyeti ve net kazanç

Soru: "Operatör mü ekleyeyim, makine mi alayım, yerleşimi mi değiştireyim?" sorusunun para cinsinden cevabı.
Hesap `backend/analytics/scenario_costs.py` içindedir; ekran, rapor, API ve asistan aynı sonucu gösterir.

## Girdiler (`CostConfig`, projeye kaydedilir)

| Girdi | Birim | Ne zaman gerekir |
|---|---|---|
| Operatör | TRY/saat | Operatör sayısı değişiyorsa |
| Forklift, AGV | TRY/saat | O aracın sayısı değişiyorsa (kira veya amortisman, sürücü, bakım) |
| Ek makine | TRY/adet, istasyon başına | O istasyona makine ekleniyorsa (satın alma ve kurulum) |
| İstasyon taşıma | TRY/istasyon | Yerleşim değişiyorsa |
| Taşıma duruşu | saat | Yerleşim değişiyorsa; taşıma boyunca üretimin durduğu toplam süre |
| Ürün başına katkı payı | TRY/adet | Net kazanç ve geri ödeme için; satış fiyatı eksi ürün başına değişen maliyet |
| Yol maliyeti | TRY/m, araç başına | İsteğe bağlı; yalnız enerji ve aşınma. Ücret ve kira saatlik alana yazılır, yoksa iki kez sayılır |
| Günlük çalışma | saat | Geri ödemeyi iş gününe çevirmek için (varsayılan 8) |

Boş alan 0 değildir. Girilmeyen bir maliyete bağlı sonuç hesaplanmaz ve hangi girdinin eksik olduğu yazılır.
Demo projede bu alanlar boştur; yalnız yol maliyeti varsayımsal değerle gelir (forklift 0,02 TRY/m, operatör 0).

Yol maliyeti sonucu kolayca çevirir. 0,20 TRY/m küçük görünür ama 2,5 m/s hızdaki forklift için saatte 1.800 TRY demektir;
katkı payı 150 TRY iken demodaki yeni yerleşimin net kazancını saatte 127'den 314 TRY'ye çıkarır. Bu yüzden notlarda, girilen
değerin bir saatlik harekete karşılığı yazar.

## Hesap

Her tekrar `i` için (mevcut durum ve senaryo aynı seed'le koşar):

    net_i = katkı payı x (verim_senaryo_i - verim_mevcut_i)
            - toplam(eklenen kaynak x saatlik maliyeti)
            - (yol maliyeti_senaryo_i - yol maliyeti_mevcut_i)

- Net kazanç, `net_i` değerlerinin ortalaması ve eşleştirilmiş %95 t aralığıdır. Aralık sıfırı içeriyorsa sonuç "belirsiz"dir.
- Yol maliyeti, tekrardaki yüklü ve boş mesafenin araç başına metre maliyetiyle çarpımıdır (`SimResult.replication_resources`).
- Tek seferlik maliyet = eklenen makine x fiyatı + taşınan istasyon x taşıma maliyeti + duruş süresi x mevcut verim x katkı payı.
- Geri ödeme (iş günü) = tek seferlik maliyet / (net kazanç x günlük çalışma). Yalnız net kazanç anlamlı biçimde artıysa verilir;
  aralığı, net kazanç aralığının uçlarından gelir.
- Katkı payı girilmediyse başabaş katkı payı verilir: saatlik ek maliyet / ek üretim.
- Yerleşimin iki koşu karşılaştırmasındaki (raporun 11. bölümü) geri ödemesi, yalnız birebir o yerleşim senaryo olarak denendiyse yazılır.
- **Ek yatırımın karşılığı:** büyük bir senaryo, içindeki en kazançlı küçük senaryoyla da karşılaştırılır. "+1 operatör, +1 makine"
  mevcut duruma göre kendini ödüyor görünebilir ama kazancın çoğu operatörden geliyorsa makine parasını çıkarmaz.

## Neden böyle

- **Seçilen:** maliyetler projede durur, sonuç kayıtlı deneyden anında hesaplanır. Ücreti değiştirince simülasyon yeniden çalışmaz.
- Maliyetleri deneyin içine kaydetmek, her fiyat değişikliğinde yeniden koşu isterdi.
- Yalnız ürün başına maliyet vermek daha basitti ama "bu yatırım kendini öder mi" sorusunu cevaplamazdı.

## Sınırlar

- Ek üretimin satılabildiği varsayılır.
- Aralık yalnız simülasyondaki rastgeleliği içerir, girilen maliyetlerin belirsizliğini içermez.
- Ek makinenin enerji ve bakım gideri, çıkarılan makinenin satış değeri, vergi, faiz ve enflasyon hesaba katılmaz.
- Arıza değerleri girildiyse kaybedilen üretim net kazanca girer, tamir ve yedek parça gideri girmez.
- Birden çok ürün varsa tek bir ortalama katkı payı kullanılır.
