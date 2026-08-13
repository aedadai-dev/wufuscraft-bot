import discord
import sqlite3
import aiohttp
import asyncio
from datetime import datetime
from threading import Lock

TOKEN = ""
TG_BOT_TOKEN = ""
CHANNEL_BUTTON = 
ROLE_PLAYER = 
DISCORD_GUILD_ID = 

db_lock = Lock()

def now_str():
    return datetime.now().strftime("%d.%m.%Y %H:%M:%S")

def db_execute(q, p=()):
    with db_lock:
        conn = sqlite3.connect("bot.db")
        cur = conn.cursor()
        cur.execute(q, p)
        conn.commit()
        conn.close()

def db_fetchone(q, p=()):
    with db_lock:
        conn = sqlite3.connect("bot.db")
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(q, p)
        row = cur.fetchone()
        conn.close()
        return row

def init_db():
    db_execute("""
        CREATE TABLE IF NOT EXISTS pending (
            discord_id INTEGER PRIMARY KEY,
            telegram_id INTEGER,
            minecraft TEXT,
            created TEXT
        )
    """)
    print("✅ БД готова")

async def grant_role(discord_id: int):
    """Выдаёт роль пользователю по его Discord ID"""
    async with aiohttp.ClientSession() as s:
        check_url = f"https://discord.com/api/v10/guilds/{DISCORD_GUILD_ID}/members/{discord_id}"
        headers = {"Authorization": f"Bot {TOKEN}"}
        
        async with s.get(check_url, headers=headers) as check:
            if check.status == 404:
                print(f"❌ Пользователь {discord_id} не найден на сервере!")
                return False
        
        url = f"https://discord.com/api/v10/guilds/{DISCORD_GUILD_ID}/members/{discord_id}/roles/{ROLE_PLAYER}"
        async with s.put(url, headers=headers) as r:
            print(f"📡 Выдача роли {ROLE_PLAYER} пользователю {discord_id}: статус {r.status}")
            return r.status == 204

class ApplyModal(discord.ui.Modal, title="Заявка"):
    tg_id = discord.ui.TextInput(label="Telegram ID", required=True)
    mc = discord.ui.TextInput(label="Minecraft ник", required=True)

    async def on_submit(self, i: discord.Interaction):
        await i.response.defer(ephemeral=True)
        
        print(f"📡 Discord ID пользователя: {i.user.id}")
        print(f"📡 Telegram ID получателя: {self.tg_id.value}")

        db_execute("INSERT OR REPLACE INTO pending (discord_id, telegram_id, minecraft, created) VALUES (?, ?, ?, ?)",
                   (i.user.id, self.tg_id.value, self.mc.value, now_str()))
        
        keyboard = {
            "inline_keyboard": [[
                {"text": "✅ Да, это я", "callback_data": f"auto_confirm_{i.user.id}"},
                {"text": "❌ Нет", "callback_data": f"auto_decline_{i.user.id}"}
            ]]
        }
        
        async with aiohttp.ClientSession() as s:
            url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
            await s.post(url, json={
                "chat_id": self.tg_id.value,
                "text": f"🎮 Подтверждение для Discord\nMinecraft: {self.mc.value}\nЭто ты? Нажми 'Да' чтобы получить роль.",
                "reply_markup": keyboard
            })
        
        await i.followup.send("✅ Запрос подтверждения отправлен в Telegram! Нажми 'Да' чтобы получить роль.", ephemeral=True)

class ApplyButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="📝 Подать заявку", style=discord.ButtonStyle.primary)
    
    async def callback(self, i: discord.Interaction):
        await i.response.send_modal(ApplyModal())

class MyClient(discord.Client):
    async def on_ready(self):
            init_db()
            print(f'✅ Бот {self.user} запущен')
            
            try:
                channel = await self.fetch_channel(CHANNEL_BUTTON)
                if channel:
                    async for msg in channel.history(limit=10):
                        if msg.author == self.user:
                            await msg.delete()
                    
                    view = discord.ui.View(timeout=None)
                    view.add_item(ApplyButton())
                    embed = discord.Embed(
                        title="🎮 Получение роли", 
                        description="Нажми на кнопку, укажи Telegram ID и Minecraft ник.\n\n"
                                   "**Важно:** Ты должен быть одобрен в Telegram боте @wufuscraftrequest_bot\n\n"
                                   "Чтобы получить Telegram ID нужно перейти в бота https://t.me/wufuscraftrequest_bot и прописать /myid",
                        color=discord.Color.green()
                    )
                    await channel.send(embed=embed, view=view)
                    print("✅ Кнопка отправлена")
            except Exception as e:
                print(f"❌ Ошибка в on_ready: {e}")

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

client = MyClient(intents=intents)
client.run(TOKEN)