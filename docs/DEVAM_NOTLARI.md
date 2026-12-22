# Devam notları — blueprint araçları ve çalışma modu (2026-11-17)

Kullanıcı isteği: Benim araba gövdesinde kullandığım üç hazırlık adımını asistana araç olarak eklemek ve arayüze
**çalışma modu** seçimi koymak (Otomatik / Hızlı / Derin). Asistan, seçime göre hazırlık yapıp yapmayacağını anlasın.
Kullanıcı token sıfırlanana kadar beklemeyi istedi; iş yarıda.

## Bitenler (henüz commit edilmedi)
- `catia_aibot/blueprint.py`:
  - `extract_vehicle(side, top, out_dir, wheelbase|length, step, window, tol)` eklendi. contours.json ve
    ov_side/ov_top bindirmelerini yazıyor; zoom için `sources` ve `pixels` alanlarını da kaydediyor.
  - `zoom_view(res, view, x_range, v_range, out, grid_mm)` eklendi: mm ızgaralı büyütme.
  - İkisi de doğrulandı: çıktı eski betikle birebir aynı; ızgara blueprint okumalarıyla hizalı.
- `scripts/blueprint_car.py` artık `extract_vehicle`'ı çağıran ince bir sarmalayıcı.
- `catia_aibot/expr.py`: güvenli ifade değerlendirici (AST beyaz listesi). **Yazıldı, henüz test edilmedi.**

## Yapılacaklar
1. **`catia_aibot/tools/blueprint_tools.py`** (CATIA'ya dokunmaz, `mutating=False`, `category="blueprint"`):
   - **`blueprint_contours`**
     - Girdi:
       - `side`, `top`: çalışma klasörüne göreli yollar, ör. `attachments/ek_….jpg`
       - ölçek: `wheelbase` ya da `length`
       - `out` klasörü (varsayılan `blueprint`)
       - `smooth`, `tol`
     - Dönüş: ölçek, ölçülen değerler, tekerler, eğri anahtarları + nokta sayıları; görsel olarak ov_side/ov_top.
   - **`blueprint_zoom`**
     - Girdi: `contours` dosyası, `view` side|top, `x_range` [mm], `v_range` (isteğe bağlı), `grid_mm` (varsayılan 50).
     - Dönüş: görüntü.
   - **`save_curves`**
     - Girdi:
       - `file` (varsayılan `blueprint/panels.json`)
       - `curves`: {ad: [[x,y,z]…]}
       - `plan_lines`: {ad: {points [[x,y]…], extend [önce, sonra], mirror_full}} — z = 0, kesici duvarlar için
       - `cut_planes`: {ad: x} — sabit x kesim çizgisi
     - Dosyada `curves3d` altına birleştirir.
   - **`section_family`**
     - Girdi:
       - `file`, `name`, `x_from`, `x_to`, `stations`, `spacing` (uniform|cosine)
       - `contours` (H/W/B değerleri ve h()/w()/b() fonksiyonları için)
       - `lines`: {ad: [[x,v]…]} → ad(x) fonksiyonu
       - `vars`: {ad: ifade}, sırayla değerlendirilir
       - `points`: [[y_ifade, z_ifade]…]
       - `full_width`: −y…+y simetrik
       - `guides`: nokta indeksleri → `<ad>_kilavuz<i>`
     - Çıktı anahtarları: `<ad>_kNN`.
     - Değişkenler: x, t, i, n, H, W, B, wb, rf, rr; `expr.FUNCS` fonksiyonları.
2. **`spline_curve`**: `source.key` son parçasında desen (`curves3d.kaput_k*`) → eşleşen tüm eğriler tek çağrıda,
   eğri adları anahtar adları olsun.
3. **Kayıt ve metin**: modülü `tools/__init__.py` içine ekle; `ui/labels.py`, `i18n.py` (EN); README araç sayısı.
4. **Ek dosya yolları**: kullanıcının yüklediği görsellerin çalışma klasörüne göreli yollarını mesaj başlığına ekle
   (`agent/claude_code.py::_user_line` ve `agent/loop.py::send`). Görseller zaten `<çalışma klasörü>/attachments/`
   altına kaydediliyor (`ui/window.py::_attach_dir`).
5. **Çalışma modu**:
   - Giriş satırına (Görünümü ekle / Seçimi ekle yanına) bir combo: Otomatik / Hızlı / Derin; QSettings `work_mode`.
   - Akış: `ctl.send(..., mode)` → `agent.send(..., mode)` → mesaj başlığında not.
   - `agent/skill_catia.md` içine "Çalışma modları" bölümü:
     - **Hızlı**: hazırlık yok, en az tur, yalnız gerekli ölçüm.
     - **Derin**: önce blueprint_contours → blueprint_zoom → save_curves / section_family, panel yöntemi, her adımda
       ölçüm ve görüntü.
     - **Otomatik**: işin ağırlığına göre asistan seçer — serbest yüzey / referans görselli / çok panelli iş → derin.
6. **Testler**:
   - Çevrimdışı: expr, `extract_vehicle` (sentetik çizim), `zoom_view`, `section_family`, `save_curves`,
     arayüz mod seçimi.
   - Sonra tüm takım (CATIA açıkken).

## Ayrıca açık kalanlar
- Montaj testi `test_constraints_seat_pin_in_hole_and_check` tam koşularda arada bir düşüyor (tek başına geçiyor).
- Panel gövdede burun ve arka tampon yapılmadı (kullanıcı "daha fazla yapmana gerek yok" dedi).
- Hiçbir şey commit edilmedi.
