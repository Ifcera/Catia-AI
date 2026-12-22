# Devam notları (2026-12-22)

Önceki plandaki her şey (blueprint araçları, çalışma modu, İncele, parametrik parça + kütüphane, düzenleme, teknik resim,
sınav seti, uyumluluk testi) yapıldı; ayrıntılar CHANGELOG "Unreleased" bölümünde.

## Bilinen eksikler
- Teknik resim: ölçüler parçaya bağlı değil; kesit görünüşü, tolerans ve yüzey işareti yok; eğik deliklerin yeri ölçülmüyor.
- İncele: en fazla 150 ölçü gösterir; eğik ve serbest yüzeylerde yalnız harf ve çap var.
- Dizi ile çoğaltılmış **pad** kopyalarının yan yüzlerinde dış yön hâlâ tahmin olabilir (kenar adları komşuyu içermiyor).
- Var olan parçayı düzenleme: feature sırası değiştirme ve sketch profilini yeniden çizme yok.
- Blueprint: yalnız yan + üst görünüş okunur; ön/arka çizimler elle kullanılır.
- Uyumluluk yalnız R20'de denendi; başka sürüm raporu bekleniyor.

## Yayın öncesi
- exe yeniden derlenmeli, sürüm numarası ve CHANGELOG başlığı güncellenmeli.
