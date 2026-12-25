"""Tarayıcıda uçtan uca: IT Service Desk senaryosu + boş projeden production akışı.

Önkoşul: DEMO_MODE=true API/worker, demo model ve `python -m ailon.seed demo`; konsol :3000'de.
    AILON_ADMIN_PASSWORD=... python tests/e2e/console_e2e.py [ekran_görüntüsü_dizini]
"""
import asyncio
import os
import sys
from pathlib import Path

from playwright.async_api import async_playwright, expect

BASE, PW = os.environ.get("CONSOLE_URL", "http://localhost:3000"), os.environ["AILON_ADMIN_PASSWORD"]
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else None
CHROME = os.environ.get("CHROME_PATH")


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        ctx = await b.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR", timezone_id="Europe/Istanbul")
        g, errors = await ctx.new_page(), []
        g.on("pageerror", lambda e: errors.append(str(e)))
        g.on("dialog", lambda d: asyncio.create_task(d.accept()))
        g.set_default_timeout(12000)
        expect.set_options(timeout=10000)

        async def shot(name):
            if OUT:
                OUT.mkdir(parents=True, exist_ok=True)
                await g.wait_for_timeout(500)
                await g.screenshot(path=str(OUT / f"{name}.png"))

        async def step(text):
            print("✓", text)

        async def failure_shot():
            if OUT:
                await g.screenshot(path=str(OUT / "hata.png"))
        try:
            await flow(g, ctx, shot, step, errors)
        except Exception:
            await failure_shot()
            raise
        await b.close()
        print("tamam")


async def flow(g, ctx, shot, step, errors):
        # adımlar tek oturumda, sırayla
        # 1 yanlış ve doğru giriş
        await g.goto(BASE + "/login")
        await g.get_by_label("E-posta").fill("yonetici@ornek.com.tr")
        await g.get_by_label("Parola").fill("yanlis-parola-1")
        await g.get_by_role("button", name="Oturum aç").click()
        await expect(g.locator(".note.bad")).to_contain_text("hatalı")
        await g.get_by_label("Parola").fill(PW)
        await g.get_by_role("button", name="Oturum aç").click()
        await g.wait_for_url(BASE + "/")
        await step("giriş")

        # 2 Stüdyoda senaryo: soru → sunucu adı → tool'lar → onay → sonuç
        await g.get_by_label("Proje", exact=True).select_option(label="IT Destek")
        await g.get_by_role("link", name="Agent'lar").click()
        await g.locator(".table a", has_text="IT Support Agent").click()
        box = g.get_by_label("Deneme alanı").get_by_label("Mesaj")
        await box.fill("Sunucuma erişemiyorum, bağlantı hatası alıyorum.")
        await box.press("Enter")
        play = g.get_by_label("Deneme alanı")
        await expect(play.get_by_text("sunucunun adını yazar mısınız")).to_be_visible()
        await expect(play.get_by_role("link", name="İzi gör")).to_have_count(1)
        await box.fill("srv-app-02")
        await box.press("Enter")
        await expect(play.get_by_role("button", name="Onayla")).to_be_visible()
        await shot("01-studyo-onay")
        await play.get_by_role("button", name="Onayla").click()
        await expect(play.get_by_text("Sunucu artık erişilebilir durumda")).to_be_visible()
        await expect(play.get_by_role("link", name="İzi gör")).to_have_count(2)
        await shot("02-studyo-sonuc")
        await step("onaylı işlem uçtan uca")
        await play.get_by_role("link", name="İzi gör").last.click()
        await expect(g.get_by_text("Zaman çizelgesi")).to_be_visible()
        await expect(g.get_by_role("button", name="restart_service").first).to_be_visible()
        await shot("03-trace")
        await step("trace")

        # 3 Talimat düzenle → sürüm → yayınla → geri al
        await g.goto(BASE + "/agents")
        await g.locator(".table a", has_text="HR Assistant").click()
        t = g.locator("textarea[aria-label=Talimat]")
        await t.fill(await t.input_value() + "\nYanıtı en fazla üç cümle tut.")
        await g.get_by_role("button", name="Yeni sürüm olarak kaydet").click()
        await expect(g.get_by_text("v2 kaydedildi")).to_be_visible()
        await g.get_by_role("button", name="Yayınla", exact=True).click()
        await g.get_by_role("dialog").get_by_role("button", name="Yayınla").click()
        await expect(g.get_by_text("v2 yayında")).to_be_visible()
        await g.get_by_role("tab", name="Sürümler").click()
        await g.get_by_role("button", name="Farkı gör").click()
        await expect(g.get_by_text("+ Yanıtı en fazla üç cümle tut.")).to_be_visible()
        await shot("04-surum-farki")
        await g.get_by_role("dialog").get_by_role("button", name="Kapat").last.click()
        await g.get_by_role("button", name="Önceki sürüme dön").click()
        await expect(g.get_by_text("v1 yayında")).to_be_visible()
        await step("sürüm, yayın, geri alma")

        # 4 Gelen kutusu: devral, yanıtla, geri ver
        await g.goto(BASE + "/conversations")
        await g.locator(".conv").nth(3).click()
        await g.get_by_role("button", name="Devral").click()
        await g.get_by_label("Yanıt", exact=True).fill("Merhaba, ben Selin. Konuya bakıyorum.")
        await g.get_by_role("button", name="Gönder").click()
        await expect(g.locator(".msg.human").last).to_contain_text("ben Selin")
        await g.get_by_role("button", name="Özetle").click()
        await expect(g.get_by_role("button", name="Yeniden özetle")).to_be_visible()
        await shot("05-gelen-kutusu")
        await g.get_by_role("button", name="Agent'a geri ver").click()
        await expect(g.get_by_role("button", name="Devral")).to_be_visible()
        await step("human handoff")

        # 5 Workflow çalıştır ve onayla
        await g.goto(BASE + "/workflows")
        await g.locator(".table a", has_text="Sunucu erişim olayı").click()
        await g.get_by_role("button", name="Dene").click()
        await g.get_by_label("Girdi (JSON)").fill('{"hostname": "srv-app-03"}')
        await g.get_by_role("button", name="Çalıştır", exact=True).click()
        await expect(g.locator(".props").get_by_role("button", name="Onayla")).to_be_visible()
        await shot("06-workflow-onay")
        for _ in range(2):  # onay node'u + tool'un kendi onayı
            await g.locator(".props").get_by_role("button", name="Onayla").click()
            await g.wait_for_timeout(1800)
        await expect(g.locator(".props").get_by_text('"son_durum": true')).to_be_visible()
        await shot("07-workflow-bitti")
        await step("workflow")

        # 6 Boş proje: kurulum adımları → model → agent → test → yayın → kanal
        await g.goto(BASE + "/projects")
        await g.get_by_role("button", name="Proje oluştur").click()
        await g.get_by_role("dialog").get_by_label("Ad", exact=True).fill("Müşteri Hizmetleri")
        await g.get_by_role("dialog").get_by_role("button", name="Oluştur").click()
        await expect(g.get_by_label("Proje", exact=True)).to_contain_text("Müşteri Hizmetleri")
        await g.get_by_role("link", name="Genel bakış").click()
        await expect(g.get_by_text("Modelinizi bağlayın")).to_be_visible()
        await shot("08-kurulum")
        await g.get_by_role("link", name="Model bağla").click()
        await g.get_by_role("button", name="Model bağla").first.click()
        await g.get_by_role("dialog").get_by_label("Adres").fill(os.environ.get("LLM_URL", "http://localhost:9900/v1"))
        await g.get_by_role("dialog").get_by_role("button", name="Bağla").click()
        await expect(g.get_by_text("Sağlıklı")).to_be_visible()
        await g.get_by_role("link", name="Bilgi ve hafıza").click()
        await g.get_by_role("button", name="Bilgi tabanı oluştur").first.click()
        await g.get_by_role("dialog").get_by_label("Ad", exact=True).fill("Kargo ve iade")
        await g.get_by_role("dialog").get_by_role("button", name="Oluştur").click()
        await g.locator("input[type=file]").set_input_files({"name": "iade.txt", "mimeType": "text/plain", "buffer": "İade süresi teslimden itibaren 14 gündür. İade kargosu bütün siparişlerde ücretsizdir.".encode()})
        await expect(g.get_by_text("Hazır", exact=True)).to_be_visible()
        await g.get_by_role("link", name="Agent'lar").click()
        await g.get_by_role("button", name="Agent oluştur").first.click()
        await g.get_by_role("dialog").get_by_text("Customer Support Agent").click()
        await shot("09-agent-olustur")
        await g.get_by_role("dialog").get_by_role("button", name="Oluştur", exact=True).click()
        await g.wait_for_url("**/agents/*-*")
        await g.get_by_role("tab", name="Bilgi ve hafıza").click()
        await g.get_by_role("switch", name="Kargo ve iade").click()
        await g.get_by_role("button", name="Yeni sürüm olarak kaydet").click()
        await expect(g.get_by_text("v2 kaydedildi")).to_be_visible()
        box = g.get_by_label("Deneme alanı").get_by_label("Mesaj")
        await box.fill("İade süresi kaç gün?")
        await box.press("Enter")
        await expect(g.get_by_label("Deneme alanı").get_by_text("14 gündür")).to_be_visible()
        await g.get_by_role("button", name="Yayınla", exact=True).click()
        await g.get_by_role("dialog").get_by_role("button", name="Yayınla").click()
        await expect(g.get_by_text("v2 yayında")).to_be_visible()
        await g.get_by_role("link", name="Kanallar").click()
        await g.get_by_role("button", name="Kanal ekle").first.click()
        d = g.get_by_role("dialog")
        await d.locator(".field", has_text="Agent").locator("select").select_option(label="Customer Support Agent")
        await d.get_by_label("İzinli alan adları").fill("localhost:3999")
        await d.get_by_label("Karşılama mesajı").fill("Merhaba, siparişinizle ilgili yardımcı olayım.")
        await d.get_by_role("button", name="Ekle").click()
        snippet = await g.locator("dialog[open] pre").inner_text()
        assert "widget.js" in snippet and "data-key=\"wk_" in snippet
        await shot("10-widget-kodu")
        await step("boş projeden yayına")

        # 7 Widget, izinli bir sitede
        async def site(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            body = f"<!doctype html><html lang=tr><meta charset=utf-8><body style='font:18px system-ui;margin:60px'><h1>Örnek mağaza</h1>{snippet}</body></html>".encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body)
            await writer.drain()
            writer.close()
        servers = [await asyncio.start_server(site, "127.0.0.1", port) for port in (3999, 3998)]
        shop = await ctx.new_page()
        shop.on("console", lambda m: errors.append("widget: " + m.text) if m.type == "error" else None)
        await shop.add_init_script("const a=Element.prototype.attachShadow;Element.prototype.attachShadow=function(o){return a.call(this,{...o,mode:'open'})}")
        await shop.goto("http://localhost:3999/")
        await shop.get_by_role("button", name="Sohbeti aç").click()
        await expect(shop.get_by_text("yardımcı olayım")).to_be_visible()
        await shop.get_by_label("Mesajınız").fill("İade kargosu ücretli mi?")
        await shop.get_by_role("button", name="Gönder").click()
        await expect(shop.get_by_text("ücretsizdir")).to_be_visible()
        await shop.wait_for_timeout(1200)
        assert await shop.locator(".m.user").count() == 1 and await shop.get_by_text("ücretsizdir").count() == 1
        if OUT:
            await shop.set_viewport_size({"width": 1100, "height": 760})
            await shop.screenshot(path=str(OUT / "11-widget.png"))
        await shop.reload()
        await shop.get_by_role("button", name="Sohbeti aç").click()
        await expect(shop.get_by_text("ücretsizdir")).to_be_visible()  # geçmiş korunur
        assert not [e for e in errors if e.startswith("widget")], errors
        bad = await ctx.new_page()
        await bad.add_init_script("const a=Element.prototype.attachShadow;Element.prototype.attachShadow=function(o){return a.call(this,{...o,mode:'open'})}")
        await bad.goto("http://localhost:3998/")
        await bad.get_by_role("button", name="Sohbeti aç").click()
        await expect(bad.get_by_text("bağlanılamıyor")).to_be_visible()
        for s in servers:
            s.close()
        await step("widget: izinli alan adında çalışır, diğerinde çalışmaz")

        # 8 Bütün ekranlar hatasız açılır (iki dil, iki tema)
        for theme, lang in (("dark", "tr"), ("light", "en")):
            await g.evaluate("([t,l]) => { localStorage.setItem('ailon.theme', t); localStorage.setItem('ailon.lang', l) }", [theme, lang])
            for path in ("/", "/approvals", "/conversations", "/agents", "/workflows", "/channels", "/knowledge", "/tools", "/evaluations", "/traces", "/observability", "/alerts", "/models", "/infrastructure", "/projects", "/users", "/governance", "/audit", "/settings"):
                await g.goto(BASE + path)
                await expect(g.locator("h1").first).to_be_attached()
                await g.wait_for_timeout(350)
                assert await g.locator(".note.bad").count() == 0, path
                assert await g.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"yatay taşma {path}"
        await step("19 ekran, TR koyu ve EN açık")
        assert not [e for e in errors if not e.startswith("widget")], errors


try:
    asyncio.run(main())
except Exception as e:
    print(f"BAŞARISIZ: {str(e)[:1500]}")
    sys.exit(1)
