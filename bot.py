TOKEN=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
REPO=workreplit3-ctrl/Studio18

curl -s -X PUT "https://api.github.com/repos/$REPO/contents/requirements.txt" \
  -H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github+json" \
  -d '{"message":"add requirements","content":"YWlvaWdyYW0+PTEuMzphcHBzCmFpb2h0dHA+PTMuOQo="}'

curl -s -X PUT "https://api.github.com/repos/$REPO/contents/bot.py" \
  -H "Authorization: Bearer $TOKEN" -H "Accept: application/vnd.github+json" \
  -d '{"message":"add bot","content":"IyAtKi0gY29kaW5nOiB1dGYtOCAtKi0KaW1wb3J0IGFzeW5jaW8sIG9zLCB0aW1lLCBhaW9odHRwCmZyb20gYWlvZ3JhbSBpbXBvcnQgQm90LCBEaXNwYXRjaGVyLCBGCmZyb20gYWlvZ3JhbS50eXBlcyBpbXBvcnQgTWVzc2FnZSwgSW5saW5lS2V5Ym9hcmRNYXJrdXAsIElubGluZUtleWJvYXJkQnV0dG9uLCBXZWJBcHBJbmZvCmZyb20gYWlvZ3JhbS5maWx0ZXJzIGltcG9ydCBDb21tYW5kU3RhcnQKZnJvbSBhaW9odHRwIGltcG9ydCB3ZWIKCkJPVF9UT0tFTiA9IG9zLmVudmlyb25bIkJPVF9UT0tFTiJdCkNSWVBUT0JPVF9UT0tFTiA9IG9zLmVudmlyb25bIkNSWVBUT0JPVF9UT0tFTiJdClJFUExJQ0FURV9UT0tFTiA9IG9zLmVudmlyb24uZ2V0KCJSRVBMSUNBVEVfVE9LRU4iLCAick44X1pvaFAzM2lqejNCZGtsdXM3M0RzNWVzalBYdGlYdk8yR1FQbTUyIikKV0FMTEVUID0gb3MuZW52aXJvbi5nZXQoIldBTExFVCIsICJVUUNpT2VBSm4tT0o1dWZCeEtHZWp0Z0x2WlBueVM4UEE5WGVLB2RZR1ZCQnNkMm4iKQpNSU5JX0FQUF9VUkwgPSBvcy5lbnZpcm9uLmdldCgiTUlOSV9BUFBfVVJMIiwgImh0dHBzOi8vdHZvaS1ob3N0IikKRkVFIChmbG9hdChvcy5lbnZpcm9uLmdldCgiRkVFIiwgIjAuMDIiKSkKUE9SVCA9IGludChvcy5lbnZpcm9uLmdldCgiUE9SVCIsICI4MDgwIikpCg=="}}'
Бэкенд «Нейросеть 18+» для Railway.
Оплата криптой -> 98% на баланс генераций, 2% на твой TON-кошелёк.

Переменные окружения (Railway -> Variables):
  BOT_TOKEN, CRYPTOBOT_TOKEN, REPLICATE_TOKEN, MINI_APP_URL
Опционально: WALLET (по умолчанию твой), FEE (по умолчанию 0.02), PORT.
"""

import asyncio
import os
import time
import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.types import (Message, InlineKeyboardMarkup, InlineKeyboardButton,
                           WebAppInfo)
from aiogram.filters import CommandStart
from aiohttp import web

# ============ НАСТРОЙКИ ИЗ ПЕРЕМЕННЫХ ============
BOT_TOKEN = os.environ["BOT_TOKEN"]
CRYPTOBOT_TOKEN = os.environ["CRYPTOBOT_TOKEN"]
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN", "r8_ZohP33ijz3Bdklus73Ds5esjPXtiXvO2GQPm5")
WALLET = os.environ.get("WALLET", "UQCiOeAJn-OJ5ufBxKGejtgLvZPnyS8PA9XeKOdYGVBBsd2n")
MINI_APP_URL = os.environ.get("MINI_APP_URL", "https://studio18-production.up.railway.app")
FEE = float(os.environ.get("FEE", "0.02"))
PORT = int(os.environ.get("PORT", "8080"))

CB_API = "https://api.cryptobot.pro"
RP_API = "https://api.replicate.com/v1"

PACKAGES = [
    ("50 генераций",  "5",  50),
    ("300 генераций", "25", 300),
    ("1000 генераций","70", 1000),
]

MODELS = {
    "strip":  "black-forest-labs/flux-kontext-pro",
    "video":  "kwaivgi/kling-v2.1",
    "faceswap": "cjwbw/cf-face-swap",
    "pose":   "black-forest-labs/flux-kontext-pro",
    "costume":"black-forest-labs/flux-kontext-pro",
    "shorts": "black-forest-labs/flux-schnell",
    "prompt": "black-forest-labs/flux-schnell",
}

# ============ ХРАНИЛИЩЕ ============
balances = {}
free_used = set()
pending = {}  # invoice_id -> (uid, gens, amount)

def add_balance(uid, n):
    balances[uid] = balances.get(uid, 0) + n

# ============ CRYPTOBOT ============
async def cb_request(method, **data):
    async with aiohttp.ClientSession() as s:
        async with s.post(f"{CB_API}/bot{CRYPTOBOT_TOKEN}/{method}",
                          json=data) as r:
            return await r.json()

async def create_invoice(amount_usdt: str, desc: str, uid: int, gens: int):
    res = await cb_request("createInvoice",
                           asset="usdt", amount=amount_usdt,
                           description=desc,
                           expires_in=900)
    inv = res["invoice"]
    pending[str(inv["invoice_id"])] = (uid, gens, float(amount_usdt))
    return inv["bot_app_url"]

async def send_fee(uid, amount_usdt: float):
    fee = round(amount_usdt * FEE, 4)
    if fee <= 0:
        return
    await cb_request("payouts",
                     asset="usdt", amount=str(fee),
                     wallet=WALLET,
                     spend_id=f"fee_{uid}_{int(time.time())}")

# ============ REPLICATE ============
async def replicate_run(tool: str, prompt: str, image_url):
    model = MODELS[tool]
    payload = {"input": {"prompt": prompt}}
    if image_url:
        payload["input"]["image"] = image_url
    async with aiohttp.ClientSession() as s:
        async with s.post(f"{RP_API}/models/{model}/predictions",
                          json=payload,
                          headers={"Authorization": f"Token {REPLICATE_TOKEN}",
                                   "Prefer": "wait"}) as r:
            pred = await r.json()
    return pred.get("output")

# ============ КНОПКИ ============
def main_kb(lang="ru"):
    rows = [[InlineKeyboardButton(
        text="🚀 Открыть студию" if lang == "ru" else "🚀 Open studio",
        web_app=WebAppInfo(url=MINI_APP_URL))]]
    rows.append([InlineKeyboardButton(
        text="🎁 Бесплатное фото" if lang == "ru" else "🎁 Free photo",
        callback_data="free")])
    rows.append([InlineKeyboardButton(text="🌐 Язык / Language", callback_data="lang")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def pay_kb():
    rows = [[InlineKeyboardButton(text=f"💎 {name} — {amt} USDT",
                                  callback_data=f"buy:{amt}:{n}")]
            for name, amt, n in PACKAGES]
    return InlineKeyboardMarkup(inline_keyboard=rows)

# ============ БОТ ============
bot = Bot(BOT_TOKEN)
dp = Dispatcher()

@dp.message(CommandStart())
async def start(m: Message):
    await m.answer(
        "🔞 Нейросеть 18+ — фото и видео по одному тапу.\n"
        "Жми «Открыть студию» 👇",
        reply_markup=main_kb())

@dp.callback_query(F.data == "lang")
async def lang(c):
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Русский", callback_data="lang:ru"),
        InlineKeyboardButton(text="English", callback_data="lang:en"),
        InlineKeyboardButton(text="中文", callback_data="lang:zh")]])
    await c.message.edit_reply_markup(reply_markup=kb)

@dp.callback_query(F.data.startswith("lang:"))
async def set_lang(c):
    lang = c.data.split(":")[1]
    texts = {"ru": "🔞 Нейросеть 18+ — фото и видео по одному тапу.",
             "en": "🔞 AI 18+ studio — photos & video in one tap.",
             "zh": "🔞 18+ AI 工作室 — 一键生成图片和视频。"}
    await c.message.edit_text(texts[lang], reply_markup=main_kb(lang))

@dp.callback_query(F.data == "free")
async def free(c):
    if c.from_user.id in free_used:
        await c.answer("Бесплатное фото уже было 🙃")
        return
    free_used.add(c.from_user.id)
    add_balance(c.from_user.id, 1)
    await c.answer("🎁 Одно бесплатное фото зачислено!")

@dp.callback_query(F.data.startswith("buy:"))
async def buy(c):
    _, amt, n = c.data.split(":")
    url = await create_invoice(amt, f"{n} генераций", c.from_user.id, int(n))
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💳 Оплатить", url=url)]])
    await c.message.answer("Оплати — генерации упадут на баланс автоматически 👇",
                           reply_markup=kb)

# ============ ГЕНЕРАЦИЯ ============
async def generate(uid: int, tool: str, prompt: str, image_url):
    if balances.get(uid, 0) <= 0:
        return {"error": "no_balance"}
    balances[uid] -= 1
    out = await replicate_run(tool, prompt, image_url)
    return {"result": out}

# ============ ВЕБХУК И ЭНДПОИНТЫ ============
async def webhook(request):
    data = await request.json()
    if data.get("update_type") == "invoice_paid":
        inv = data["payload"]
        key = str(inv.get("invoice_id"))
        if key in pending:
            uid, gens, amount = pending.pop(key)
            add_balance(uid, gens)
            await send_fee(uid, amount)
    return web.json_response({"ok": True})

async def gen_endpoint(request):
    d = await request.json()
    return web.json_response(await generate(d["uid"], d["tool"], d["prompt"], d.get("image")))

async def balance_endpoint(request):
    uid = int(request.query.get("uid", 0))
    return web.json_response({"balance": balances.get(uid, 0)})

async def health(request):
    return web.json_response({"ok": True})

async def set_cryptobot_webhook():
    """Ставим вебхук CryptoBot на наш эндпоинт /cryptobot."""
    url = f"{os.environ.get('PUBLIC_URL', 'https://studio18-production.up.railway.app')}/cryptobot"
    async with aiohttp.ClientSession() as s:
        async with s.post(f"{CB_API}/bot{CRYPTOBOT_TOKEN}/setWebhook",
                         json={"url": url}) as r:
            print("setWebhook:", r.status, await r.text())

async def main():
    app = web.Application()
    app.router.add_post("/cryptobot", webhook)
    app.router.add_post("/generate", gen_endpoint)
    app.router.add_get("/balance", balance_endpoint)
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await set_cryptobot_webhook()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
