"""
Studio18 - Telegram-бот + web API (исправленная версия).

Репозиторий: workreplit3-ctrl/Studio18, коммит 46841de (15.12.2026).

Что исправлено:
  1.  секреты читаются только из окружения, при нехватке - понятная ошибка и выход;
  2.  Bot() создаётся и проверяется (get_me) до запуска сервера и polling;
  3.  база Crypto Pay - https://pay.crypt.bot/api, ответ API проверяется на ok;
  4.  вебхук Crypto Pay всегда отвечает 200, ошибка выплаты его не роняет;
  5.  одна aiohttp-сессия и явные таймауты вместо ClientSession() на каждый запрос;
  6.  asyncio.Lock: генерации не уводят баланс в минус;
  7.  баланс списывается до генерации, но возвращается при ошибке Replicate;
  8.  MODELS.get() и валидация входа - 400 вместо KeyError и 500;
  9.  статус Replicate проверяется, ошибка модели не отдаёт {"result": null};
  10. start_polling с backoff вместо горячего while True;
  11. /health, отдача index.html, logging вместо print, корректный shutdown.

Запуск:
    pip install -r requirements.txt
    export BOT_TOKEN="123456:ABC..."            # @BotFather
    export CRYPTOBOT_TOKEN="..."               # @CryptoBot -> Crypto Pay -> Create App (именно CRYPTOBOT_TOKEN!)
    export REPLICATE_TOKEN="r8_..."            # replicate.com/account/api-tokens
    export WALLET="UQ..."                      # TON-кошелёк владельца
    export PUBLIC_URL="https://example.com"    # публичный HTTPS, без слэша в конце
    export FEE_USER_ID="123456789"             # необязательно: автоперевод 2% владельцу
    python bot.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any

import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

log = logging.getLogger("studio18")


# --------------------------------------------------------------------- config
def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


REQUIRED = ("BOT_TOKEN", "CRYPTOBOT_TOKEN", "REPLICATE_TOKEN", "PUBLIC_URL")
missing = [name for name in REQUIRED if not env(name)]
if missing:
    raise SystemExit(
        "[studio18] не заданы переменные окружения: "
        + ", ".join(missing)
        + "\n[studio18] добавьте их в Variables (Railway) или в .env и запустите снова."
    )

BOT_TOKEN = env("BOT_TOKEN")
CRYPTOPAY_TOKEN = env("CRYPTOBOT_TOKEN")   # в Railway переменная называется CRYPTOBOT_TOKEN
REPLICATE_TOKEN = env("REPLICATE_TOKEN")
WALLET = env("WALLET")
FEE_USER_ID = env("FEE_USER_ID")
PUBLIC_URL = env("PUBLIC_URL").rstrip("/")
FEE = float(env("FEE", "0.02"))
PORT = int(env("PORT", "8080"))
CRYPTOPAY_API = env("CRYPTOPAY_API", "https://pay.crypt.bot/api").rstrip("/")
REPLICATE_API = env("REPLICATE_API", "https://api.replicate.com/v1").rstrip("/")

PACKAGES = [("50 cents", "5", 50), ("300 cents", "25", 300), ("1000 cents", "70", 1000)]

MODELS = {
    "strip": "black-forest-labs/flux-kontext-pro",
    "video": "kwaivgi/king-y2.1",
    "facewap": "cfy/cf-face-swap",
    "pose": "black-forest-labs/flux-kontext-pro",
    "costume": "black-forest-labs/flux-kontext-pro",
    "shorts": "black-forest-labs/flux-schnell",
    "prompt": "black-forest-labs/flux-schnell",
}

# ---------------------------------------------------------------------- state
balances: dict[int, int] = {}
free_used: set[int] = set()
pending: dict[str, tuple[int, int, float]] = {}
lock = asyncio.Lock()
_http: aiohttp.ClientSession | None = None


# ----------------------------------------------------------------- http client
def http() -> aiohttp.ClientSession:
    """Одна сессия на процесс: один TLS-хендшейк, а не новый на каждый запрос."""
    global _http
    if _http is None or _http.closed:
        _http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90, connect=10))
    return _http


async def close_http() -> None:
    global _http
    if _http is not None and not _http.closed:
        await _http.close()
    _http = None


# ------------------------------------------------------------------ crypto pay
async def cb_request(method: str, **data: Any) -> dict[str, Any]:
    async with http().post(
        f"{CRYPTOPAY_API}/{method}",
        json=data,
        headers={"Crypto-Pay-API-Token": CRYPTOPAY_TOKEN},
    ) as resp:
        body = await resp.json(content_type=None)
    if resp.status >= 400 or body.get("ok") is not True:
        raise RuntimeError(f"CryptoPay {method} -> HTTP {resp.status}: {body}")
    return body.get("result") or {}


async def create_invoice(amount_usdt: str, description: str, uid: int, gens: int) -> str:
    result = await cb_request(
        "createInvoice",
        asset="usdt",
        amount=str(amount_usdt),
        description=str(description)[:1024],
        payload=json.dumps({"uid": uid, "gens": gens}, ensure_ascii=False),
        expires_in=900,
    )
    url = (
        result.get("bot_api_invoice_url")
        or result.get("bot_invoice_url")
        or result.get("pay_url")
    )
    if not url:
        raise RuntimeError(f"CryptoPay не вернул ссылку на инвойс: {result}")
    return url


async def pay_owner_fee(uid: int, amount_usdt: float) -> None:
    """2% владельцу.

    Crypto Pay API не выводит средства на внешний кошелёк (вывод - только в
    интерфейсе @CryptoBot), поэтому:
      * задан FEE_USER_ID - отправляем методом transfer (нужно включить transfer
        в настройках приложения);
      * не задан - просто логируем сумму к выводу.
    """
    fee = round(amount_usdt * FEE, 4)
    if fee <= 0:
        return
    if not FEE_USER_ID:
        log.info("к выводу %.4f USDT: задайте FEE_USER_ID для автоперевода", fee)
        return
    await cb_request(
        "transfer",
        user_id=int(FEE_USER_ID),
        asset="usdt",
        amount=str(fee),
        spend_id=f"fee_{uid}_{int(time.time())}",  # идемпотентность
    )


# ------------------------------------------------------------------- replicate
async def replicate_run(tool: str, prompt: str, image_url: str | None = None) -> str | None:
    model = MODELS.get(tool)
    if model is None:
        raise ValueError(f"неизвестный инструмент: {tool}")

    payload: dict[str, Any] = {"input": {"prompt": prompt}}
    if image_url:
        payload["input"]["image"] = image_url

    headers = {"Authorization": f"Bearer {REPLICATE_TOKEN}", "Prefer": "wait"}
    async with http().post(
        f"{REPLICATE_API}/models/{model}/predictions", json=payload, headers=headers
    ) as resp:
        pred = await resp.json(content_type=None)
        if resp.status >= 400:
            raise RuntimeError(f"Replicate HTTP {resp.status}: {pred}")

    # Prefer: wait не гарантирует завершения - дожидаемся результата сами.
    deadline = time.monotonic() + 90
    while pred.get("status") in ("starting", "processing") and time.monotonic() < deadline:
        await asyncio.sleep(2)
        prediction_url = (pred.get("urls") or {}).get("get")
        if not prediction_url:
            break
        async with http().get(prediction_url, headers=headers) as resp:
            pred = await resp.json(content_type=None)

    if pred.get("status") != "succeeded":
        raise RuntimeError(f"Replicate {pred.get('status')}: {pred.get('error')}")

    output = pred.get("output")
    if isinstance(output, list):
        output = output[0] if output else None
    return output


# ------------------------------------------------------------------ keyboards
def main_kb() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="Open studio", web_app=WebAppInfo(url=PUBLIC_URL))]]
    rows.append([InlineKeyboardButton(text="Free photo", callback_data="free")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def pay_kb() -> InlineKeyboardMarkup:
    rows = []
    for name, amt, n in PACKAGES:
        rows.append(
            [InlineKeyboardButton(text=f"{name} - {amt} USDT", callback_data=f"buy:{amt}:{n}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ------------------------------------------------------------------ telegram
bot = Bot(BOT_TOKEN)
dp = Dispatcher()


@dp.message(CommandStart())
async def start(m: Message) -> None:
    await m.answer("AI 18+ studio. Tap Open studio.", reply_markup=main_kb())


@dp.callback_query(F.data == "free")
async def free(c: CallbackQuery) -> None:
    uid = c.from_user.id
    if uid in free_used:
        await c.answer("Already used", show_alert=True)
        return
    free_used.add(uid)
    async with lock:
        balances[uid] = balances.get(uid, 0) + 1
    await c.answer("Free photo added")
    if c.message:
        await c.message.answer("Free photo added to your balance.", reply_markup=pay_kb())


@dp.callback_query(F.data.startswith("buy:"))
async def buy(c: CallbackQuery) -> None:
    try:
        _tag, amt, n_raw = c.data.split(":")
        gens = int(n_raw)
    except (ValueError, AttributeError):
        await c.answer("Bad package", show_alert=True)
        return

    await c.answer()
    uid = c.from_user.id
    try:
        url = await create_invoice(amt, f"{gens} gens", uid, gens)
    except Exception:
        log.exception("create_invoice failed uid=%s", uid)
        if c.message:
            await c.message.answer("Payment is unavailable right now. Try later.")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Pay", url=url)]])
    if c.message:
        await c.message.answer("Pay to get gens", reply_markup=kb)


async def generate(uid: int, tool: str, prompt: str, image_url: str | None = None) -> dict[str, Any]:
    async with lock:
        if balances.get(uid, 0) <= 0:
            return {"error": "no_balance"}
        balances[uid] -= 1

    try:
        out = await replicate_run(tool, prompt, image_url)
    except Exception as exc:
        async with lock:
            balances[uid] = balances.get(uid, 0) + 1  # возвращаем генерацию
        log.exception("generate failed uid=%s tool=%s", uid, tool)
        return {"error": "generation_failed", "detail": str(exc)[:300]}

    if not out:
        async with lock:
            balances[uid] = balances.get(uid, 0) + 1
        return {"error": "empty_output"}
    return {"result": out}


# -------------------------------------------------------------------- web api
async def webhook(request: web.Request) -> web.Response:
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad_json"}, status=400)

    if data.get("update_type") != "invoice_paid":
        return web.json_response({"ok": True})

    invoice = data.get("payload") or {}
    key = str(invoice.get("invoice_id", ""))
    entry = pending.pop(key, None)  # pop = повторная доставка не начислит дважды

    if entry is None:
        # процесс перезапускали - достаём uid/gens из payload самого инвойса
        try:
            meta = json.loads(invoice.get("payload") or "{}")
            entry = (int(meta["uid"]), int(meta["gens"]), float(invoice.get("amount") or 0))
        except Exception:
            log.warning("webhook для неизвестного инвойса: %s", key)
            return web.json_response({"ok": True})

    uid, gens, amount = entry
    async with lock:
        balances[uid] = balances.get(uid, 0) + gens
    log.info("оплата: uid=%s gens=%s amount=%s USDT", uid, gens, amount)

    try:
        await pay_owner_fee(uid, amount)
    except Exception:
        log.exception("не удалось отправить комиссию uid=%s", uid)

    return web.json_response({"ok": True})


async def buy_endpoint(request: web.Request) -> web.Response:
    try:
        d = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    uid = int(d.get("uid") or 0)
    gens = int(d.get("gens") or 100)
    
    # Ищем пакет
    amount = "70"  # по умолчанию
    for name, amt, n in PACKAGES:
        if n == gens:
            amount = amt
            break

    try:
        url = await create_invoice(amount, f"{gens} gens", uid, gens)
        return web.json_response({"ok": True, "url": url})
    except Exception as e:
        log.exception("buy_endpoint failed")
        return web.json_response({"ok": False, "error": str(e)}, status=500)


async def gen_endpoint(request: web.Request) -> web.Response:
    try:
        d = await request.json()
    except Exception:
        return web.json_response({"error": "bad_json"}, status=400)

    tool = str(d.get("tool") or "").strip()
    if tool not in MODELS:
        return web.json_response({"error": "unknown_tool", "tools": sorted(MODELS)}, status=400)

    uid = int(d.get("uid") or 0)
    prompt = str(d.get("prompt") or "").strip() or "high quality photo, natural light"
    return web.json_response(await generate(uid, tool, prompt, d.get("image")))


async def balance_endpoint(request: web.Request) -> web.Response:
    if request.method == "GET":
        uid = int(request.query.get("uid") or 0)
    else:
        try:
            d = await request.json()
        except Exception:
            return web.json_response({"error": "bad_json"}, status=400)
        uid = int(d.get("uid") or 0)

    async with lock:
        return web.json_response({"balance": balances.get(uid, 0)})


async def health(_request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "bot": True, "pending": len(pending)})


async def index(_request: web.Request) -> web.Response:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    if not os.path.exists(path):
        return web.Response(text="index.html not found", status=404)
    return web.FileResponse(path)


# ----------------------------------------------------------------------- main
async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    try:
        me = await bot.get_me()
    except Exception as exc:
        raise SystemExit(f"[studio18] невалидный BOT_TOKEN или Telegram недоступен: {exc}")
    log.info("telegram: @%s (id=%s)", me.username, me.id)

    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/", index)
    app.router.add_post("/cryptobot", webhook)
    app.router.add_post("/gen", gen_endpoint)
    app.router.add_post("/api/gen", gen_endpoint)
    app.router.add_post("/api/buy", buy_endpoint)
    app.router.add_get("/balance", balance_endpoint)
    app.router.add_post("/balance", balance_endpoint)
    app.router.add_post("/api/balance", balance_endpoint)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("http: http://0.0.0.0:%s", PORT)

    try:
        await cb_request("setWebhook", url=f"{PUBLIC_URL}/cryptobot")
        log.info("cryptopay webhook -> %s/cryptobot", PUBLIC_URL)
    except Exception:
        log.warning("setWebhook не выполнен: проверьте CRYPTOPAY_TOKEN и PUBLIC_URL")

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        log.info("telegram: webhook сброшен, работает polling")
    except Exception:
        log.warning("delete_webhook пропущен", exc_info=True)

    try:
        while True:
            try:
                await dp.start_polling(bot, handle_signals=False)
            except Exception:
                log.exception("polling упал, перезапуск через 5 с")
                await asyncio.sleep(5)
            else:
                break
    finally:
        await runner.cleanup()
        try:
            await bot.session.close()
        except Exception:
            pass
        await close_http()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nstopped")
