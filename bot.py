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

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
CRYPTO_TOKEN = os.environ.get("CRYPTOBOT_TOKEN", "")
REPLICATE_TOKEN = os.environ.get("REPLICATE_TOKEN", "r8_ZohP33ijz3Bdklus73Ds5esjPXtiXvO2GQPm5")
WALLET = os.environ.get("WALLET", "UQCiOeAJn-OJ5ufBxKGejtgLvZPnyS8PA9XeKOdYGVBBsd2n")
PUBLIC_URL = os.environ.get("PUBLIC_URL") or os.environ.get("RAILWAY_PUBLIC_DOMAIN") or "https://studio18-production.up.railway.app"
if not PUBLIC_URL.startswith("http"):
    PUBLIC_URL = "https://" + PUBLIC_URL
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


bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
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


async def pay_endpoint(request):
    uid = int(request.query.get("uid", "0"))
    url = await create_invoice("5", "100 gens", uid, 100)
    return web.json_response({"url": url})


async def health(request):
    return web.json_response({"ok": True})


STUDIO_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Нейросеть 18+</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#0d0a1a;color:#fff;font-family:system-ui,sans-serif;padding-bottom:64px}
.wrap{max-width:520px;margin:0 auto;padding:16px}
h1{font-size:20px;text-align:center;margin:6px 0}
.bal{text-align:center;opacity:.7;margin-bottom:8px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:14px}
.tile{background:#1b1430;border:1px solid #2c2150;border-radius:14px;padding:16px;text-align:center;cursor:pointer}
.tile:active{background:#2a1f4d}
.tile .ic{font-size:26px;display:block;margin-bottom:6px}
input,textarea{width:100%;box-sizing:border-box;background:#1b1430;border:1px solid #2c2150;color:#fff;border-radius:10px;padding:10px;margin-top:10px}
button{width:100%;margin-top:10px;background:#7c4dff;color:#fff;border:0;border-radius:10px;padding:12px;font-size:16px;cursor:pointer}
button.ghost{background:#241a44}
img{width:100%;border-radius:12px;margin-top:10px}
.nav{position:fixed;left:0;right:0;bottom:0;display:flex;background:#140f26;border-top:1px solid #2c2150}
.nav div{flex:1;text-align:center;padding:12px 0;font-size:12px;opacity:.6;cursor:pointer}
.nav div.on{opacity:1;color:#b79cff}
.pay{background:#1b1430;border:1px solid #2c2150;border-radius:14px;padding:14px;margin-top:10px;text-align:center}
.pay b{color:#b79cff}
</style></head><body>
<div class="wrap">
<h1>Нейросеть 18+</h1>
<div class="bal" id="bal">Баланс: ...</div>
<div id="paybox"></div>
<textarea id="prompt" rows="3" placeholder="Опиши картинку..."></textarea>
<input type="file" id="photo" accept="image/*">
<div class="grid">
<div class="tile" data-tool="video"><span class="ic">🎬</span>Видео</div>
<div class="tile" data-tool="strip"><span class="ic">👗</span>Раздеть</div>
<div class="tile" data-tool="shorts"><span class="ic">🔥</span>Горячие шортс</div>
<div class="tile" data-tool="faceswap"><span class="ic">🙂</span>Замена лица</div>
<div class="tile" data-tool="pose"><span class="ic">🕺</span>Поза</div>
<div class="tile" data-tool="prompt"><span class="ic">✨</span>Свой промпт</div>
<div class="tile" data-tool="costume"><span class="ic">🎭</span>Костюм</div>
</div>
<button id="go">Сгенерировать</button>
<div id="out"></div>
</div>
<div class="nav">
<div class="on" data-tab="gen">Генерации</div>
<div data-tab="hist">История</div>
<div data-tab="chat">Чат</div>
<div data-tab="prof">Профиль</div>
</div>
<script>
let uid=0;
try{uid=(window.Telegram&&Telegram.WebApp&&Telegram.WebApp.initDataUnsafe&&Telegram.WebApp.initDataUnsafe.user&&Telegram.WebApp.initDataUnsafe.user.id)||0;}catch(e){}
let tool='prompt';
async function bal(){try{const r=await fetch('/balance?uid='+uid);const j=await r.json();document.getElementById('bal').textContent='Баланс: '+j.balance;document.getElementById('paybox').innerHTML=j.balance<=0?'<div class="pay">Генерации закончились. <b>Пополнить · 100 генераций</b><br><button class="ghost" onclick="buy()">Пополнить · 100 генераций</button></div>':'';}catch(e){}}
bal();
async function buy(){try{const r=await fetch('/pay?uid='+uid);const j=await r.json();if(j.url){window.open(j.url,'_blank');}}catch(e){}}
document.querySelectorAll('.tile').forEach(t=>t.onclick=()=>{tool=t.dataset.tool;});
document.getElementById('go').onclick=async()=>{
  const out=document.getElementById('out');out.innerHTML='Генерирую...';
  try{
    const r=await fetch('/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({uid:uid,tool:tool,prompt:document.getElementById('prompt').value})});
    const j=await r.json();
    if(j.error){out.textContent='Нет баланса. Купи генерации.';return;}
    let url=j.result;if(Array.isArray(url))url=url[url.length-1];
    out.innerHTML='<img src="'+url+'">';
    bal();
  }catch(e){out.textContent='Ошибка: '+e;}
};
</script></body></html>"""


INDEX_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")


async def studio(request):
    try:
        with open(INDEX_PATH, "r", encoding="utf-8") as f:
            html = f.read()
    except Exception:
        html = STUDIO_HTML
    return web.Response(text=html, content_type="text/html")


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
    app.router.add_get("/pay", pay_endpoint)
    app.router.add_get("/", studio)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    print("server up on", PORT)
    print("studio url:", PUBLIC_URL)
    if not BOT_TOKEN:
        print("WARNING: BOT_TOKEN is empty - bot off, web still up")
    else:
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            print("telegram webhook dropped, using polling")
        except Exception as e:
            print("delete_webhook skipped:", e)
    try:
        await set_cryptobot_webhook()
    except Exception as e:
        print("cryptobot webhook skipped:", e)
    if not BOT_TOKEN:
        while True:
            await asyncio.sleep(3600)
    while True:
        try:
            await dp.start_polling(bot)
        except Exception as e:
            print("polling error, retry in 5s:", e)
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
