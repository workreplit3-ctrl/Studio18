# -*- coding: utf-8 -*-
"""
Backend for Railway: Telegram bot + CryptoBot payments + Replicate generations.
98% of a payment goes to the user balance, 2% to the owner TON wallet.
No nested functions, no fancy indentation - only top-level defs and one async main.
"""

import asyncio
import os
import time
import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.types import (Message, InlineKeyboardMarkup,
                           InlineKeyboardButton, WebAppInfo)
from aiogram.filters import CommandStart
from aiohttp import web

BOT_TOKEN = os.environ["BOT_TOKEN"]
CRYPTO_TOKEN = os.environ["CRYPTOBOT_TOKEN"]
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN", "r8_ZohP33ijz3Bdklus73Ds5esjPXtiXvO2GQPm5")
WALLET = os.environ.get("WALLET", "UQCiOeAJn-OJ5ufBxKGejtgLvZPnyS8PA9XeKOdYGVBBsd2n")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "https://studio18-production.up.railway.app")
FEE = float(os.environ.get("FEE", "0.02"))
PORT = int(os.environ.get("PORT", "8080"))

CB_API = "https://pay.crypt.bot/api"
RP_API = "https://api.replicate.com/v1"

PACKAGES = [
    ("50 gens", "5", 50),
    ("300 gens", "25", 300),
    ("1000 gens", "70", 1000),
]

MODELS = {
    "strip": "black-forest-labs/flux-kontext-pro",
    "video": "kwaivgi/kling-v2.1",
    "faceswap": "cjwbw/cf-face-swap",
    "pose": "black-forest-labs/flux-kontext-pro",
    "costume": "black-forest-labs/flux-kontext-pro",
    "shorts": "black-forest-labs/flux-schnell",
    "prompt": "black-forest-labs/flux-schnell",
}

balances = {}
free_used = set()
pending = {}


def add_balance(uid, n):
    balances[uid] = balances.get(uid, 0) + n


async def cb_request(method, **data):
    url = CB_API + "/" + method
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=data,
                         headers={"Crypto-Pay-API-Token": CRYPTO_TOKEN}) as r:
            return await r.json()


async def create_invoice(amount_usdt, desc, uid, gens):
    res = await cb_request("createInvoice",
                           asset="usdt",
                           amount=amount_usdt,
                           description=desc,
                           expires_in=900)
    inv = res["result"]
    pending[str(inv["invoice_id"])] = (uid, gens, float(amount_usdt))
    return inv["bot_app_url"]


async def send_fee(uid, amount_usdt):
    fee = round(amount_usdt * FEE, 4)
    if fee <= 0:
        return
    await cb_request("payouts",
                     asset="usdt",
                     amount=str(fee),
                     wallet=WALLET,
                     spend_id="fee_%s_%s" % (uid, int(time.time())))


async def replicate_run(tool, prompt, image_url):
    model = MODELS[tool]
    payload = {"input": {"prompt": prompt}}
    if image_url:
        payload["input"]["image"] = image_url
    async with aiohttp.ClientSession() as s:
        async with s.post(RP_API + "/models/" + model + "/predictions",
                          json=payload,
                          headers={"Authorization": "Token " + REPLICATE_TOKEN,
                                   "Prefer": "wait"}) as r:
            pred = await r.json()
    return pred.get("output")


def main_kb():
    rows = [[InlineKeyboardButton(text="Open studio",
                                  web_app=WebAppInfo(url=PUBLIC_URL))]]
    rows.append([InlineKeyboardButton(text="Free photo", callback_data="free")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def pay_kb():
    rows = []
    for name, amt, n in PACKAGES:
        rows.append([InlineKeyboardButton(text=name + " - " + amt + " USDT",
                                         callback_data="buy:" + amt + ":" + str(n))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


bot = Bot(BOT_TOKEN)
dp = Dispatcher()


@dp.message(CommandStart())
async def start(m):
    await m.answer("AI 18+ studio. Tap Open studio.", reply_markup=main_kb())


@dp.callback_query(F.data == "free")
async def free(c):
    uid = c.from_user.id
    if uid in free_used:
        await c.answer("Already used")
        return
    free_used.add(uid)
    add_balance(uid, 1)
    await c.answer("Free photo added")


@dp.callback_query(F.data.startswith("buy:"))
async def buy(c):
    parts = c.data.split(":")
    amt = parts[1]
    n = int(parts[2])
    url = await create_invoice(amt, str(n) + " gens", c.from_user.id, n)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Pay", url=url)]])
    await c.message.answer("Pay to get gens", reply_markup=kb)


async def generate(uid, tool, prompt, image_url):
    if balances.get(uid, 0) <= 0:
        return {"error": "no_balance"}
    balances[uid] -= 1
    out = await replicate_run(tool, prompt, image_url)
    return {"result": out}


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
    uid = int(request.query.get("uid", "0"))
    return web.json_response({"balance": balances.get(uid, 0)})


async def health(request):
    return web.json_response({"ok": True})


async def set_cryptobot_webhook():
    url = PUBLIC_URL + "/cryptobot"
    headers = {"Crypto-Pay-API-Token": CRYPTO_TOKEN}
    async with aiohttp.ClientSession() as s:
        # CryptoBot takes setWebhook as GET with query params
        async with s.get(CB_API + "/setWebhook",
                        params={"url": url},
                        headers=headers) as r:
            print("setWebhook", r.status, await r.text())


async def main():
    app = web.Application()
    app.router.add_post("/cryptobot", webhook)
    app.router.add_post("/generate", gen_endpoint)
    app.router.add_get("/balance", balance_endpoint)
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    print("server up on", PORT)
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        print("telegram webhook dropped, using polling")
    except Exception as e:
        print("delete_webhook skipped:", e)
    try:
        await set_cryptobot_webhook()
    except Exception as e:
        print("cryptobot webhook skipped:", e)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
