import os
import json
import time
import asyncio
import sqlite3
import aiohttp

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.filters import Command
from aiohttp import web

BOT_TOKEN = os.environ["BOT_TOKEN"]
CRYPTOBOT_TOKEN = os.environ["CRYPTOBOT_TOKEN"]
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN", "")
WALLET = os.environ.get("WALLET", "UQCiOeAJn-OJ5ufBxKGejtgLvZPnyS8PA9XeKOdYGVBBsd2n")
FEE = float(os.environ.get("FEE", "0.02"))
PORT = int(os.environ.get("PORT", "8080"))
HOST = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "studio18-production.up.railway.app")
MINI_APP_URL = os.environ.get("MINI_APP_URL", "https://" + HOST)
CRYPTO_API = "https://pay.crypt.bot/api/" + CRYPTOBOT_TOKEN

DB = sqlite3.connect("app.db", check_same_thread=False)
DB.execute("CREATE TABLE IF NOT EXISTS users (uid INTEGER PRIMARY KEY, balance REAL DEFAULT 0)")
DB.execute("CREATE TABLE IF NOT EXISTS invoices (id INTEGER PRIMARY KEY, uid INTEGER, amount REAL)")
DB.commit()


def balance(uid):
    row = DB.execute("SELECT balance FROM users WHERE uid=?", (uid,)).fetchone()
    return row[0] if row else 0.0


def add_balance(uid, amount):
    DB.execute("INSERT OR IGNORE INTO users (uid, balance) VALUES (?, 0)", (uid,))
    DB.execute("UPDATE users SET balance=balance+? WHERE uid=?", (amount, uid))
    DB.commit()


def take_balance(uid, amount):
    if balance(uid) < amount:
        return False
    DB.execute("UPDATE users SET balance=balance-? WHERE uid=?", (amount, uid))
    DB.commit()
    return True


async def crypto_get(path):
    async with aiohttp.ClientSession() as s:
        async with s.get(CRYPTO_API + path) as r:
            return await r.json()


bot = Bot(BOT_TOKEN)
dp = Dispatcher()


@dp.message(Command("start"))
async def start(m: Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Open studio", web_app=WebAppInfo(url=MINI_APP_URL))
    ]])
    await m.answer("Studio 18+ is ready.", reply_markup=kb)


def auth(request):
    init = request.headers.get("X-Init-Data", "")
    try:
        data = dict(p.split("=", 1) for p in init.split("&") if "=" in p)
        return json.loads(data["user"])["id"]
    except Exception:
        return None


async def h_balance(request):
    uid = auth(request)
    if not uid:
        return web.json_response({"error": "auth"}, status=401)
    return web.json_response({"balance": balance(uid)})


async def h_topup(request):
    uid = auth(request)
    if not uid:
        return web.json_response({"error": "auth"}, status=401)
    body = await request.json()
    amount = float(body.get("amount", 1))
    res = await crypto_get("/createInvoice?asset=USDT&amount=" + str(amount))
    inv = res.get("result", {})
    if not inv:
        return web.json_response({"error": res}, status=400)
    DB.execute("INSERT INTO invoices (id, uid, amount) VALUES (?, ?, ?)",
               (inv["invoice_id"], uid, amount))
    DB.commit()
    return web.json_response({"pay_url": inv["bot_invoice_url"], "id": inv["invoice_id"]})


async def h_webhook(request):
    data = await request.json()
    if data.get("update_type") != "invoice_paid":
        return web.json_response({"ok": True})
    inv = data["payload"]
    row = DB.execute("SELECT uid, amount FROM invoices WHERE id=?", (inv["invoice_id"],)).fetchone()
    if row and inv["status"] == "paid":
        add_balance(row[0], row[1] * (1 - FEE))
        DB.execute("DELETE FROM invoices WHERE id=?", (inv["invoice_id"],))
        DB.commit()
    return web.json_response({"ok": True})


async def h_generate(request):
    uid = auth(request)
    if not uid:
        return web.json_response({"error": "auth"}, status=401)
    body = await request.json()
    price = float(body.get("price", 0))
    prompt = body.get("prompt", "")
    version = body.get("version", "")
    if not take_balance(uid, price):
        return web.json_response({"error": "no funds"}, status=402)
    headers = {"Authorization": "Token " + REPLICATE_TOKEN, "Content-Type": "application/json"}
    payload = {"version": version, "input": {"prompt": prompt}}
    async with aiohttp.ClientSession() as s:
        async with s.post("https://api.replicate.com/v1/predictions", json=payload, headers=headers) as r:
            res = await r.json()
    return web.json_response({"id": res.get("id"), "status": res.get("status")})


@dp.message(F.web_app_data)
async def from_app(m: Message):
    await m.answer("OK: " + m.web_app_data.data)


async def main():
    app = web.Application()
    app.router.add_get("/balance", h_balance)
    app.router.add_post("/topup", h_topup)
    app.router.add_post("/cryptobot", h_webhook)
    app.router.add_post("/generate", h_generate)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
        try:
        await crypto_get("/setWebhook?url=https://" + HOST + "/cryptobot")
    except Exception as e:
        print("webhook not set:", e)

    await dp.start_polling(bot)


asyncio.run(main())
 
