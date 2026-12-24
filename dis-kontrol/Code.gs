/**
 * Quietvox bekçi + aracı. Google Apps Script üzerinde çalışır (kurulum: KURULUM.md).
 *
 * BEKÇİ (kontrol, 15 dakikada bir):
 *   - Senkron zinciri durduysa kendisi yeniden başlatır, takılan çalıştırmayı iptal eder,
 *     GitHub'ın hareketsizlikten kapattığı iş akışlarını açar.
 *   - Telefondan gönderilip yarıda kalan "Hazırlandı / Teslim Alındı" işlemini BİR kez yeniden dener
 *     (kullanıcı o siparişten vazgeçtiyse denemez).
 *   - Son sağlam veri 3 saatten eskiyse uyarır, 6 saatte bir tekrarlar, düzelince bildirir. Sağlam:
 *     durumu "ok" ya da en çok birkaç siparişinin ayrıntısı eksik (generated_at tek başına yetmez).
 *   - GitHub anahtarı geçersizleşirse ya da 14 günden az ömrü kaldıysa haber verir.
 *
 * ARACI (doPost): telefondaki uygulamanın GitHub'a gönderdiği istekleri uygulama şifresiyle kabul
 * eder. GitHub anahtarı yalnızca burada durur. Yalnızca aşağıdaki listede olan işlemler geçer.
 *
 * Bu dosya herkese açık depoda durur: anahtar, şifre ve kanal adını BURAYA YAZMA.
 * Komut dosyası özellikleri: GITHUB_TOKEN, UYGULAMA_SIFRESI (en az 12 karakter), NTFY_TOPIC (isteğe bağlı)
 */
var VERI_ADRESI = 'https://burakkayadev.github.io/qv-takip-b5d52d35/data.json';
var UYGULAMA_ADRESI = 'https://burakkayadev.github.io/qv-takip-b5d52d35/';
var GITHUB = 'https://api.github.com/repos/burakkayadev/qv-takip-b5d52d35';
var DAKIKA_MS = 60 * 1000;
var SAAT_MS = 60 * DAKIKA_MS;
var ESIK_SAAT = 3;            // uyarı eşiği
var TEKRAR_SAAT = 6;          // uyarı tekrarı
var ONARIM_ESIK_DK = 75;      // sağlıklı döngüde veri en çok ~55 dk yaşlanır
var TAKILMA_DK = 75;          // senkron + 20 dk bekleme + yeniden denemeler en çok ~60 dk sürer
var ONARIM_ARA_DK = 40;       // senkronu yeniden başlattıktan sonra sonucu bu kadar beklenir
var ISLEM_TEKRAR_SAAT = 2;    // yarıda kalan işlem en çok bu kadar sonra yeniden denenir
var ANAHTAR_UYARI_GUN = 14;
var EN_KISA_SIFRE = 12;
var YANLIS_SIFRE_SINIRI = 300; // saatte; şifresi eskimiş telefon kendi başına saatte ~100 kez dener

/* ==== KURULUM ==== */

/** Elle çalıştırılır (yinelemek zararsız): ayarları denetler, zamanlayıcıyı kurar, deneme bildirimi gönderir. */
function kur() {
  // Google izinleri tek tek seçtirir; biri verilmediyse çalışma burada durur ve izin ekranı yeniden açılır
  ScriptApp.requireAllScopes(ScriptApp.AuthMode.FULL);
  if (uygulamaSifresi_().length < EN_KISA_SIFRE) {
    throw new Error('UYGULAMA_SIFRESI özelliği en az ' + EN_KISA_SIFRE + ' karakter olmalı.');
  }
  var deneme = yanitVarsa_(github_('get', '/actions/workflows/sync.yml'));
  if (deneme.kod !== 200) {
    throw new Error('GITHUB_TOKEN çalışmıyor (HTTP ' + deneme.kod + '). Anahtarı ve izinlerini kontrol et.');
  }
  // Yalnız okuma izinli ya da başka depoya ait anahtar yukarıdaki denemeyi geçer (depo herkese açık) ama hiçbir
  // işlemi başlatamaz: gerçek bir senkron başlatılır. 422: iş akışı kapalı; aşağıdaki kontrol() açar.
  var baslat = yanitVarsa_(github_('post', '/actions/workflows/sync.yml/dispatches', { ref: 'main' }));
  if (baslat.kod !== 204 && baslat.kod !== 200 && baslat.kod !== 422) {
    throw new Error('GITHUB_TOKEN iş başlatamıyor (HTTP ' + baslat.kod + '). Anahtarda doğru depo seçili, "Actions" izni "Read and write" olmalı.');
  }
  var gizli = yanitVarsa_(github_('get', '/actions/secrets/public-key'));
  if (gizli.kod !== 200) {
    throw new Error('GITHUB_TOKEN şifre güncelleyemiyor (HTTP ' + gizli.kod + '). Anahtarda "Secrets" izni "Read and write" olmalı.');
  }
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'kontrol') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('kontrol').timeBased().everyMinutes(15).create();
  bildir_('Quietvox bekçi kuruldu', 'Deneme bildirimi. Senkron durursa kendiliğinden başlatılacak; veri ' +
    ESIK_SAAT + ' saatten fazla güncellenmezse buradan haber gelecek.', 'default');
  kontrol();
}

/** 5xx ve istek sınırı anahtar hakkında bir şey söylemez: kurulum, denenmemiş anahtarla "tamam" demeden durur. */
function yanitVarsa_(yanit) {
  if (yanit.kod !== 429 && yanit.kod < 500) return yanit;
  throw new Error('GitHub şu an yanıt vermiyor (HTTP ' + yanit.kod + '). Birkaç dakika sonra kur\'u yeniden çalıştır.');
}

/* ==== BEKÇİ ==== */

/** Zamanlayıcının çağırdığı işlev. */
function kontrol() {
  var kayit = PropertiesService.getScriptProperties();
  var simdi = Date.now();
  var sonuc = veriyiOku_();
  kayit.setProperty('SON_KONTROL', String(simdi));

  if (sonuc.saglam) kayit.setProperty('SON_SAGLAM', String(sonuc.zaman));
  var sonSaglam = Number(kayit.getProperty('SON_SAGLAM'));
  if (!sonSaglam) {
    // Henüz hiç sağlam veri görülmedi: süreyi şimdi başlat
    sonSaglam = simdi;
    kayit.setProperty('SON_SAGLAM', String(simdi));
  }
  var yas = (simdi - sonSaglam) / SAAT_MS;
  console.log('Son sağlam veri ' + yas.toFixed(1) + ' saat önce. ' + (sonuc.neden || 'Durum: ok'));

  // Önce uyarı: GitHub yanıt vermezse onarım, betiğin 6 dakikalık süre sınırında yarıda kesilebilir.
  // Biri hata verse de diğeri yapılır.
  try {
    uyar_(kayit, simdi, sonSaglam, sonuc);
  } finally {
    try {
      onar_(kayit, simdi, yas, sonuc);
    } catch (hata) {
      console.error('Onarım yapılamadı: ' + hata.message);
    }
  }
}

function uyar_(kayit, simdi, sonSaglam, sonuc) {
  var yas = (simdi - sonSaglam) / SAAT_MS;
  var sonUyari = Number(kayit.getProperty('SON_UYARI'));
  if (yas > ESIK_SAAT) {
    if (sonUyari && simdi - sonUyari < TEKRAR_SAAT * SAAT_MS) return;
    var onarim = Number(kayit.getProperty('SON_ONARIM'));
    bildir_('Quietvox verisi güncellenmiyor',
      'Son sağlam veri: ' + tarih_(sonSaglam) + ' (' + Math.floor(yas) + ' saat önce).\n' +
      'Neden: ' + (sonuc.neden || 'Senkron durmuş görünüyor.') + '\n' +
      (onarim > sonSaglam ? 'Senkronu ' + tarih_(onarim) + ' itibarıyla yeniden başlattım ama düzelmedi.\n' : '') +
      'Uygulamadaki siparişler eski olabilir; Quietvox portalından kontrol et.', 'high');
    // Bildirim hiç gitmediyse bildir_ hata verir, buraya gelinmez; sonraki turda yeniden denenir
    kayit.setProperty('SON_UYARI', String(simdi));
  } else if (sonUyari) {
    bildir_('Quietvox düzeldi', 'Veri yeniden güncelleniyor. Son veri: ' + tarih_(sonSaglam) + '.', 'default');
    kayit.deleteProperty('SON_UYARI');
  }
}

function onar_(kayit, simdi, yas, sonuc) {
  // Bu istek aynı zamanda anahtarın geçerliliğini sınar
  var liste = github_('get', '/actions/workflows?per_page=50');
  if (liste.kod === 200) {
    // Yalnızca GitHub'ın kendiliğinden kapattıkları; kullanıcının elle kapattığına dokunulmaz
    (liste.veri.workflows || []).forEach(function (w) {
      if (w.state === 'disabled_inactivity' && github_('put', '/actions/workflows/' + w.id + '/enable').kod === 204) {
        onarimYaz_(kayit, simdi, '"' + w.name + '" iş akışı yeniden açıldı');
      }
    });
    // Giriş hatasında yeniden denemek hesabı kilitleyebilir; kullanıcı zaten uyarılıyor
    if (!sonuc.girisHatasi) islemleriTamamla_(kayit, simdi);
    if (yas * 60 > ONARIM_ESIK_DK) zinciriBaslat_(kayit, simdi);
  }
  // En sonda: bildirimi gönderilemezse hata verir, onarımı engellemesin
  anahtariDenetle_(kayit, simdi, liste);
}

function zinciriBaslat_(kayit, simdi) {
  // Yalnızca başarılı başlatma sayılır: GitHub isteği geri çevirdiyse sonraki tur yeniden dener
  if (simdi - Number(kayit.getProperty('SON_ONARIM')) < ONARIM_ARA_DK * DAKIKA_MS) return;
  var yanit = github_('get', '/actions/workflows/sync.yml/runs?branch=main&per_page=10');
  if (yanit.kod !== 200) return;
  var acik = (yanit.veri.workflow_runs || []).filter(function (r) { return r.status !== 'completed'; });
  // Takılan çalıştırma, arkasında bekleyen yenisini de durdurur: yenisi olsa da iptal edilir
  var takilan = acik.filter(function (r) { return simdi - Date.parse(r.run_started_at || r.created_at) >= TAKILMA_DK * DAKIKA_MS; });
  takilan.forEach(function (r) { github_('post', '/actions/runs/' + r.id + '/cancel'); });
  // Sürmekte olan sağlıklı bir çalıştırma var: zincir yaşıyor, araya girme
  if (acik.length > takilan.length) return;
  var baslat = github_('post', '/actions/workflows/sync.yml/dispatches', { ref: 'main' });
  if (baslat.kod === 204 || baslat.kod === 200) {
    kayit.setProperty('SON_ONARIM', String(simdi));
    onarimYaz_(kayit, simdi, takilan.length ? 'Takılan senkron iptal edilip yeniden başlatıldı' : 'Duran senkron yeniden başlatıldı');
  }
}

/**
 * Yarıda kalan işlem: aynı siparişe daha yeni bir istek yoksa bir kez yeniden çalıştırılır. Zaten yapılmış
 * siparişler yeniden yazılmaz, yalnızca doğrulanır. Başlık action.yml'deki run-name'dir:
 * "delivered · <istek etiketi, yalnız harf> · 2000…:2026-12-25,… · 2026-12-25"
 */
function islemleriTamamla_(kayit, simdi) {
  var yanit = github_('get', '/actions/workflows/action.yml/runs?event=workflow_dispatch&per_page=100');
  if (yanit.kod !== 200) return;
  var birakilan = vazgecilen_(kayit);
  var gorulen = {};                       // yeniden eskiye gidilir: görülen sipariş = daha yeni istek var
  (yanit.veri.workflow_runs || []).forEach(function (r) {
    var siparisler = String(r.display_title || '').match(/\d{4,15}(?=:|\s|$)/g) || [];
    var yeniIstekVar = siparisler.some(function (id) { return gorulen[id]; });
    siparisler.forEach(function (id) { gorulen[id] = true; });
    var bozuk = r.status === 'completed' && (r.conclusion === 'failure' || r.conclusion === 'timed_out');
    if (!bozuk || yeniIstekVar || !siparisler.length || r.run_attempt > 1) return;
    var baslangic = Date.parse(r.created_at);
    if (simdi - baslangic > ISLEM_TEKRAR_SAAT * SAAT_MS) return;
    if (siparisler.some(function (id) { return birakilan[id] > baslangic; })) return;
    var tekrar = github_('post', '/actions/runs/' + r.id + '/rerun-failed-jobs');
    if (tekrar.kod === 201) {
      onarimYaz_(kayit, simdi, 'Yarıda kalan işlem yeniden denendi: ' + siparisler.slice(0, 3).join(', ') +
        (siparisler.length > 3 ? ' ve ' + (siparisler.length - 3) + ' sipariş daha' : ''));
    }
  });
}

/** Telefonda "Vazgeç" denen siparişler: {numara: vazgeçme zamanı}. İşi biten eski kayıtlar atılır. */
function vazgecilen_(kayit) {
  var liste = JSON.parse(kayit.getProperty('VAZGECILEN') || '{}');
  Object.keys(liste).forEach(function (no) {
    if (Date.now() - liste[no] > ISLEM_TEKRAR_SAAT * SAAT_MS) delete liste[no];
  });
  return liste;
}

function anahtariDenetle_(kayit, simdi, yanit) {
  var sorun = '';
  if (yanit.kod === 401 || yanit.kod === 403 || yanit.kod === 404) {
    sorun = 'GitHub anahtarı artık kabul edilmiyor (HTTP ' + yanit.kod + '). Telefondan işlem gönderilemez.';
  } else if (yanit.bitis) {
    var gun = Math.floor((yanit.bitis - simdi) / (24 * SAAT_MS));
    // Bitişin yalnızca günü bilinir: son gün -1, bir önceki gün 0 çıkar
    if (gun < ANAHTAR_UYARI_GUN) sorun = 'GitHub anahtarının süresi ' + (gun > 0 ? gun + ' gün sonra' : 'bugün ya da yarın') + ' doluyor.';
  }
  if (!sorun) {
    // 5xx anahtar hakkında bir şey söylemez: süren uyarı silinirse bir sonraki turda yeniden gönderilir
    if (yanit.kod === 200) kayit.deleteProperty('ANAHTAR_UYARI');
    return;
  }
  if (simdi - Number(kayit.getProperty('ANAHTAR_UYARI')) < 24 * SAAT_MS) return;
  bildir_('Quietvox anahtarı yenilenmeli', sorun + '\nYeni anahtarı Apps Script > Proje Ayarları > ' +
    'Komut dosyası özellikleri > GITHUB_TOKEN alanına yaz.', 'high');
  kayit.setProperty('ANAHTAR_UYARI', String(simdi));
}

function onarimYaz_(kayit, simdi, metin) {
  console.log('ONARIM: ' + metin);
  kayit.setProperty('ONARIM_NOTU', JSON.stringify({ zaman: simdi, metin: metin }));
}

function veriyiOku_() {
  try {
    var yanit = UrlFetchApp.fetch(VERI_ADRESI + '?t=' + Date.now(), { muteHttpExceptions: true });
    var kod = yanit.getResponseCode();
    if (kod !== 200) return { saglam: false, neden: 'Veri adresi HTTP ' + kod + ' döndürdü.' };
    var veri = JSON.parse(yanit.getContentText('UTF-8'));
    var zaman = Date.parse(veri.generated_at);
    if (isNaN(zaman)) return { saglam: false, neden: 'Veride geçerli bir tarih yok.' };
    // Birkaç siparişin ayrıntısı okunamadıysa liste yine tazedir; sayı büyükse gerçek bir arızadır
    var birkacAyrinti = veri.status === 'partial' && /^[1-5] etkinliğin detayı okunamadı\.$/.test(veri.status_message || '');
    if (veri.status !== 'ok' && !birkacAyrinti) {
      return { saglam: false, girisHatasi: veri.status === 'login_failed',
        neden: veri.status_message || 'Veri durumu: ' + veri.status };
    }
    return { saglam: true, zaman: zaman };
  } catch (hata) {
    return { saglam: false, neden: 'Veri okunamadı: ' + hata.message };
  }
}

/* ==== ARACI ==== */

var AKIS = '(action|sync|healthcheck|notify|backup|portal_audit)\\.yml';
var IZINLER = [
  ['get', new RegExp('^/actions/workflows/' + AKIS + '(/runs(\\?[\\w=&]*)?)?$')],
  ['post', new RegExp('^/actions/workflows/' + AKIS + '/dispatches$')],
  ['get', /^\/actions\/runs\/\d{1,20}\/jobs$/],
  ['get', /^\/actions\/secrets\/public-key$/],
  ['put', /^\/actions\/secrets\/(QV_PASS|QV_PASS_BACKUP)$/]
];

/** İstek: {sifre, yontem, yol, govde, istek}. Yanıt her zaman HTTP 200'dür; gerçek kod "kod" alanındadır. */
function doPost(e) {
  var sonuc;
  try {
    sonuc = araci_(JSON.parse(e.postData.contents));
  } catch (hata) {
    console.error('Aracı hatası: ' + hata.message);
    sonuc = { kod: 500, veri: { message: 'Aracı hatası' } };
  }
  return ContentService.createTextOutput(JSON.stringify({ kod: sonuc.kod, veri: sonuc.veri || null }))
    .setMimeType(ContentService.MimeType.JSON);
}

function doGet() {
  return ContentService.createTextOutput('Quietvox aracı çalışıyor.');
}

function araci_(istek) {
  var kayit = PropertiesService.getScriptProperties();
  var sifre = uygulamaSifresi_();
  if (sifre.length < EN_KISA_SIFRE || !ayni_(String(istek.sifre || ''), sifre)) {
    Utilities.sleep(1500);                // deneme yanılmayı yavaşlatır
    yanlisSifre_(kayit);
    return { kod: 401, veri: { message: 'Şifre yanlış' } };
  }
  if (istek.yol === '/durum') return { kod: 200, veri: durum_(kayit) };
  if (istek.yol === '/vazgec') return vazgec_(kayit, istek.govde);

  var yontem = String(istek.yontem || 'GET').toLowerCase();
  var yol = String(istek.yol || '');
  var izinli = IZINLER.some(function (i) { return i[0] === yontem && i[1].test(yol); });
  if (!izinli) return { kod: 400, veri: { message: 'Bu işleme izin yok' } };

  var govde = istek.govde || undefined;
  if (yontem !== 'post') return gizle_(github_(yontem, yol, govde));

  govde = { ref: 'main', inputs: (govde && govde.inputs) || {} };
  // Bağlantı koparsa telefon aynı isteği aynı numarayla yeniden yollar: ikinci kez çalıştırılmaz
  var no = /^[\w-]{8,64}$/.test(istek.istek || '') ? 'istek:' + istek.istek : '';
  var kilit = LockService.getScriptLock();
  kilit.waitLock(25000);
  try {
    var bellek = CacheService.getScriptCache();
    if (no && bellek.get(no)) return { kod: 204 };
    var yanit = gizle_(github_('post', yol, govde));
    if (no && (yanit.kod === 204 || yanit.kod === 200)) bellek.put(no, '1', 21600);
    return yanit;
  } finally {
    kilit.releaseLock();
  }
}

/** Bekçi, vazgeçilen siparişin o ana kadarki işlemini yeniden denemez; sonradan gönderilen yenisi etkilenmez. */
function vazgec_(kayit, govde) {
  var no = String((govde || {}).siparis || '');
  if (!/^\d{4,15}$/.test(no)) return { kod: 400, veri: { message: 'Sipariş numarası yanlış' } };
  var kilit = LockService.getScriptLock();
  kilit.waitLock(25000);                  // art arda iki "Vazgeç" birbirinin kaydını ezmesin
  try {
    var liste = vazgecilen_(kayit);
    liste[no] = Date.now();
    kayit.setProperty('VAZGECILEN', JSON.stringify(liste));
    return { kod: 204 };
  } finally {
    kilit.releaseLock();
  }
}

/** Yapıştırırken sona eklenen boşluk ya da satır sonu şifreden sayılmaz; telefon da kırparak gönderir. */
function uygulamaSifresi_() {
  return (PropertiesService.getScriptProperties().getProperty('UYGULAMA_SIFRESI') || '').trim();
}

/** Çok sayıda yanlış şifre günde bir kez haber verilir. Kilit yok: adresi bilen biri telefonu kilitleyebilirdi. */
function yanlisSifre_(kayit) {
  try {
    var bellek = CacheService.getScriptCache();
    var ad = 'yanlis:' + Math.floor(Date.now() / SAAT_MS);
    var sayi = (Number(bellek.get(ad)) || 0) + 1;
    bellek.put(ad, String(sayi), 3600);
    console.warn('Yanlış şifre (' + sayi + ')');
    // Haber gidemezse sınırın sonraki katında yeniden denenir; her yanlış şifrede denense günlük istek hakkı biterdi
    if (sayi % YANLIS_SIFRE_SINIRI || Date.now() - Number(kayit.getProperty('YANLIS_UYARI')) < 24 * SAAT_MS) return;
    bildir_('Quietvox aracısına yanlış şifre deneniyor', 'Bu saat içinde ' + sayi + ' yanlış deneme oldu.\n' +
      'Şifreyi az önce sen değiştirdiysen telefondaki uygulamada yenile: Menü > Ayarlar > Telefon Bağlantısı.\n' +
      'Sen değilsen Apps Script > Proje Ayarları > Komut dosyası özellikleri > UYGULAMA_SIFRESI değerini değiştir.', 'high');
    kayit.setProperty('YANLIS_UYARI', String(Date.now()));
  } catch (hata) {
    console.error('Yanlış şifre haberi verilemedi: ' + hata.message);
  }
}

/** Aracının kendi GitHub sorunu telefonda "şifre yanlış" gibi görünmesin. */
function gizle_(yanit) {
  if (yanit.kod === 401 || yanit.kod === 403 || yanit.kod === 404) {
    return { kod: 502, veri: { message: 'Aracının GitHub anahtarı çalışmıyor (HTTP ' + yanit.kod + ')' } };
  }
  return yanit;
}

function durum_(kayit) {
  var not = kayit.getProperty('ONARIM_NOTU');
  return {
    sonKontrol: Number(kayit.getProperty('SON_KONTROL')) || 0,
    sonSaglam: Number(kayit.getProperty('SON_SAGLAM')) || 0,
    uyari: Number(kayit.getProperty('SON_UYARI')) || 0,
    anahtarUyari: Number(kayit.getProperty('ANAHTAR_UYARI')) || 0,
    onarim: not ? JSON.parse(not) : null
  };
}

function ayni_(a, b) {
  var fark = a.length ^ b.length;
  for (var i = 0; i < b.length; i++) fark |= (a.charCodeAt(i) || 0) ^ b.charCodeAt(i);
  return fark === 0;
}

/* ==== ORTAK ==== */

/**
 * GitHub isteği; ağ hatası ve 5xx üç kez denenir. {kod, veri, bitis} döner, hata fırlatmaz.
 * POST da yinelenir: yanıtı kaybolan istek ulaşmışsa iş ikinci kez başlar ama zararsızdır (Quietvox'ta zaten
 * yapılmış sipariş yeniden yazılmaz); yinelenmezse uygulaması kapalı telefonun işlemi hiç gitmeyebilirdi.
 */
function github_(yontem, yol, govde) {
  var anahtar = (PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN') || '').trim();
  if (!anahtar) return { kod: 401 };
  var secenek = {
    method: yontem,
    headers: { Authorization: 'Bearer ' + anahtar, Accept: 'application/vnd.github+json' },
    muteHttpExceptions: true
  };
  if (govde) { secenek.contentType = 'application/json'; secenek.payload = JSON.stringify(govde); }
  var son = { kod: 503 };
  for (var i = 0; i < 3; i++) {
    if (i) Utilities.sleep(i * 1500);
    try {
      var yanit = UrlFetchApp.fetch(GITHUB + yol, secenek);
      son = { kod: yanit.getResponseCode() };
      if (son.kod >= 500) continue;
      var metin = yanit.getContentText('UTF-8');
      // GitHub istek sınırını da 403 ile bildirir; anahtar bozuk sanılmasın
      if (son.kod === 403 && /rate limit/i.test(metin)) son.kod = 429;
      son.veri = metin ? JSON.parse(metin) : null;
      var ust = yanit.getHeaders();
      Object.keys(ust).forEach(function (ad) {
        if (ad.toLowerCase() !== 'github-authentication-token-expiration') return;
        // "2027-01-31 10:00:00 UTC" ya da "2027-01-31 10:00:00 +0300"
        var gun = /^(\d{4}-\d{2}-\d{2})/.exec(ust[ad]);
        if (gun) son.bitis = Date.parse(gun[1] + 'T00:00:00Z');
      });
      return son;
    } catch (hata) {
      console.error('GitHub isteği başarısız: ' + hata.message);
    }
  }
  return son;
}

/** E-posta ve (tanımlıysa) ntfy. Biri bozulsa da diğeri gider; ikisi de giderilemezse hata verir. */
function bildir_(baslik, metin, oncelik) {
  var giden = 0;
  try {
    MailApp.sendEmail(Session.getEffectiveUser().getEmail(), baslik, metin + '\n\n' + UYGULAMA_ADRESI);
    giden++;
  } catch (hata) {
    console.error('E-posta gitmedi: ' + hata.message);
  }
  var kanal = PropertiesService.getScriptProperties().getProperty('NTFY_TOPIC');
  if (kanal) {
    try {
      // JSON gövdesi: Türkçe başlık HTTP üstbilgisinde bozulurdu
      var yanit = UrlFetchApp.fetch('https://ntfy.sh/', {
        method: 'post',
        contentType: 'application/json',
        payload: JSON.stringify({
          topic: kanal.trim(), title: baslik, message: metin,
          priority: oncelik === 'high' ? 4 : 3, click: UYGULAMA_ADRESI
        }),
        muteHttpExceptions: true
      });
      if (yanit.getResponseCode() !== 200) throw new Error('HTTP ' + yanit.getResponseCode());
      giden++;
    } catch (hata) {
      console.error('ntfy gitmedi: ' + hata.message);
    }
  } else {
    console.log('NTFY_TOPIC tanımlı değil; yalnızca e-posta gönderildi.');
  }
  if (!giden) throw new Error('Hiçbir bildirim gönderilemedi.');
}

function tarih_(ms) {
  return Utilities.formatDate(new Date(ms), 'Europe/Istanbul', 'dd.MM.yyyy HH:mm');
}
