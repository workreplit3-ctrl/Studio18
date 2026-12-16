import asyncio
import os
import logging
import json
import time
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo, CallbackQuery

# Настройка логирования
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("Studio18")

# --- Конфигурация из Railway ---
BOT_TOKEN = os.environ.get("BOT_TOKEN")
CRYPTO_TOKEN = os.environ.get("CRYPTOBOT_TOKEN") # Именно то имя, что у вас в Railway
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN")
PORT = int(os.environ.get("PORT", 8080))

# Проверка ключей
if not all([BOT_TOKEN, CRYPTO_TOKEN, PUBLIC_URL]):
    log.error("CRITICAL: Проверьте переменные BOT_TOKEN, CRYPTOBOT_TOKEN и PUBLIC_URL в Railway!")
    exit(1)

# --- Инициализация ---
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
balances = {} # В продакшене лучше использовать БД (SQLite/Redis)

# --- CryptoPay API ---
async def create_invoice(amount, uid, gens):
    url = "https://pay.crypt.bot/api/createInvoice"
    headers = {"Crypto-Pay-API-Token": CRYPTO_TOKEN}
    payload = {
        "asset": "USDT",
        "amount": str(amount),
        "description": f"Пополнение: {gens} генераций",
        "payload": json.dumps({"uid": uid, "gens": gens}),
        "paid_btn_name": "openBot",
        "paid_btn_url": f"https://t.me/{(await bot.get_me()).username}"
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload, headers=headers) as resp:
            res = await resp.json()
            if res.get("ok"):
                return res["result"]["bot_invoice_url"]
            return None

# --- Обработчики Бота ---
@dp.message(CommandStart())
async def cmd_start(message: Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎬 Открыть Студию", web_app=WebAppInfo(url=PUBLIC_URL))],
        [InlineKeyboardButton(text="💎 Баланс: 0", callback_data="check_bal")]
    ])
    await message.answer("Добро пожаловать в Studio18! Нажми кнопку ниже, чтобы начать.", reply_markup=kb)

# --- Web Server (API для WebApp) ---
async def handle_buy(request):
    try:
        data = await request.json()
        uid = data.get("uid")
        gens = data.get("gens", 100)
        # Цены: 100 ген = 5 USDT, 500 = 20 USDT и т.д.
        price = 5 if gens <= 100 else 20
        
        invoice_url = await create_invoice(price, uid, gens)
        if invoice_url:
            return web.json_response({"ok": True, "url": invoice_url})
        return web.json_response({"ok": False, "error": "API error"}, status=500)
    except Exception as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)

async def handle_index(request):
    return web.FileResponse("index.html")

# Вебхук для CryptoPay (подтверждение оплаты)
async def crypto_webhook(request):
    data = await request.json()
    if data.get("update_type") == "invoice_paid":
        payload = json.loads(data["payload"]["payload"])
        uid = payload["uid"]
        gens = payload["gens"]
        balances[uid] = balances.get(uid, 0) + gens
        log.info(f"ОПЛАТА: Пользователь {uid} получил {gens} генераций")
        await bot.send_message(uid, f"✅ Оплата прошла! Начислено {gens} генераций.")
    return web.Response(text="OK")

# --- Запуск ---
async def main():
    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_post("/api/buy", handle_buy)
    app.router.add_post("/crypto_webhook", crypto_webhook)
    
    # Запуск сервера
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    
    log.info(f"Сервер запущен на порту {PORT}")
    
    # Установка вебхука CryptoPay
    async with aiohttp.ClientSession() as session:
        headers = {"Crypto-Pay-API-Token": CRYPTO_TOKEN}
        await session.post("https://pay.crypt.bot/api/setWebhook", 
                         json={"url": f"{PUBLIC_URL}/crypto_webhook"}, 
                         headers=headers)

    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
