# Bekçi ve aracı kurulumu (bir kez, yaklaşık 10 dakika)

Google hesabında çalışan tek bir betik iki iş yapar:

- **Bekçi:** 15 dakikada bir bakar. Senkron durduysa yeniden başlatır, yarıda kalan "Hazırlandı" / "Teslim Alındı" işlemini bir kez daha dener ("Vazgeç" dediğine dokunmaz). Veri yine de 3 saatten fazla güncellenmezse haber verir.
- **Aracı:** Telefonun isteklerini GitHub'a iletir. GitHub anahtarı burada durur, telefona yalnızca uygulama şifresi girilir.

**Uygulama seni buraya gönderdiyse:**

- **"Bağlantı izni yenilenmeli":** 1. bölümdeki gibi yeni bir GitHub anahtarı al, `GITHUB_TOKEN` özelliğine yaz ve **kur**'u yeniden çalıştır (2. bölüm, 3. ve 4. adım).
- **"Otomatik kontrol çalışmıyor":** **kur**'u yeniden çalıştır (2. bölüm, 4. adım).

**Başlamadan:** uygulamanın yeni sürümü yayınlanmış olmalı. Telefonda uygulamayı kapatıp aç, güncelleme uyarısı çıkarsa **Şimdi Güncelle**'ye bas. Menüde **Ayarlar** varsa hazırsın; eski sürümde yoktur ve 4. bölüm yapılamaz.

İlk üç bölümü bilgisayarda yap. Anahtarı ve şifreyi koda, GitHub'a ya da bir sohbete yazma; yalnızca aşağıdaki özellik alanlarına gir.

## 1. GitHub anahtarı
1. https://github.com/settings/personal-access-tokens/new adresini aç. **Token name:** `quietvox-araci`.
2. **Expiration:** seçebildiğin en uzun süre. Bitmesine 14 günden az kalınca bekçi haber verir.
3. **Repository access:** Only select repositories → `qv-takip-b5d52d35`.
4. **Repository permissions:** **Actions** ve **Secrets** izinlerini ekle. İkisini de **Read-only**'den **Read and write**'a çevir.
5. **Generate token**'a bas ve anahtarı kopyala. Anahtar bir kez gösterilir; 2. bölüm bitene kadar sayfayı kapatma.

## 2. Google betiği
1. https://script.google.com adresinde **Yeni proje** aç, adını "Quietvox bekçi" yap.
2. Bu klasördeki `Code.gs` dosyasını Not Defteri ile aç, tamamını kopyala (Ctrl+A, Ctrl+C). Sayfadaki örnek kodu sil, bunu yapıştır ve kaydet (Ctrl+S).
3. Soldaki dişli **Proje Ayarları → Komut dosyası özellikleri** bölümüne ekle ve kaydet:

| Özellik | Değer |
|---|---|
| `GITHUB_TOKEN` | 1. bölümdeki anahtar |
| `UYGULAMA_SIFRESI` | Senin belirleyeceğin, en az 12 karakterlik yeni bir şifre |
| `NTFY_TOPIC` | (isteğe bağlı) ntfy kanalının adı |

4. **Düzenleyici**'ye dön, üstteki işlev listesinden **kur**'u seç, **Çalıştır**'a bas ve izinleri ver. "Google bu uygulamayı doğrulamadı" derse **Gelişmiş → Quietvox bekçi projesine git**; betik senin. İzinlerin yanında kutular çıkarsa **hepsini işaretle**; biri eksik kalırsa kurulum tamamlanmaz.
5. E-postana "Quietvox bekçi kuruldu" gelmeli. Gelmediyse alttaki günlükte kırmızı yazıya bak, düzeltip **kur**'u yeniden çalıştır:

| Günlükte yazan | Yapılacak |
|---|---|
| en az 12 karakter olmalı | `UYGULAMA_SIFRESI` özelliğine daha uzun bir şifre yaz |
| "Read and write" olmalı | GitHub'da **Settings → Developer settings → Fine-grained tokens**'tan anahtarı aç; 1. bölümün 3. ve 4. adımındaki depo ile izinleri düzelt (anahtar aynı kalır) |
| GITHUB_TOKEN çalışmıyor | Anahtarı baştan sona yeniden kopyala |
| GitHub şu an yanıt vermiyor | GitHub'da geçici sorun var, anahtarın bozuk değil; birkaç dakika sonra yeniden dene |
| Authorization is required, permissions are not sufficient ya da Hiçbir bildirim gönderilemedi | Google izinlerinden biri eksik olabilir; **kur**'u yeniden çalıştır, izin ekranı çıkarsa bütün kutuları işaretle |

## 3. Aracıyı aç
1. **Dağıt → Yeni dağıtım**; dişliden **Web uygulaması**'nı seç.
2. **Şu kullanıcı olarak yürüt:** Ben. **Erişimi olanlar:** Herkes ("Google hesabı olan herkes" DEĞİL; telefon bağlanamaz). Şifreyi bilmeyen hiçbir şey yapamaz.
3. **Dağıt**'a bas ve `/exec` ile biten adresi kopyala.
4. Adresi gizli pencerede aç: "Quietvox aracı çalışıyor." yazmalı. Giriş sayfası çıkarsa 2. adımdaki erişim yanlıştır.

## 4. Telefon
1. `/exec` ile biten uzun adresi telefona geçir: kendine e-posta ya da mesaj at, telefonda kopyala. Adres gizli değildir. Şifreyi böyle gönderme, telefonda elle yaz.
2. Uygulamada **Menü → Ayarlar → Telefon Bağlantısı**: adresi ve uygulama şifresini gir, **Bağlan ve dene**'ye bas. "Telefon bağlandı ✓" yazmalı.
3. Kullandığın bütün telefonlar bağlanınca eski GitHub anahtarını sil: GitHub'da **Settings → Developer settings → Fine-grained tokens**, eski anahtarın yanında **Delete**. Uygulama onu telefondan siler ama GitHub'da geçerli kalır. `quietvox-araci` anahtarına dokunma.

Adres `index.html` içindeki `RELAY_URL` sabitine yazılırsa telefonda yalnızca şifre sorulur.

## Sonradan
- **Anahtarı ya da şifreyi değiştirmek:** özellikteki değeri değiştir (şifre yine en az 12 karakter), sonra denetlemek için **kur**'u bir kez daha çalıştır. Yeniden dağıtım gerekmez. Şifre değiştiyse telefona da yenisini gir.
- **"Yanlış şifre deneniyor" bildirimi:** şifreyi az önce sen değiştirdiysen telefona yenisini gir; değilsen `UYGULAMA_SIFRESI` özelliğini değiştir.
- **Kodu değiştirmek:** kaydettikten sonra **Dağıt → Dağıtımları yönet → Düzenle → Yeni sürüm**. "Yeni dağıtım" açma, adres değişir.
- **Kapatmak:** **Tetikleyiciler** bölümünden `kontrol`'ü sil, **Dağıtımları yönet**'ten dağıtımı arşivle.
- **Test:** `test.html` dosyasına çift tıkla; en altta "HEPSİ GEÇTİ" yazmalı (sahte servislerle çalışır, gerçek bildirim göndermez).
