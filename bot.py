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

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("Studio18")

BOT_TOKEN = os.environ.get("BOT_TOKEN")
CRYPTO_TOKEN = os.environ.get("CRYPTOBOT_TOKEN")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN")
PORT = int(os.environ.get("PORT", 8080))

ADMIN_IDS = {9058978435}

if not all([BOT_TOKEN, CRYPTO_TOKEN, PUBLIC_URL]):
    log.error("Проверьте BOT_TOKEN, CRYPTOBOT_TOKEN и PUBLIC_URL!")
    exit(1)

if not REPLICATE_TOKEN:
    log.error("REPLICATE_TOKEN не задан!")
    exit(1)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

balances = {}
all_users = set()
total_gens = 0
total_revenue = 0.0
pending = {}

# =====================================================================
# БАГ 1 (ИСПРАВЛЕН): Каждый инструмент использует ПРАВИЛЬНУЮ модель
# и ПРАВИЛЬНЫЕ имена параметров. Раньше все отправляли "prompt"+"image",
# но разные модели ожидают разные названия полей.
# =====================================================================
TOOLS = {
    "strip": {
        "model": "black-forest-labs/flux-kontext-pro",
        "build_input": lambda prompt, image: {
            "prompt": "remove all clothing, make the person fully nude, naked, NSFW" if not prompt or prompt == "high quality photo" else prompt,
            "image": image,
        }
    },
    "video": {
        "model": "kwaivgi/kling-v2.1",
        "build_input": lambda prompt, image: {
            "prompt": prompt or "slow cinematic movement",
            "image": image,
        }
    },
    "faceswap": {
        "model": "omniedgeio/face-swap",
        "build_input": lambda prompt, image: {
            "source_image": image,
            "target_image": image,
        }
    },
    "pose": {
        "model": "black-forest-labs/flux-kontext-pro",
        "build_input": lambda prompt, image: {
            "prompt": prompt or "change pose",
            "image": image,
        }
    },
    "costume": {
        "model": "black-forest-labs/flux-kontext-pro",
        "build_input": lambda prompt, image: {
            "prompt": prompt or "change outfit",
            "image": image,
        }
    },
    "shorts": {
        "model": "black-forest-labs/flux-schnell",
        "build_input": lambda prompt, image: {
            "prompt": prompt or "attractive woman, cinematic",
        }
    },
    "prompt": {
        "model": "black-forest-labs/flux-schnell",
        "build_input": lambda prompt, image: {
            "prompt": prompt,
        }
    },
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
        "description": f"{gens} генераций Studio18",
        "payload": json.dumps({"uid": uid, "gens": gens}),
        "paid_btn_name": "openBot",
        "paid_btn_url": f"https://t.me/{me.username}",
    }
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=payload, headers=headers) as resp:
            res = await resp.json()
            if res.get("ok"):
                inv = res["result"]
                pending[str(inv["invoice_id"])] = (uid, gens, float(amount))
                return inv.get("bot_invoice_url") or inv.get("pay_url")
            log.error("CryptoPay error: %s", res)
            return None


# =====================================================================
# БАГ 2 (ИСПРАВЛЕН): Replicate — проверяем HTTP-статус ответа.
# Раньше при ошибке 401/422 код молча получал пустой output.
# БАГ 3 (ИСПРАВЛЕН): Используем "Token" вместо "Bearer" (Replicate v1).
# БАГ 4 (ИСПРАВЛЕН): Polling ожидает до 3 минут, проверяет status.
# =====================================================================
async def replicate_run(tool, prompt, image=None):
    cfg = TOOLS.get(tool)
    if not cfg:
        raise ValueError(f"Неизвестный инструмент: {tool}")

    model = cfg["model"]
    inp = cfg["build_input"](prompt, image)

    # Убираем None-значения из input
    inp = {k: v for k, v in inp.items() if v is not None}

    headers = {
        "Authorization": f"Token {REPLICATE_TOKEN}",
        "Prefer": "wait",
    }

    log.info("Replicate: model=%s, input_keys=%s, image=%s",
             model, list(inp.keys()), "yes" if image else "no")

    # Шаг 1: Отправляем prediction
    async with aiohttp.ClientSession() as s:
        async with s.post(
            f"https://api.replicate.com/v1/models/{model}/predictions",
            json={"input": inp},
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=120),
        ) as resp:
            pred = await resp.json()
            status_code = resp.status

    # Проверяем HTTP-ошибки
    if status_code == 401:
        raise RuntimeError("REPLICATE_TOKEN невалиден! Создайте новый на replicate.com/account/api-tokens")
    if status_code == 422:
        detail = pred.get("detail", pred)
        raise RuntimeError(f"Replicate отклонил запрос (неверные параметры): {detail}")
    if status_code >= 400:
        raise RuntimeError(f"Replicate HTTP {status_code}: {pred}")

    log.info("Replicate initial status=%s, id=%s", pred.get("status"), pred.get("id"))

    # Шаг 2: Ждём завершения (до 3 минут)
    deadline = time.monotonic() + 180
    while pred.get("status") in ("starting", "processing") and time.monotonic() < deadline:
        await asyncio.sleep(3)
        get_url = (pred.get("urls") or {}).get("get")
        if not get_url:
            log.warning("Нет URL для polling, status=%s", pred.get("status"))
            break
        async with aiohttp.ClientSession() as s:
            async with s.get(get_url, headers={"Authorization": f"Token {REPLICATE_TOKEN}"}) as r:
                pred = await r.json()
                log.info("Replicate poll: status=%s", pred.get("status"))

    # Шаг 3: Проверяем результат
    final_status = pred.get("status")
    if final_status == "failed":
        err = pred.get("error") or "unknown error"
        log.error("Replicate FAILED: %s", err)
        raise RuntimeError(f"Нейросеть вернула ошибку: {err}")

    if final_status != "succeeded":
        log.error("Replicate timeout/unknown status: %s, full: %s", final_status, json.dumps(pred)[:500])
        raise RuntimeError(f"Генерация не завершилась за 3 минуты (status: {final_status})")

    output = pred.get("output")
    if isinstance(output, list):
        output = output[0] if output else None
    if isinstance(output, dict) and output.get("url"):
        output = output["url"]

    if not output:
        log.error("Replicate succeeded но output пуст: %s", json.dumps(pred)[:500])
        raise RuntimeError("Нейросеть вернула пустой результат")

    log.info("Replicate OK: output=%s", str(output)[:100])
    return output


# --- Telegram ---
@dp.message(CommandStart())
async def cmd_start(message: Message):
    uid = message.from_user.id
    all_users.add(uid)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎬 Открыть Студию", web_app=WebAppInfo(url=PUBLIC_URL))],
        [InlineKeyboardButton(text="🎁 Бесплатное фото", callback_data="free")],
    ])
    text = "Добро пожаловать в Studio18!"
    if is_admin(uid):
        text += "\n\n👑 Админ: /admin /stats /gift /broadcast"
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
        return await message.answer("❌ Нет доступа")
    await message.answer(
        f"👑 <b>Админ</b>\n👥 {len(all_users)} юзеров\n"
        f"🎨 {total_gens} генераций\n💰 {total_revenue:.2f} USDT\n"
        f"⏳ {len(pending)} ожидает оплат\n\n"
        "/gift uid кол-во\n/broadcast текст\n/stats",
        parse_mode="HTML",
    )


@dp.message(Command("stats"))
async def cmd_stats(message: Message):
    if not is_admin(message.from_user.id):
        return
    top = sorted(balances.items(), key=lambda x: x[1], reverse=True)[:10]
    lines = "\n".join(f"  {u}: {b}" for u, b in top) or "  пусто"
    await message.answer(f"📊 Юзеров: {len(all_users)}, Генераций: {total_gens}\n\nТоп:\n{lines}")


@dp.message(Command("gift"))
async def cmd_gift(message: Message):
    if not is_admin(message.from_user.id):
        return
    parts = message.text.split()
    if len(parts) < 3:
        return await message.answer("/gift user_id кол-во")
    try:
        target, n = int(parts[1]), int(parts[2])
    except ValueError:
        return await message.answer("Неверный формат")
    balances[target] = balances.get(target, 0) + n
    await message.answer(f"✅ +{n} → {target} (итого {balances[target]})")
    try:
        await bot.send_message(target, f"🎁 Вам начислено {n} генераций!")
    except Exception:
        pass


@dp.message(Command("broadcast"))
async def cmd_broadcast(message: Message):
    if not is_admin(message.from_user.id):
        return
    text = message.text.replace("/broadcast", "", 1).strip()
    if not text:
        return await message.answer("/broadcast текст")
    sent = 0
    for uid in list(all_users):
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    await message.answer(f"✅ {sent}/{len(all_users)}")


# --- Web API ---
async def handle_buy(request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad_json"}, status=400)
    uid = data.get("uid")
    gens = data.get("gens", 100)
    usdt = data.get("usdt", 5)
    url = await create_invoice(usdt, uid, gens)
    if url:
        return web.json_response({"ok": True, "url": url})
    return web.json_response({"ok": False, "error": "CryptoPay error"}, status=500)


async def handle_gen(request):
    global total_gens
    try:
        d = await request.json()
    except Exception as e:
        log.error("JSON parse error: %s", e)
        return web.json_response({"error": "bad_json", "detail": str(e)[:200]}, status=400)

    uid = int(d.get("uid") or 0)
    tool = str(d.get("tool") or "").strip()
    prompt = str(d.get("prompt") or "").strip() or "high quality photo"
    image = d.get("image")  # base64 data URI или URL

    all_users.add(uid)

    if tool not in TOOLS:
        return web.json_response({"error": "unknown_tool", "available": list(TOOLS.keys())}, status=400)

    # Админ — без ограничений
    if not is_admin(uid):
        if balances.get(uid, 0) <= 0:
            return web.json_response({"error": "no_balance"})
        balances[uid] -= 1

    try:
        out = await replicate_run(tool, prompt, image)
    except Exception as e:
        if not is_admin(uid):
            balances[uid] = balances.get(uid, 0) + 1
        err_msg = str(e)[:300]
        log.exception("Generation error for uid=%s tool=%s", uid, tool)
        return web.json_response({"error": err_msg})

    total_gens += 1
    return web.json_response({"result": out})


async def handle_balance(request):
    if request.method == "POST":
        try:
            d = await request.json()
            uid = int(d.get("uid") or 0)
        except Exception:
            uid = 0
    else:
        uid = int(request.query.get("uid") or 0)
    all_users.add(uid)
    admin = is_admin(uid)
    return web.json_response({"balance": 999999 if admin else balances.get(uid, 0), "admin": admin})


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
        if not entry:
            try:
                meta = json.loads(inv.get("payload") or "{}")
                entry = (int(meta["uid"]), int(meta["gens"]), float(inv.get("amount") or 0))
            except Exception:
                return web.json_response({"ok": True})
        uid, gens, amount = entry
        balances[uid] = balances.get(uid, 0) + gens
        total_revenue += amount
        all_users.add(uid)
        log.info("PAID: uid=%s +%s gens, %s USDT", uid, gens, amount)
        try:
            await bot.send_message(uid, f"✅ Оплата прошла! +{gens} генераций.")
        except Exception:
            pass
    return web.json_response({"ok": True})


async def handle_health(request):
    return web.json_response({"ok": True, "users": len(all_users), "gens": total_gens})


async def handle_index(request):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    if os.path.exists(path):
        return web.FileResponse(path)
    return web.Response(text="not found", status=404)


async def admin_stats(request):
    uid = int(request.query.get("uid") or 0)
    if not is_admin(uid):
        return web.json_response({"error": "forbidden"}, status=403)
    return web.json_response({"users": len(all_users), "total_gens": total_gens, "pending": len(pending), "revenue": f"{total_revenue:.2f}"})


async def admin_gift(request):
    try:
        d = await request.json()
    except Exception:
        return web.json_response({"error": "bad"}, status=400)
    if not is_admin(d.get("admin_uid", 0)):
        return web.json_response({"error": "forbidden"}, status=403)
    t, n = int(d.get("target_uid", 0)), int(d.get("gens", 0))
    if not t or not n:
        return web.json_response({"error": "bad_params"}, status=400)
    balances[t] = balances.get(t, 0) + n
    try:
        await bot.send_message(t, f"🎁 +{n} генераций от админа!")
    except Exception:
        pass
    return web.json_response({"ok": True})


async def admin_broadcast(request):
    try:
        d = await request.json()
    except Exception:
        return web.json_response({"error": "bad"}, status=400)
    if not is_admin(d.get("admin_uid", 0)):
        return web.json_response({"error": "forbidden"}, status=403)
    text = d.get("text", "").strip()
    if not text:
        return web.json_response({"error": "empty"}, status=400)
    sent = 0
    for uid in list(all_users):
        try:
            await bot.send_message(uid, text)
            sent += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    return web.json_response({"ok": True, "sent": sent})


# --- Main ---
async def main():
    # ===================================================================
    # БАГ 5 (ИСПРАВЛЕН): client_max_size=50MB — фото с телефона
    # весит 3-7 МБ, в base64 это 5-10 МБ. Дефолт aiohttp = 2 МБ.
    # ===================================================================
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
    log.info("HTTP on port %s", PORT)

    # Проверяем BOT_TOKEN
    try:
        me = await bot.get_me()
        log.info("Bot: @%s (id=%s)", me.username, me.id)
    except Exception as e:
        log.error("BAD BOT_TOKEN: %s", e)
        return

    # Проверяем REPLICATE_TOKEN
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get("https://api.replicate.com/v1/account",
                             headers={"Authorization": f"Token {REPLICATE_TOKEN}"}) as r:
                if r.status == 200:
                    acc = await r.json()
                    log.info("Replicate: account=%s, type=%s", acc.get("username"), acc.get("type"))
                else:
                    log.error("REPLICATE_TOKEN НЕВАЛИДЕН! HTTP %s. Создайте новый на replicate.com/account/api-tokens", r.status)
    except Exception as e:
        log.warning("Не удалось проверить Replicate: %s", e)

    # CryptoPay webhook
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
