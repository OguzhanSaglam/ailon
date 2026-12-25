"""Yeni kurulmuş production sistemini doğrular: ilk giriş, boş durum, model bağlama, agent, akış, yayın, çerez ve başlıklar.

    CONSOLE_URL=https://ailon.kurum.com ADMIN_EMAIL=... AILON_ADMIN_PASSWORD=... LLM_URL=... LLM_MODEL=... python tests/e2e/production_e2e.py
"""
import asyncio
import os
import sys
import time
from pathlib import Path

from playwright.async_api import async_playwright, expect

BASE, EMAIL, PW = os.environ["CONSOLE_URL"].rstrip("/"), os.environ["ADMIN_EMAIL"], os.environ["AILON_ADMIN_PASSWORD"]
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else None


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path=os.environ.get("CHROME_PATH"), args=["--no-sandbox"])
        ctx = await b.new_context(viewport={"width": 1440, "height": 900}, locale="tr-TR", ignore_https_errors=os.environ.get("INSECURE") == "1")
        g, errors = await ctx.new_page(), []
        expect.set_options(timeout=15000)
        g.on("pageerror", lambda e: errors.append(str(e)))
        g.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

        async def shot(n):
            if OUT:
                OUT.mkdir(parents=True, exist_ok=True)
                await g.wait_for_timeout(500)
                await g.screenshot(path=str(OUT / f"{n}.png"))
        await g.goto(BASE + "/login")
        await g.get_by_label("E-posta").fill(EMAIL)
        await g.get_by_label("Parola").fill(PW)
        await g.get_by_role("button", name="Oturum aç").click()
        await g.wait_for_url(BASE + "/")
        ck = next(c for c in await ctx.cookies() if c["name"] == "ailon_session")
        assert ck["secure"] and ck["httpOnly"] and ck["sameSite"] == "Lax"
        await expect(g.get_by_text("Kuruluma başlayalım.")).to_be_visible()
        await shot("p1-ilk-acilis")
        # örnek veri ve örnek tool yok
        tools = await g.evaluate("fetch('/api/v1/tools').then(r => r.json())")
        assert [t["name"] for t in tools["items"]] == ["request_human_handoff", "search_knowledge_base"] and tools["handlers"] == ["delegate_to_agent", "request_human_handoff", "search_knowledge_base"]
        assert (await g.evaluate("fetch('/api/v1/agents').then(r => r.json())"))["total"] == 0
        print("✓ temiz kurulum, güvenli çerez")
        await g.get_by_role("link", name="Model bağla").click()
        await g.get_by_role("button", name="Model bağla").first.click()
        d = g.get_by_role("dialog")
        await d.get_by_label("Görünen ad").fill("Kurum modeli")
        await d.get_by_label("Adres").fill(os.environ["LLM_URL"])
        if key := os.environ.get("LLM_KEY"):
            await d.get_by_label("API anahtarı").fill(key)
        await d.get_by_label("Model adları").fill(os.environ["LLM_MODEL"])
        await d.get_by_role("button", name="Bağla").click()
        await expect(g.get_by_text("Sağlıklı")).to_be_visible()
        print("✓ model bağlandı")
        await g.get_by_role("link", name="Agent'lar").click()
        await g.get_by_role("button", name="Agent oluştur").first.click()
        await g.get_by_role("dialog").get_by_text("IT Support Agent").click()
        await g.get_by_role("dialog").get_by_role("button", name="Oluştur", exact=True).click()
        await g.wait_for_url("**/agents/*-*")
        play = g.get_by_label("Deneme alanı")
        await play.get_by_label("Mesaj").fill("Merhaba")
        t = time.monotonic()
        await play.get_by_label("Mesaj").press("Enter")
        await expect(play.locator(".msg.agent .bubble")).to_be_visible()
        first = time.monotonic() - t
        await expect(play.get_by_role("link", name="İzi gör")).to_be_visible()
        print(f"✓ akış vekil üzerinden çalışıyor (ilk metin {first:.1f} sn)")
        await g.get_by_role("button", name="Yayınla", exact=True).click()
        await g.get_by_role("dialog").get_by_role("button", name="Yayınla").click()
        await expect(g.get_by_text("v1 yayında")).to_be_visible()
        await shot("p2-yayinda")
        await g.goto(BASE + "/")
        await expect(g.get_by_text("Tamamlandı").first).to_be_visible()
        r = await ctx.request.get(BASE + "/api/v1/auth/me")
        assert r.headers["x-ratelimit-limit"] and r.headers["strict-transport-security"]
        assert not errors, errors
        print("tamam")
        await b.close()


asyncio.run(main())
