import asyncio
import os
import logging
import json
import time
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo, CallbackQuery

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("Studio18")

# --- Конфиг ---
BOT_TOKEN = os.environ.get("BOT_TOKEN")
CRYPTO_TOKEN = os.environ.get("CRYPTOBOT_TOKEN")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN")
PORT = int(os.environ.get("PORT", 8080))

# === АДМИНЫ — безлимитный доступ ===
ADMIN_IDS = {9058978435}

if not all([BOT_TOKEN, CRYPTO_TOKEN, PUBLIC_URL]):
    log.error("Проверьте BOT_TOKEN, CRYPTOBOT_TOKEN и PUBLIC_URL!")
    exit(1)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- Хранилище ---
balances = {}
all_users = set()
total_gens = 0
total_revenue = 0.0
pending = {}

MODELS = {
    "strip": "black-forest-labs/flux-kontext-pro",
    "video": "kwaivgi/kling-v2.1",
    "faceswap": "cjwbw/cf-face-swap",
    "pose": "black-forest-labs/flux-kontext-pro",
    "costume": "black-forest-labs/flux-kontext-pro",
    "shorts": "black-forest-labs/flux-schnell",
    "prompt": "black-forest-labs/flux-schnell",
}

def is_admin(uid):
    return int(uid) in ADMIN_IDS

# --- CryptoPay ---
async def create_invoice(amount, uid, gens):
    url = "https://pay.crypt.bot/api/createInvoice"
    headers = {"Crypto-Pay-API-Token": CRYPTO_TOKEN}
    me = await bot.get_me()
    payload = {
        "asset": "USDT",
        "amount": str(amount),
        "description": f"Пополнение: {gens} генераций",
        "payload": json.dumps({"uid": uid, "gens": gens}),
        "paid_btn_name": "openBot",
        "paid_btn_url": f"https://t.me/{me.username}"
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload, headers=headers) as resp:
            res = await resp.json()
            if res.get("ok"):
                inv = res["result"]
                pending[str(inv["invoice_id"])] = (uid, gens, float(amount))
                return inv.get("bot_invoice_url") or inv.get("pay_url")
            log.error("CryptoPay error: %s", res)
            return None

# --- Replicate ---
async def replicate_run(tool, prompt, image_url=None):
    model = MODELS.get(tool)
    if not model:
        return None
    
    payload = {"input": {"prompt": prompt}}
    if image_url:
        payload["input"]["image"] = image_url
        
    headers = {"Authorization": f"Bearer {REPLICATE_TOKEN}", "Prefer": "wait"}
    
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"https://api.replicate.com/v1/models/{model}/predictions",
            json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=60)
        ) as resp:
            pred = await resp.json()
            
    # Цикл ожидания, если результат ещё не готов (важное исправление empty_output!)
    deadline = time.monotonic() + 180
    while pred.get("status") in ("starting", "processing") and time.monotonic() < deadline:
        await asyncio.sleep(2)
        prediction_url = (pred.get("urls") or {}).get("get")
        if not prediction_url:
            break
        async with aiohttp.ClientSession() as session:
            async with session.get(prediction_url, headers={"Authorization": f"Bearer {REPLICATE_TOKEN}"}) as resp:
                pred = await resp.json()

    if pred.get("status") == "failed":
        log.error("Replicate failed: %s", pred.get("error"))
        return None

    output = pred.get("output")
    if isinstance(output, list):
        output = output[0] if output else None
    return output

# --- Telegram-хендлеры ---
@dp.message(CommandStart())
async def cmd_start(message: Message):
    uid = message.from_user.id
    all_users.add(uid)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎬 Открыть Студию", web_app=WebAppInfo(url=PUBLIC_URL))],
        [InlineKeyboardButton(text="🎁 Бесплатное фото", callback_data="free")]
    ])
    text = "Добро пожаловать в Studio18!"
    if is_admin(uid):
        text += "\n\n👑 Вы — администратор. Безлимитный доступ активен.\nКоманды: /admin, /gift, /broadcast, /stats"
    await message.answer(text, reply_markup=kb)

@dp.callback_query(F.data == "free")
async def free_photo(c: CallbackQuery):
    uid = c.from_user.id
    all_users.add(uid)
    balances[uid] = balances.get(uid, 0) + 1
    await c.answer("🎁 +1 бесплатная генерация!", show_alert=True)

@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("❌ Нет доступа")
        return
    await message.answer(
        "👑 <b>Админ-панель</b>\n\n"
        f"👥 Пользователей: <b>{len(all_users)}</b>\n"
        f"🎨 Генераций: <b>{total_gens}</b>\n"
        f"💰 Выручка: <b>{total_revenue:.2f} USDT</b>\n"
        f"⏳ Ожидает оплат: <b>{len(pending)}</b>\n\n"
        "Команды:\n"
        "/gift [uid] [кол-во] — начислить генерации\n"
        "/broadcast [текст] — рассылка всем\n"
        "/stats — статистика",
        parse_mode="HTML"
    )

@dp.message(Command("stats"))
async def cmd_stats(message: Message):
    if not is_admin(message.from_user.id):
        return
    top = sorted(balances.items(), key=lambda x: x[1], reverse=True)[:10]
    lines = [f"  {uid}: {bal} ген." for uid, bal in top]
    await message.answer(
        f"📊 <b>Статистика</b>\n\n"
        f"👥 Всего пользователей: {len(all_users)}\n"
        f"🎨 Всего генераций: {total_gens}\n"
        f"💰 Выручка: {total_revenue:.2f} USDT\n\n"
        f"<b>Топ по балансу:</b>\n" + ("\n".join(lines) or "  пусто"),
        parse_mode="HTML"
    )

@dp.message(Command("gift"))
async def cmd_gift(message: Message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 3:
        await message.answer("Формат: /gift [user_id] [количество]")
        return
    try:
        target = int(parts[1])
        n = int(parts[2])
    except ValueError:
        await message.answer("Неверный формат")
        return
    balances[target] = balances.get(target, 0) + n
    await message.answer(f"✅ Начислено {n} генераций пользователю {target}\nИтого: {balances[target]}")
    try:
        await bot.send_message(target, f"🎁 Вам начислено {n} генераций от администратора!")
    except Exception:
        pass

@dp.message(Command("broadcast"))
async def cmd_broadcast(message: Message):
    if not is_admin(message.from_user.id):
        return
    text = message.text.replace("/broadcast", "", 1).strip()
    if not text:
        await message.answer("Формат: /broadcast [текст сообщения]")
        return
    sent = 0
    for uid in all_users:
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    await message.answer(f"✅ Отправлено {sent}/{len(all_users)} пользователям")

# --- Web API ---
async def handle_buy(request):
    try:
        data = await request.json()
        uid = data.get("uid")
        gens = data.get("gens", 100)
        usdt = data.get("usdt", 5)
        invoice_url = await create_invoice(usdt, uid, gens)
        if invoice_url:
            return web.json_response({"ok": True, "url": invoice_url})
        return web.json_response({"ok": False, "error": "CryptoPay API error"}, status=500)
    except Exception as e:
        log.exception("buy error")
        return web.json_response({"ok": False, "error": str(e)}, status=400)

async def handle_gen(request):
    global total_gens
    try:
        d = await request.json()
    except Exception as e:
        log.error("json error: %s", e)
        return web.json_response({"error": "bad_json"}, status=400)

    uid = int(d.get("uid") or 0)
    tool = str(d.get("tool") or "").strip()
    prompt = str(d.get("prompt") or "").strip() or "high quality photo"
    image = d.get("image")

    all_users.add(uid)

    if tool not in MODELS:
        return web.json_response({"error": "unknown_tool"}, status=400)

    if not is_admin(uid):
        if balances.get(uid, 0) <= 0:
            return web.json_response({"error": "no_balance"})
        balances[uid] -= 1

    try:
        out = await replicate_run(tool, prompt, image)
    except Exception as e:
        if not is_admin(uid):
            balances[uid] = balances.get(uid, 0) + 1
        log.exception("gen error")
        return web.json_response({"error": "generation_failed", "detail": str(e)[:200]})

    if not out:
        if not is_admin(uid):
            balances[uid] = balances.get(uid, 0) + 1
        return web.json_response({"error": "empty_output"})

    total_gens += 1
    return web.json_response({"result": out})

async def handle_balance(request):
    uid = int(request.query.get("uid") or 0)
    all_users.add(uid)
    admin = is_admin(uid)
    bal = 999999 if admin else balances.get(uid, 0)
    return web.json_response({"balance": bal, "admin": admin})

async def crypto_webhook(request):
    global total_revenue
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False}, status=400)

    if data.get("update_type") == "invoice_paid":
        inv = data.get("payload", {})
        key = str(inv.get("invoice_id", ""))

        entry = pending.pop(key, None)
        if entry is None:
            try:
                meta = json.loads(inv.get("payload") or "{}")
                entry = (int(meta["uid"]), int(meta["gens"]), float(inv.get("amount") or 0))
            except Exception:
                return web.json_response({"ok": True})

        uid, gens, amount = entry
        balances[uid] = balances.get(uid, 0) + gens
        total_revenue += amount
        all_users.add(uid)
        log.info("PAID: uid=%s gens=%s amount=%s", uid, gens, amount)

        try:
            await bot.send_message(uid, f"✅ Оплата прошла! Начислено {gens} генераций.")
        except Exception:
            pass

    return web.json_response({"ok": True})

async def handle_health(request):
    return web.json_response({"ok": True, "users": len(all_users), "pending": len(pending)})

async def handle_index(request):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    if os.path.exists(path):
        return web.FileResponse(path)
    return web.Response(text="index.html not found", status=404)

# --- Админ API для WebApp ---
async def admin_stats(request):
    uid = int(request.query.get("uid") or 0)
    if not is_admin(uid):
        return web.json_response({"error": "forbidden"}, status=403)
    return web.json_response({
        "users": len(all_users),
        "total_gens": total_gens,
        "pending": len(pending),
        "revenue": f"{total_revenue:.2f}"
    })

async def admin_gift(request):
    try:
        d = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)
    if not is_admin(d.get("admin_uid", 0)):
        return web.json_response({"error": "forbidden"}, status=403)
    target = int(d.get("target_uid", 0))
    n = int(d.get("gens", 0))
    if not target or not n:
        return web.json_response({"error": "bad_params"}, status=400)
    balances[target] = balances.get(target, 0) + n
    try:
        await bot.send_message(target, f"🎁 Вам начислено {n} генераций от администратора!")
    except Exception:
        pass
    return web.json_response({"ok": True, "new_balance": balances[target]})

async def admin_broadcast(request):
    try:
        d = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)
    if not is_admin(d.get("admin_uid", 0)):
        return web.json_response({"error": "forbidden"}, status=403)
    text = d.get("text", "").strip()
    if not text:
        return web.json_response({"error": "empty_text"}, status=400)
    sent = 0
    for uid in list(all_users):
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    return web.json_response({"ok": True, "sent": sent, "total": len(all_users)})

# --- Запуск ---
async def main():
    # УВЕЛИЧИВАЕМ ЛИМИТ ЗАГРУЗКИ ФОТО ДО 50 МБ! Иначе будет bad_json при отправке картинки
    app = web.Application(client_max_size=1024 * 1024 * 50)
    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/api/buy", handle_buy)
    app.router.add_post("/gen", handle_gen)
    app.router.add_post("/api/gen", handle_gen)
    app.router.add_get("/balance", handle_balance)
    app.router.add_post("/balance", handle_balance)
    app.router.add_post("/api/balance", handle_balance)
    app.router.add_post("/crypto_webhook", crypto_webhook)
    app.router.add_get("/api/admin/stats", admin_stats)
    app.router.add_post("/api/admin/gift", admin_gift)
    app.router.add_post("/api/admin/broadcast", admin_broadcast)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("Server on port %s", PORT)

    try:
        me = await bot.get_me()
        log.info("Bot: @%s", me.username)
    except Exception as e:
        log.error("Bad BOT_TOKEN: %s", e)
        return

    try:
        async with aiohttp.ClientSession() as s:
            await s.post("https://pay.crypt.bot/api/setWebhook",
                         json={"url": f"{PUBLIC_URL}/crypto_webhook"},
                         headers={"Crypto-Pay-API-Token": CRYPTO_TOKEN})
        log.info("CryptoPay webhook -> %s/crypto_webhook", PUBLIC_URL)
    except Exception:
        log.warning("CryptoPay webhook failed")

    await bot.delete_webhook(drop_pending_updates=True)
    log.info("Polling started")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
