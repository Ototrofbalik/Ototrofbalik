# Tasarım sistemi

Kaynak: kullanıcının verdiği "Design System Inspired by Tesla" belgesi. İlke: arayüz geri çekilir, ürün konuşur. Bizde ürün araba değil,
**kullanıcının fabrikası**. Tesla adı, logosu, fotoğrafı veya yazı tipi dosyası KULLANILMAZ; yalnız görsel ilkeler uyarlanır.

Renk/yazı/yarıçap: `backend/theme.py` (tek kaynak) ve `.streamlit/config.toml`. "Universal Sans" lisanslıdır: ad yığında durur, dosyası
dağıtılmaz; yoksa sistem yazı tipine düşer.

## Kurallar
- Beyaz zemin. Gölge, gradyan, desen, emoji, büyük harf dönüşümü YOK. Kart kenarlığı yok; ayrım boşlukla, gerekirse tek `CLOUD` çizgi.
- Ağırlık yalnız 400 ve 500. Harf aralığı normal. En büyük yazı 40 px (yalnız kahraman başlık). Gövde ve arayüz 14 px, bölüm başlığı 17 px.
- Vurgu yalnız mavi (`BLUE`): ekranda TEK birincil düğme. En çok iki düğme yan yana; diğer eylemler metin bağlantısı görünümünde (type="tertiary").
- Düğme: 40 px yükseklik, 4 px yarıçap, geçiş 0.33s yalnız renk; ölçek/kayma animasyonu yok. Görünür klavye odağı (2 px BLUE) zorunlu.
- `FOG` gövde metninde kullanılmaz (kontrast). `prefers-reduced-motion` gözetilir.
- Metin: cümle düzeni, düz fiiller. Sayfa ve üst eylem adları master prompt'taki gibi kalır (Dashboard … Settings, Run Simulation, Optimize, Export Report).

## Bilinçli sapmalar
- **Kırmızı (`ALERT`)**: çakışma/geçersiz layout, darboğaz, tutarsızlık, kötüleşen KPI. Mühendislik uyarısı estetik için gizlenmez.
- **Yoğun sayfalar**: tek ekranda tek mesaj kuralı yalnız Dashboard kahramanında geçerli; analiz sayfaları tablo ve grafik taşır.
- **Arıza** sonuç grafiklerinde gri (`FOG`) bölümdür; kırmızı darboğaza ayrılmıştır. Dijital ikizde bozuk makine taralı ve "arızalı" etiketlidir (yalnız renge güvenilmez).
- **Veri renkleri** mavi/gri tek ton ölçekler (`SEQ_BLUE`, `SEQ_GRAY`); araçlar renk + çizgi biçimi + etiketle ayrışır (yalnız renge güvenilmez).

## Yerleşim
```
FactoryFlow      Dashboard  Layout Designer  Process Flow … Settings            <- 11 metin sekmesi, zeminsiz
Proje ▾   Senaryo ▾                    [Run Simulation] [Optimize]  Export Report   <- bağlam satırı (Dashboard'da düğmesiz)

DASHBOARD: ortalanmış proje adı 40px, altında tek satır durum
           izometrik fabrika (gerçek layout verisinden, tam genişlik)
           [Run Simulation] [Optimize]
           4 ölçüm (kartsız, büyük sayı + küçük ad)  -> kaydırınca ayrıntılar
DİĞER SAYFALAR: sola dayalı 28px başlık, tam genişlik içerik
                                                                 | Asistan paneli (yalnız açıkken)
[ Bir soru sorun: "Bu tesisi analiz et"                      ➤ ]   <- alta sabit sohbet çubuğu
```
Sağ asistan paneli (master prompt gereği) korunur ama varsayılan KAPALI; soru gönderilince veya "Asistan" anahtarıyla açılır. İçindekiler:
Gemini durumu, sohbet, önerilen eylemler, bekleyen onaylar, araç geçmişi. Bekleyen onay varsa panel kapalıyken de görünür uyarı çıkar.
Dar ekran: menü yatay kayar, düğmeler alt alta, tek sütun. Saatlik ısı haritalarında hücre yazısı gizlenir (sığmaz, üst üste biner); değer dokununca görünür.
Örnek/varsayımsal veri etiketi her sayfada görünür kalır (sakin tek satır metin), dürüstlük notları kaldırılmaz.
