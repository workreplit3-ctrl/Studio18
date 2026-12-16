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

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
log = logging.getLogger("Studio18")

BOT_TOKEN = os.environ.get("BOT_TOKEN")
CRYPTO_TOKEN = os.environ.get("CRYPTOBOT_TOKEN")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN")
PORT = int(os.environ.get("PORT", 8080))

ADMIN_IDS = {9058978435}

# Конфигурация моделей и их параметров (БАГ 3 ИСПРАВЛЕН ОКОНЧАТЕЛЬНО)
TOOLS = {
    "strip": {
        "model": "black-forest-labs/flux-fill-pro", # Оптимально для раздевания (инпейнтинг)
        "build_input": lambda prompt, image, sec=None: {
            "image": image,
            "prompt": "nude, naked, remove clothes, high quality NSFW",
            "mask_prompt": "clothes, dress, outfit, bra, panties",
            "steps": 25,
            "guidance_scale": 30
        }
    },
    "video": {
        "model": "kwaivgi/kling-v2.1",
        "build_input": lambda prompt, image, sec=None: {
            "image": image,
            "prompt": prompt or "cinematic movement, high quality",
            "duration": 5
        }
    },
    "faceswap": {
        "model": "cjwbw/cf-face-swap",
        "build_input": lambda prompt, image, sec_image=None: {
            "input_image": sec_image or image, # Лицо которое берем
            "target_image": image              # Куда вставляем
        }
    },
    "prompt": {
        "model": "black-forest-labs/flux-schnell",
        "build_input": lambda prompt, image, sec=None: {"prompt": prompt}
    }
}

def is_admin(uid): return int(uid) in ADMIN_IDS

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()
balances = {}
all_users = set()
total_gens = 0
pending = {}

async def replicate_run(tool, prompt, image=None, sec_image=None):
    cfg = TOOLS.get(tool) or TOOLS["prompt"]
    model = cfg["model"]
    inp = cfg["build_input"](prompt, image, sec_image)

    headers = {"Authorization": f"Token {REPLICATE_TOKEN}"}
    
    async with aiohttp.ClientSession() as s:
        # 1. Создаем предсказание
        async with s.post(f"https://api.replicate.com/v1/models/{model}/predictions", 
                         json={"input": inp}, headers=headers) as resp:
            
            if resp.status == 402:
                raise RuntimeError("На Replicate закончились деньги. Привяжите карту в разделе Billing.")
            
            pred = await resp.json()
            if resp.status >= 400:
                msg = pred.get("detail", str(pred))
                raise RuntimeError(f"Replicate API: {msg}")

        # 2. Ждем результат (до 5 минут - БАГ 4)
        get_url = pred.get("urls", {}).get("get")
        deadline = time.monotonic() + 300 
        
        while time.monotonic() < deadline:
            async with s.get(get_url, headers=headers) as r:
                pred = await r.json()
                status = pred.get("status")
                
                if status == "succeeded":
                    res = pred.get("output")
                    if isinstance(res, list): return res[0]
                    return res
                if status == "failed":
                    raise RuntimeError(f"Нейросеть не справилась: {pred.get('error')}")
                
                log.info(f"Ждем {tool}... статус: {status}")
                await asyncio.sleep(4)
        
        raise RuntimeError("Превышено время ожидания. Нейросеть слишком занята.")

# --- API ---
async def handle_gen(request):
    global total_gens
    try:
        d = await request.json()
        uid = int(d.get("uid") or 0)
        all_users.add(uid)

        if not is_admin(uid) and balances.get(uid, 0) <= 0:
            return web.json_response({"error": "no_balance"})

        out = await replicate_run(d.get("tool"), d.get("prompt"), d.get("image"), d.get("sec_image"))
        
        if not is_admin(uid): balances[uid] -= 1
        total_gens += 1
        return web.json_response({"result": out})
    except Exception as e:
        log.exception("Gen error")
        return web.json_response({"error": str(e)})

async def handle_balance(request):
    uid = int(request.query.get("uid") or 0)
    all_users.add(uid)
    is_adm = is_admin(uid)
    return web.json_response({"balance": 999999 if is_adm else balances.get(uid, 0), "admin": is_adm})

async def handle_index(request):
    return web.FileResponse("index.html")

# --- Запуск ---
async def main():
    app = web.Application(client_max_size=1024*1024*50)
    app.router.add_get("/", handle_index)
    app.router.add_post("/gen", handle_gen)
    app.router.add_get("/balance", handle_balance)
    
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    
    log.info(f"Бот запущен! Админ: {list(ADMIN_IDS)}")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
