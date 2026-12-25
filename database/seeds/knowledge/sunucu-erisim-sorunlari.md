# Sunucu erişim sorunları

Bu doküman "sunucuma erişemiyorum" ve "bağlantı hatası alıyorum" bildirimlerinde izlenecek adımları anlatır.

## İlk kontroller

Önce kullanıcının VPN bağlantısını doğrulayın. VPN kapalıysa kurum içi sunuculara erişilemez. VPN açıksa sunucunun izleme durumuna bakın.

## Sunucu ayakta ama erişilemiyor

Sunucu ayakta olduğu halde bağlantı kurulamıyorsa en sık neden ağ arayüzünün kapanmasıdır. İzleme ekranında network servisi "down" görünür. Çözüm, ilgili sunucuda network servisini yeniden başlatmaktır. İşlem yaklaşık 20 saniye sürer ve açık oturumlar düşer.

## Yetki

Üretim sunucularında servis yeniden başlatma işlemi her zaman operatör onayı gerektirir. Onay alınmadan yeniden başlatma yapılmaz.

## Yükseltme

Yeniden başlatma sorunu çözmezse altyapı ekibine P2 öncelikli kayıt açın. Üretim ortamında birden fazla sunucu etkileniyorsa kayıt P1 olmalıdır.
