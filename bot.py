import asyncio
import logging
import sqlite3
import time
import re
from datetime import datetime
from threading import Lock
from typing import Optional

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MessageOriginUser,
    Update,
)
from telegram.error import BadRequest, Forbidden, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
import discord

# ==================== НАСТРОЙКИ ====================
TOKEN = ""

ADMIN_GROUP_ID = 

PLAYER_GROUP_LINK = ""
PLAYER_GROUP_ID: Optional[int] = None

DB_PATH = "bot.db"

DISCORD_BOT_TOKEN = ""
DISCORD_GUILD_ID = 
DISCORD_ROLE_ID = 

# ==================== ГЛОБАЛЬНЫЕ ПЕРЕМЕННЫЕ ====================
processed_messages: set[str] = set()
start_time = time.time()
last_activity_time = time.time()

db_lock = Lock()

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO
)
logger = logging.getLogger("wufuscraft_bot")


# ==================== БАЗА ДАННЫХ ====================
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row


def now_str() -> str:
    return datetime.now().strftime("%d.%m.%Y %H:%M:%S")


def init_db() -> None:
    with db_lock:
        cur = db.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS approved_users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                approval_date TEXT,
                approved_by TEXT,
                joined_player_group INTEGER DEFAULT 0,
                join_date TEXT,
                user_chat_id INTEGER
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS rejected_users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                rejection_date TEXT,
                rejected_by TEXT,
                reason TEXT,
                user_chat_id INTEGER
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER UNIQUE,
                original_msg_id INTEGER,
                user_id INTEGER,
                username TEXT,
                chat_id INTEGER,
                request_time TEXT,
                admin_message_id INTEGER
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS original_requests (
                original_msg_id INTEGER PRIMARY KEY,
                user_id INTEGER,
                forwarded_msg_id INTEGER,
                username TEXT,
                chat_id INTEGER
            )
        """)

        # Новая таблица для подтверждений из Discord
        cur.execute("""
            CREATE TABLE IF NOT EXISTS discord_pending_approvals (
                discord_user_id INTEGER PRIMARY KEY,
                telegram_id INTEGER,
                minecraft_nick TEXT,
                discord_username TEXT,
                status TEXT DEFAULT 'pending',
                request_time TEXT
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS discord_granted_roles (
                discord_user_id INTEGER PRIMARY KEY,
                telegram_id INTEGER,
                minecraft_nick TEXT,
                granted_at TEXT,
                discord_username TEXT
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT
            )
        """)

        cur.execute("""
            INSERT OR IGNORE INTO bot_settings (key, value, updated_at)
            VALUES ('player_group_link', ?, ?)
        """, (PLAYER_GROUP_LINK, now_str()))

        db.commit()

    logger.info("✅ База данных SQLite инициализирована")


def db_execute(query: str, params: tuple = ()) -> int:
    with db_lock:
        cur = db.cursor()
        cur.execute(query, params)
        db.commit()
        return cur.rowcount


def db_fetchone(query: str, params: tuple = ()):
    with db_lock:
        cur = db.cursor()
        cur.execute(query, params)
        return cur.fetchone()


def db_fetchall(query: str, params: tuple = ()):
    with db_lock:
        cur = db.cursor()
        cur.execute(query, params)
        return cur.fetchall()


# ==================== ФУНКЦИИ ДЛЯ РАБОТЫ СО ССЫЛКОЙ ====================
def get_player_group_link() -> str:
    """Получает актуальную ссылку на игровую группу из БД"""
    result = db_fetchone("SELECT value FROM bot_settings WHERE key = 'player_group_link'")
    if result:
        return result['value']
    return PLAYER_GROUP_LINK  # fallback


def update_player_group_link(new_link: str) -> None:
    """Обновляет ссылку на игровую группу в БД"""
    db_execute("""
        UPDATE bot_settings 
        SET value = ?, updated_at = ?
        WHERE key = 'player_group_link'
    """, (new_link, now_str()))
    logger.info(f"✅ Ссылка на игровую группу обновлена: {new_link}")


# ==================== КОМАНДА /myid ====================
async def myid_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Отправляет пользователю его Telegram ID"""
    user_id = update.effective_user.id
    await update.message.reply_text(
        f"🆔 **Ваш Telegram ID:** `{user_id}`\n\n"
        f"Скопируйте этот ID и вставьте в заявку на Discord сервере.",
        parse_mode="Markdown"
    )


# ==================== КОМАНДА /newlink ====================
async def handle_newlink_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /newlink [новая_ссылка]
    Обновляет ссылку на игровую группу в БД
    """
    msg = update.effective_message
    if not msg or not msg.from_user:
        return

    chat_id = msg.chat_id
    
    # Проверяем, что команда выполняется в админской группе
    if chat_id != ADMIN_GROUP_ID:
        await context.bot.send_message(chat_id, "❌ Эта команда доступна только в админской группе.")
        return

    # Проверяем права администратора
    try:
        admins = await context.bot.get_chat_administrators(chat_id)
        if not is_admin_in_list(admins, msg.from_user.id):
            await context.bot.send_message(chat_id, "❌ Только администраторы могут использовать эту команду.")
            return
    except Exception as e:
        await context.bot.send_message(chat_id, f"❌ Ошибка проверки прав: {e}")
        return

    text = msg.text
    parts = text.split(maxsplit=1)
    
    # Проверяем, что ссылка указана
    if len(parts) < 2:
        current_link = get_player_group_link()
        await context.bot.send_message(
            chat_id,
            f"❌ **Укажите новую ссылку!**\n\n"
            f"📌 **Формат:** `/newlink https://t.me/+ваша_ссылка`\n\n"
            f"🔗 **Текущая ссылка:**\n{current_link}\n\n"
            f"💡 Чтобы получить новую ссылку для группы:\n"
            f"1. Зайдите в настройки группы\n"
            f"2. Нажмите 'Пригласительные ссылки'\n"
            f"3. Создайте новую ссылку\n"
            f"4. Скопируйте её и используйте в команде",
            parse_mode="Markdown"
        )
        return
    
    new_link = parts[1].strip()
    
    # Проверка на валидность ссылки
    if not new_link.startswith("https://t.me/"):
        await context.bot.send_message(
            chat_id,
            "❌ **Неверный формат ссылки!**\n\n"
            "Ссылка должна начинаться с: `https://t.me/`\n\n"
            "Пример: `/newlink https://t.me/+abc123def`\n"
            "Пример: `/newlink https://t.me/joinchat/abc123`",
            parse_mode="Markdown"
        )
        return
    
    old_link = get_player_group_link()
    
    update_player_group_link(new_link)
    
    await context.bot.send_message(
        chat_id,
        f"✅ **Ссылка на игровую группу успешно обновлена!**\n\n"
        f"📌 **Старая ссылка:**\n`{old_link}`\n\n"
        f"🔗 **Новая ссылка:**\n`{new_link}`\n\n"
        f"📅 **Обновлено:** {now_str()}\n"
        f"👮 **Обновил:** @{msg.from_user.username or 'администратор'}\n\n"
        f"⚠️ Все сообщения со старой ссылкой теперь недействительны!",
        parse_mode="Markdown"
    )
    
    await context.bot.send_message(
        chat_id,
        f"📢 **НОВАЯ ССЫЛКА ДЛЯ ИГРОВОЙ ГРУППЫ!**\n\n"
        f"🔗 {new_link}\n\n"
        f"Используйте эту ссылку для приглашения новых игроков.",
        parse_mode="Markdown"
    )
    """
    /newlink [новая_ссылка]
    Генерирует или обновляет ссылку на игровую группу
    """
    msg = update.effective_message
    if not msg or not msg.from_user:
        return

    chat_id = msg.chat_id
    
    if chat_id != ADMIN_GROUP_ID:
        await context.bot.send_message(chat_id, "❌ Эта команда доступна только в админской группе.")
        return

    try:
        admins = await context.bot.get_chat_administrators(chat_id)
        if not is_admin_in_list(admins, msg.from_user.id):
            await context.bot.send_message(chat_id, "❌ Только администраторы могут использовать эту команду.")
            return
    except Exception as e:
        await context.bot.send_message(chat_id, f"❌ Ошибка проверки прав: {e}")
        return

    text = msg.text
    parts = text.split(maxsplit=1)
    
    if len(parts) < 2:
        try:
            new_link = await context.bot.create_chat_invite_link(
                chat_id=ADMIN_GROUP_ID,
                member_limit=1, 
                creates_join_request=False
            )
            link = new_link.invite_link
            
            update_player_group_link(link)
            
            await context.bot.send_message(
                chat_id,
                f"✅ **Новая ссылка на игровую группу создана!**\n\n"
                f"🔗 {link}\n\n"
                f"⚠️ Старая ссылка больше не действительна.\n"
                f"📅 Обновлено: {now_str()}\n"
                f"👮 Обновил: @{msg.from_user.username or 'администратор'}"
            )
            
        except Exception as e:
            await context.bot.send_message(
                chat_id,
                f"❌ Ошибка при создании ссылки: {e}\n\n"
                "Пожалуйста, укажите ссылку вручную:\n"
                "/newlink https://t.me/+ваша_ссылка"
            )
        return
    
    new_link = parts[1].strip()
    if not new_link.startswith("https://t.me/"):
        await context.bot.send_message(
            chat_id,
            "❌ Неверный формат ссылки.\n"
            "Ссылка должна начинаться с: https://t.me/\n\n"
            "Пример: /newlink https://t.me/+abc123def"
        )
        return
    
    update_player_group_link(new_link)
    
    await context.bot.send_message(
        chat_id,
        f"✅ **Ссылка на игровую группу обновлена!**\n\n"
        f"🔗 {new_link}\n\n"
        f"📅 Обновлено: {now_str()}\n"
        f"👮 Обновил: @{msg.from_user.username or 'администратор'}"
    )
    
    await context.bot.send_message(
        chat_id,
        "📢 **ВНИМАНИЕ!**\n\n"
        "Ссылка на игровую группу была обновлена.\n"
        "Все сообщения с предыдущей ссылкой теперь недействительны."
    )


# ==================== ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ====================
def update_activity_time() -> None:
    global last_activity_time
    last_activity_time = time.time()


def cleanup_old_messages() -> None:
    current_size = len(processed_messages)
    if current_size > 1000:
        logger.info("🧹 Очищаем кэш сообщений: было %s записей", current_size)
        processed_messages.clear()


def log_admin_action(admin_id: int, admin_username: str, action: str, target_user_id=None) -> None:
    log = {
        "timestamp": now_str(),
        "adminId": admin_id,
        "adminUsername": admin_username,
        "action": action,
        "targetUserId": target_user_id,
    }
    logger.info("📝 Admin Action: %s", log)


def extract_forwarded_user(reply_msg):
    origin = getattr(reply_msg, "forward_origin", None)
    if isinstance(origin, MessageOriginUser) and origin.sender_user:
        user = origin.sender_user
        return user.id, user.username
    return None, None


async def handle_send_error(
    error: Exception,
    bot,
    chat_id: int,
    username: Optional[str],
    user_id: int
) -> None:
    username_text = f"@{username}" if username else f"ID: {user_id}"

    if isinstance(error, Forbidden):
        await bot.send_message(
            chat_id,
            f"❌ Не удалось отправить сообщение {username_text}\n"
            f"Пользователь заблокировал бота или бот не может написать первым."
        )
        return

    if isinstance(error, BadRequest):
        desc = str(error)
        if "chat not found" in desc.lower():
            await bot.send_message(
                chat_id,
                f"❌ Не удалось отправить сообщение {username_text}\n"
                f"Чат с пользователем не найден."
            )
            return
        await bot.send_message(chat_id, f"❌ Ошибка при отправке сообщения: {desc}")
        return

    await bot.send_message(
        chat_id,
        f"❌ Ошибка при отправке сообщения пользователю ID: {user_id}\n{error}"
    )


def is_admin_in_list(admins, user_id: int) -> bool:
    return any(admin.user.id == user_id for admin in admins)


async def find_user_by_identifier(identifier: str) -> dict:
    """
    Ищет пользователя по username или ID в БД
    Возвращает: {"status": "approved/rejected/pending/not_found", "data": row}
    """
    if identifier.isdigit():
        user_id = int(identifier)
        # Ищем в одобренных
        approved = db_fetchone("SELECT * FROM approved_users WHERE user_id = ?", (user_id,))
        if approved:
            return {"status": "approved", "data": approved}
        
        # Ищем в отказанных
        rejected = db_fetchone("SELECT * FROM rejected_users WHERE user_id = ?", (user_id,))
        if rejected:
            return {"status": "rejected", "data": rejected}
        
        # Ищем в активных заявках
        request = db_fetchone("SELECT * FROM user_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,))
        if request:
            return {"status": "pending", "data": request}
    else:
        username = identifier.lstrip('@').lower()
        # Ищем в одобренных
        approved = db_fetchone("SELECT * FROM approved_users WHERE LOWER(username) = ?", (username,))
        if approved:
            return {"status": "approved", "data": approved}
        
        # Ищем в отказанных
        rejected = db_fetchone("SELECT * FROM rejected_users WHERE LOWER(username) = ?", (username,))
        if rejected:
            return {"status": "rejected", "data": rejected}
        
        # Ищем в активных заявках
        request = db_fetchone("SELECT * FROM user_requests WHERE LOWER(username) = ? ORDER BY id DESC LIMIT 1", (username,))
        if request:
            return {"status": "pending", "data": request}
    
    return {"status": "not_found", "data": None}


# ==================== ФУНКЦИИ ДЛЯ DISCORD ====================
async def send_discord_role_request(discord_user_id: int, telegram_id: int, minecraft_nick: str, discord_username: str):
    """Отправляет запрос на подтверждение в Discord через webhook или сохраняет в БД"""
    db_execute("""
        INSERT OR REPLACE INTO discord_pending_approvals 
        (discord_user_id, telegram_id, minecraft_nick, discord_username, request_time, status)
        VALUES (?, ?, ?, ?, ?, 'pending')
    """, (discord_user_id, telegram_id, minecraft_nick, discord_username, now_str()))
    


async def grant_discord_role(discord_user_id: int, minecraft_nick: str):
    """Выдаёт роль в Discord (через Discord бот или HTTP запрос)"""
    try:
        import aiohttp
        async with aiohttp.ClientSession() as session:
            url = f"https://discord.com/api/v10/guilds/{DISCORD_GUILD_ID}/members/{discord_user_id}/roles/{DISCORD_ROLE_ID}"
            headers = {
                "Authorization": f"Bot {DISCORD_BOT_TOKEN}",
                "Content-Type": "application/json"
            }
            async with session.put(url, headers=headers) as resp:
                if resp.status == 204:
                    logger.info(f"✅ Роль выдана Discord пользователю {discord_user_id}")
                    return True
                else:
                    logger.error(f"❌ Ошибка выдачи роли: {resp.status}")
                    return False
    except Exception as e:
        logger.error(f"❌ Ошибка при запросе к Discord: {e}")
        return False


# ==================== НОВЫЕ КОМАНДЫ ДЛЯ DISCORD ====================
async def discord_confirm_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка подтверждения из Discord кнопок"""
    query = update.callback_query
    if not query:
        return
    
    await query.answer()
    
    data = query.data
    user_id = query.from_user.id
    
    
    if data.startswith("discord_confirm_"):
        discord_user_id = int(data.split("_")[2])
        pending = db_fetchone(
            "SELECT * FROM discord_pending_approvals WHERE discord_user_id = ? AND telegram_id = ? AND status = 'pending'",
            (discord_user_id, user_id)
        )
        
        if not pending:
            await query.edit_message_text(
                "❌ Заявка не найдена или уже обработана.\n"
                "Возможно, прошло слишком много времени."
            )
            return
        
        db_execute("""
            UPDATE discord_pending_approvals SET status = 'confirmed' WHERE discord_user_id = ?
        """, (discord_user_id,))
        
        db_execute("""
            INSERT OR REPLACE INTO discord_granted_roles 
            (discord_user_id, telegram_id, minecraft_nick, granted_at, discord_username)
            VALUES (?, ?, ?, ?, ?)
        """, (discord_user_id, user_id, pending['minecraft_nick'], now_str(), pending['discord_username']))
        
        role_granted = await grant_discord_role(discord_user_id, pending['minecraft_nick'])
        
        if role_granted:
            await query.edit_message_text(
                f"✅ **Подтверждено!**\n\n"
                f"Ваш Discord аккаунт получил роль на сервере WufusCraft!\n"
                f"🎮 Minecraft ник: `{pending['minecraft_nick']}`\n\n"
                f"Добро пожаловать! 🎉",
                parse_mode="Markdown"
            )
        else:
            await query.edit_message_text(
                f"✅ **Подтверждено!**\n\n"
                f"Ваш Discord аккаунт получит роль в ближайшее время.\n"
                f"🎮 Minecraft ник: `{pending['minecraft_nick']}`\n\n"
                f"Если роль не появилась через 5 минут, обратитесь к администратору.",
                parse_mode="Markdown"
            )
        
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            f"✅ Пользователь Telegram подтвердил получение роли!\n"
            f"Discord ID: `{discord_user_id}`\n"
            f"Minecraft ник: `{pending['minecraft_nick']}`\n"
            f"Telegram ID: `{user_id}`"
        )
    
    elif data.startswith("discord_decline_"):
        discord_user_id = int(data.split("_")[2])
        
        db_execute("""
            UPDATE discord_pending_approvals SET status = 'declined' WHERE discord_user_id = ?
        """, (discord_user_id,))
        
        await query.edit_message_text(
            "❌ Вы отказались от получения роли.\n"
            "Если это ошибка, подайте заявку заново на Discord сервере."
        )
        
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            f"❌ Пользователь Telegram отказался от получения роли!\n"
            f"Discord ID: `{discord_user_id}`\n"
            f"Telegram ID: `{user_id}`"
        )


async def discord_start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда /start для получения ID"""
    user_id = update.effective_user.id
    username = update.effective_user.username or "без_username"
    
    await update.message.reply_text(
        f"🤖 **WufusCraft Verification Bot**\n\n"
        f"Ваш Telegram ID: `{user_id}`\n\n"
        f"📌 **Для получения роли на Discord сервере:**\n"
        f"1. Скопируйте этот ID: `{user_id}`\n"
        f"2. Перейдите на Discord сервер WufusCraft\n"
        f"3. Нажмите кнопку **📝 Подать заявку**\n"
        f"4. Вставьте этот ID в поле 'Telegram ID'\n"
        f"5. Укажите ваш Minecraft ник\n\n"
        f"После одобрения администратором, вы получите уведомление здесь!",
        parse_mode="Markdown"
    )


async def periodic_ping(application: Application) -> None:
    while True:
        await asyncio.sleep(300)

        inactive_seconds = int(time.time() - last_activity_time)
        inactive_minutes = inactive_seconds // 60

        approved = db_fetchone("SELECT COUNT(*) AS count FROM approved_users")
        rejected = db_fetchone("SELECT COUNT(*) AS count FROM rejected_users")

        logger.info("🔄 Автопинг: %s", now_str())
        logger.info("⏰ Неактивен: %s минут", inactive_minutes)
        logger.info(
            "📊 Статистика: %s одобренных, %s отказанных",
            approved["count"] if approved else 0,
            rejected["count"] if rejected else 0,
        )
        try:
            bot_info = await application.bot.get_me()
            logger.info("🤖 Бот активен: @%s", bot_info.username)
        except Exception as error:
            logger.error("Ошибка при проверке статуса бота: %s", error)


async def periodic_cleanup() -> None:
    while True:
        await asyncio.sleep(60)
        cleanup_old_messages()


async def check_bot_permissions(application: Application) -> None:
    try:
        bot_user = await application.bot.get_me()
        logger.info("🤖 Бот: @%s", bot_user.username)

        admins = await application.bot.get_chat_administrators(ADMIN_GROUP_ID)
        bot_is_admin = any(admin.user.id == bot_user.id for admin in admins)

        if not bot_is_admin:
            logger.warning("⚠️ ВНИМАНИЕ: Бот не является администратором группы!")
            logger.warning("⚠️ Добавьте бота в группу и сделайте его админом")
        else:
            logger.info("✅ Бот является администратором группы")

    except Exception as error:
        logger.error("❌ Ошибка проверки прав бота: %s", error)


async def post_init(application: Application) -> None:
    logger.info("🤖 Бот WufusCraft запущен!")
    logger.info("🕒 Время запуска: %s", now_str())

    await application.bot.delete_webhook(drop_pending_updates=False)
    logger.info("🪝 Webhook удалён")

    await check_bot_permissions(application)
    application.bot_data["ping_task"] = asyncio.create_task(periodic_ping(application))
    application.bot_data["cleanup_task"] = asyncio.create_task(periodic_cleanup())


async def post_shutdown(application: Application) -> None:
    for key in ("ping_task", "cleanup_task"):
        task = application.bot_data.get(key)
        if task:
            task.cancel()


# ==================== ОБРАБОТКА CALLBACK ====================
async def on_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.message:
        return
    
    await query.answer()
    data = query.data
    query_chatId = query.from_user.id
    
    print(f"🔴 ПОЛУЧЕН CALLBACK: {data}")  # Для отладки
    
    if data.startswith("auto_confirm_"):
        discord_id = int(data.split("_")[2])
        
        print(f"🎯 Получен запрос на выдачу роли для Discord ID: {discord_id}")

        user_id = query.from_user.id
        
        approved_user = db_fetchone("SELECT * FROM approved_users WHERE user_id = ?", (user_id,))

        if not approved_user:
            await query.edit_message_text("❌ Вам нужно быть одобренным, чтобы получить роли на сервере.")
            print(f"⛔ Неодобренный пользователь {user_id} пытался получить роль!")
            return

        import aiohttp
        async with aiohttp.ClientSession() as s:
            headers = {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}
            
            member_url = f"https://discord.com/api/v10/guilds/{DISCORD_GUILD_ID}/members/{discord_id}"
            async with s.get(member_url, headers=headers) as resp:
                if resp.status == 200:
                    user_data = await resp.json()
                    print(f"✅ Пользователь {user_data['user']['username']} найден на сервере")
                else:
                    print(f"❌ Пользователь {discord_id} не найден на сервере (код {resp.status})")
                    await query.edit_message_text("❌ Ты не найден на сервере! Зайди на сервер и нажми кнопку заново.")
                    return
            
            url = f"https://discord.com/api/v10/guilds/{DISCORD_GUILD_ID}/members/{discord_id}/roles/{DISCORD_ROLE_ID}"
            async with s.put(url, headers=headers) as resp:
                if resp.status == 204:
                    await query.edit_message_text("✅ Роль выдана! Добро пожаловать на сервер!")
                    print(f"✅ Роль {DISCORD_ROLE_ID} выдана пользователю {discord_id}")
                else:
                    await query.edit_message_text(f"❌ Ошибка выдачи роли. Код: {resp.status}")
                    print(f"❌ Ошибка выдачи роли {discord_id}: {resp.status}")
        return
    
    if data.startswith("auto_decline_"):
        await query.edit_message_text("❌ Отказ. Роль не выдана.")
        return
    
    # ===== ОСТАЛЬНЫЕ ОБРАБОТЧИКИ (ТГ ЗАЯВКИ) =====
    chat_id = query.message.chat_id
    user_id = query.from_user.id
    username = query.from_user.username or "без_username"

    if chat_id != ADMIN_GROUP_ID:
        logger.warning("⚠️ Попытка нажатия из чужого чата: %s", chat_id)
        return

    try:
        admins = await context.bot.get_chat_administrators(chat_id)
        admin_ids = [admin.user.id for admin in admins]

        if user_id not in admin_ids:
            logger.warning("⛔️ НЕ-АДМИН (%s) пытался нажать кнопку!", user_id)
            await context.bot.send_message(
                chat_id,
                f"🚨 ВНИМАНИЕ!\n"
                f"Пользователь @{username} (ID: {user_id})\n"
                f"пытался нажать админскую кнопку: {data}"
            )
            return

        if data.startswith("approve_"):
            target_user_id = int(data.split("_")[1])
            await approve_user(target_user_id, query, context)
            return

        if data.startswith("reject_"):
            target_user_id = int(data.split("_")[1])
            await reject_user(target_user_id, query, context)
            return

        if data.startswith("write_"):
            target_user_id = int(data.split("_")[1])
            row = db_fetchone("SELECT * FROM user_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1", (target_user_id,))
            if row:
                await context.bot.send_message(chat_id, f"📝 Чтобы написать пользователю, используйте:\n/say {target_user_id} ваш текст")
            return

        if data.startswith("restore_"):
            await handle_restore_callback(update, context)
            return

    except Exception as error:
        logger.error("❌ Ошибка при проверке админа: %s", error)
        await context.bot.send_message(chat_id, "❌ Ошибка проверки прав.")


# ==================== PRIVATE ====================
async def handle_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not msg.from_user:
        return

    text = msg.text
    chat_id = msg.chat_id
    user_id = msg.from_user.id
    username = msg.from_user.username or "Неизвестно"

    if text == "/myid":
        await myid_command(update, context)
        return

    reject_data = db_fetchone("SELECT * FROM rejected_users WHERE user_id = ?", (user_id,))
    if reject_data:
        await context.bot.send_message(
            chat_id,
            f"❌ Ваша заявка была отклонена {reject_data['rejection_date']}.\n\n"
            "С уважением, администрация WufusCraft"
        )
        return

    if text == "/start":
        welcome_message = (
            "Вас приветствует бот для приема заявок на сервер WufusCraft! "
            "Чтобы попасть на сервер вам нужно просто заполнить эту анкету и отправить её сюда:\n\n"
            "1. Укажите ваш ник в Minecraft:\n"
            "2. Сколько вам лет?:\n"
            "3. Вы играете на лицензионной версии Minecraft? (Да, лицензия/Нет, пиратка):\n"
            "4. На какой последней версии Minecraft вы играли и играли ли вы с модами? Опишите свой опыт:\n"
            "5. Вы когда-нибудь играли на серверах Minecraft, если да, то каких?:\n"
            '6. Знаете ли вы, что такое "гриферство"? Опишите значение этого термина:\n'
            "7. Умеете ли вы красиво строить? "
            "(Да/Не могу строить/В целом не умею, но могу построить что-нибудь по гайдам):\n"
            "8. Что вы планируете делать на сервере?\n"
            "9. Вы соглашаетесь с правилами данного сервера "
            '(Не гриферить, не убивать за "просто так", не руинить игру другим игрокам сервера, '
            "а также не разрушать их постройки)?\n\n"
            "📝 Просто ответьте на все вопросы одним сообщением и отправьте мне."
        )
        await context.bot.send_message(chat_id, welcome_message)
        return

    # Проверка на уже одобренных
    approved_data = db_fetchone("SELECT * FROM approved_users WHERE user_id = ?", (user_id,))
    if approved_data:
        await context.bot.send_message(
            chat_id,
            "✅ Вы уже одобрены!\n\n"
            "Вот ваша ссылка для вступления в игровую группу:\n"
            f"{get_player_group_link()}\n\n"
            f"Дата одобрения: {approved_data['approval_date']}\n"
            f"Одобрил: {approved_data['approved_by']}\n\n"
            "После вступления в группу вы получите IP сервера и все необходимые инструкции."
        )
        return

    # Отправка заявки (любой текст кроме команд)
    if text and text != "/start" and text != "/myid":
        await context.bot.send_message(
            chat_id,
            "📨 Ваша заявка отправлена на модерацию. Ожидайте решения администраторов."
        )

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Одобрить", callback_data=f"approve_{user_id}"),
                InlineKeyboardButton("❌ Отказать", callback_data=f"reject_{user_id}"),
            ],
            [
                InlineKeyboardButton("👁 Посмотреть профиль", url=f"tg://user?id={user_id}"),
                InlineKeyboardButton("💬 Написать", callback_data=f"write_{user_id}"),
            ],
        ])

        header_msg = await context.bot.send_message(
            ADMIN_GROUP_ID,
            "📋 НОВАЯ ЗАЯВКА НА WUFUSCRAFT\n"
            f"👤 Пользователь: @{username if username else 'без_username'}\n"
            f"🆔 ID: {user_id}\n"
            "📝 Ответы на анкету:",
            reply_markup=keyboard
        )

        forwarded_msg = await context.bot.forward_message(
            chat_id=ADMIN_GROUP_ID,
            from_chat_id=chat_id,
            message_id=msg.message_id
        )

        db_execute("DELETE FROM user_requests WHERE user_id = ?", (user_id,))
        db_execute("DELETE FROM original_requests WHERE user_id = ?", (user_id,))

        db_execute(
            """
            INSERT INTO user_requests
            (message_id, original_msg_id, user_id, username, chat_id, request_time, admin_message_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                forwarded_msg.message_id,
                msg.message_id,
                user_id,
                username,
                chat_id,
                now_str(),
                header_msg.message_id,
            )
        )
        db_execute(
            """
            INSERT OR REPLACE INTO original_requests
            (original_msg_id, user_id, forwarded_msg_id, username, chat_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                msg.message_id,
                user_id,
                forwarded_msg.message_id,
                username,
                chat_id,
            )
        )


# ==================== APPROVE / REJECT ====================
async def approve_user(
    user_id: int,
    query,
    context: ContextTypes.DEFAULT_TYPE
) -> None:
    admin_message_id = query.message.message_id if query.message else None

    request_data = db_fetchone(
        """
        SELECT * FROM user_requests
        WHERE admin_message_id = ? OR user_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (admin_message_id, user_id)
    )

    if not request_data:
        await query.answer("Заявка не найдена", show_alert=False)
        return

    existing = db_fetchone(
        "SELECT * FROM approved_users WHERE user_id = ?",
        (user_id,)
    )
    if existing:
        await query.answer("Пользователь уже одобрен ранее", show_alert=False)
        return

    try:
        approval_message = (
            "🎉 Поздравляем! Ваша заявка на сервер WufusCraft одобрена!\n\n"
            "Теперь вы можете вступить в нашу ИГРОВУЮ группу по ссылке:\n"
            f"{get_player_group_link()}\n\n"
            "В группе вы найдете:\n"
            "• IP-адрес сервера Minecraft\n"
            "• Актуальные правила сервера\n"
            "• Расписание ивентов и событий\n"
            "• Общение с другими игроками\n"
            "• Обновления и новости сервера\n\n"
            "Добро пожаловать в наше сообщество! 🎮"
        )

        await context.bot.send_message(request_data["chat_id"], approval_message)

        db_execute("DELETE FROM rejected_users WHERE user_id = ?", (user_id,))
        db_execute(
            """
            INSERT OR REPLACE INTO approved_users
            (user_id, username, approval_date, approved_by, user_chat_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                user_id,
                request_data["username"],
                now_str(),
                query.from_user.username or "администратор",
                request_data["chat_id"],
            )
        )

        db_execute("DELETE FROM user_requests WHERE user_id = ?", (user_id,))
        db_execute("DELETE FROM original_requests WHERE user_id = ?", (user_id,))

        await query.answer("Пользователь одобрен и получил ссылку на игровую группу")

        await context.bot.edit_message_text(
            "✅ ЗАЯВКА ОДОБРЕНА - WUFUSCRAFT\n"
            f"👤 Пользователь: @{request_data['username']}\n"
            f"🆔 ID: {user_id}\n"
            f"⏰ Время одобрения: {now_str()}\n"
            f"👮 Одобрил: @{query.from_user.username or 'администратор'}\n"
            "🔗 Ссылка на игровую группу отправлена",
            chat_id=ADMIN_GROUP_ID,
            message_id=request_data["admin_message_id"],
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("💬 Написать", callback_data=f"write_{user_id}"),
                    InlineKeyboardButton("✅ Одобрено", callback_data="already_approved"),
                ]
            ])
        )

        await context.bot.send_message(
            ADMIN_GROUP_ID,
            f"✅ @{request_data['username']} одобрен для вступления на сервер! "
            "Ссылка на игровую группу отправлена."
        )

    except Exception as error:
        logger.error("Error approving user: %s", error)
        await query.answer("Ошибка при одобрении", show_alert=False)


async def reject_user(
    user_id: int,
    query,
    context: ContextTypes.DEFAULT_TYPE
) -> None:
    admin_message_id = query.message.message_id if query.message else None
    request_data = db_fetchone(
        """
        SELECT * FROM user_requests
        WHERE admin_message_id = ? OR user_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (admin_message_id, user_id)
    )

    if not request_data:
        await query.answer("Заявка не найдена", show_alert=False)
        return

    existing = db_fetchone(
        "SELECT * FROM rejected_users WHERE user_id = ?",
        (user_id,)
    )
    if existing:
        await query.answer("Пользователь уже был отказан ранее", show_alert=False)
        return

    try:
        await context.bot.send_message(
            request_data["chat_id"],
            "❌ К сожалению, ваша заявка на сервер WufusCraft была отклонена администратором.\n\n"
            "С уважением, администрация WufusCraft"
        )

        db_execute("DELETE FROM approved_users WHERE user_id = ?", (user_id,))
        db_execute(
            """
            INSERT OR REPLACE INTO rejected_users
            (user_id, username, rejection_date, rejected_by, user_chat_id, reason)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                request_data["username"],
                now_str(),
                query.from_user.username or "администратор",
                request_data["chat_id"],
                "Не указана",
            )
        )

        db_execute("DELETE FROM user_requests WHERE user_id = ?", (user_id,))
        db_execute("DELETE FROM original_requests WHERE user_id = ?", (user_id,))

        await query.answer("Заявка отклонена, пользователь добавлен в список отказанных")

        await context.bot.edit_message_text(
            "❌ ЗАЯВКА ОТКЛОНЕНА - WUFUSCRAFT\n"
            f"👤 Пользователь: @{request_data['username']}\n"
            f"🆔 ID: {user_id}\n"
            f"⏰ Время отклонения: {now_str()}\n"
            f"👮 Отклонил: @{query.from_user.username or 'администратор'}\n"
            "🚫 Добавлен в список отказанных",
            chat_id=ADMIN_GROUP_ID,
            message_id=request_data["admin_message_id"],
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("💬 Написать причину", callback_data=f"write_{user_id}"),
                    InlineKeyboardButton("❌ Отклонено", callback_data="already_rejected"),
                ]
            ])
        )

    except Exception as error:
        logger.error("Error rejecting user: %s", error)
        await query.answer("Ошибка при отклонении", show_alert=False)


async def handle_restore_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    
    await query.answer()
    
    if query.data.startswith("restore_"):
        user_id = int(query.data.split("_")[1])
        
        rejected = db_fetchone("SELECT * FROM rejected_users WHERE user_id = ?", (user_id,))
        
        if not rejected:
            await query.edit_message_text("❌ Пользователь не найден в списке отказанных")
            return

        db_execute("DELETE FROM rejected_users WHERE user_id = ?", (user_id,))
        db_execute(
            """
            INSERT INTO user_requests (user_id, username, request_time, chat_id)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, rejected["username"], now_str(), rejected["user_chat_id"])
        )
        
        await query.edit_message_text(
            f"✅ Пользователь @{rejected['username']} (ID: {user_id}) восстановлен из отказанных!\n"
            "Теперь его можно одобрить командой /approve"
        )
        
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            f"🔄 Администратор @{query.from_user.username} восстановил пользователя @{rejected['username']} (ID: {user_id}) из списка отказанных.\n"
            "Теперь можно подать новую заявку."
        )


async def handle_approve_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /approve [user_id или @username]
    Может одобрить пользователя даже если у него нет заявки
    """
    msg = update.effective_message
    if not msg or not msg.from_user:
        return
    
    chat_id = msg.chat_id
    if chat_id != ADMIN_GROUP_ID:
        return
    
    text = msg.text
    parts = text.split(maxsplit=1)
    
    if len(parts) < 2:
        await context.bot.send_message(chat_id, "❌ Укажите пользователя!\n/approve @username\n/approve 123456789")
        return
    
    identifier = parts[1].strip()
    result = await find_user_by_identifier(identifier)
    if result["status"] == "approved":
        await context.bot.send_message(chat_id, f"✅ @{result['data']['username']} уже одобрен!")
        return
    
    if result["status"] == "rejected":
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Восстановить и одобрить", callback_data=f"restore_{result['data']['user_id']}"),
            InlineKeyboardButton("❌ Отмена", callback_data="cancel")
        ]])
        await context.bot.send_message(
            chat_id,
            f"⚠️ @{result['data']['username']} был ОТКАЗАН. Восстановить и одобрить?",
            reply_markup=keyboard
        )
        return
    
    if result["status"] == "pending":
        user_id = result["data"]["user_id"]
        
        class FakeQuery:
            def __init__(self, message, from_user, data):
                self.message = message
                self.from_user = from_user
                self.data = data
            async def answer(self, *args, **kwargs):
                return None
        
        fake_query = FakeQuery(msg, msg.from_user, f"approve_{user_id}")
        await approve_user(user_id, fake_query, context)
        await context.bot.send_message(chat_id, f"✅ @{result['data']['username']} одобрен!")
        return
    
    if result["status"] == "not_found":
        try:
            if identifier.isdigit():
                user_id = int(identifier)
                user_info = await context.bot.get_chat(user_id)
                username = user_info.username or f"user_{user_id}"
                first_name = user_info.first_name or "Неизвестно"
                
                keyboard = InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ Да, одобрить", callback_data=f"force_approve_{user_id}"),
                    InlineKeyboardButton("❌ Отмена", callback_data="cancel")
                ]])
                
                await context.bot.send_message(
                    chat_id,
                    f"⚠️ Пользователь {identifier} не найден в базе данных бота.\n\n"
                    f"👤 Информация из Telegram:\n"
                    f"ID: {user_id}\n"
                    f"Имя: {first_name}\n"
                    f"Username: @{username if username else 'нет'}\n\n"
                    f"❓ Хотите одобрить этого пользователя без заявки?\n"
                    f"(Ему будет отправлено сообщение об одобрении и ссылка на игровую группу)",
                    reply_markup=keyboard
                )
            else:
                await context.bot.send_message(
                    chat_id,
                    f"❌ Не удалось найти пользователя {identifier}.\n\n"
                    f"💡 Чтобы одобрить пользователя без заявки, используйте его числовой ID:\n"
                    f"/approve 123456789\n\n"
                    f"Как получить ID? Напишите боту @userinfobot"
                )
                
        except Exception as e:
            await context.bot.send_message(
                chat_id,
                f"❌ Не удалось найти пользователя {identifier}.\nОшибка: {e}\n\n"
                f"💡 Используйте числовой ID: /approve 123456789"
            )
        return


async def handle_reject_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /reject [user_id или @username] [причина]
    Может отклонить пользователя даже если у него нет заявки
    """
    msg = update.effective_message
    if not msg or not msg.from_user:
        return
    
    chat_id = msg.chat_id
    if chat_id != ADMIN_GROUP_ID:
        return
    
    text = msg.text
    parts = text.split(maxsplit=2)
    
    if len(parts) < 2:
        await context.bot.send_message(
            chat_id,
            "❌ Укажите пользователя!\n/reject @username причина\n/reject 123456789 причина"
        )
        return
    
    identifier = parts[1].strip()
    reason = parts[2] if len(parts) > 2 else None
    
    result = await find_user_by_identifier(identifier)
    
    if result["status"] == "rejected":
        await context.bot.send_message(chat_id, f"❌ @{result['data']['username']} уже отклонён!")
        return
    
    if result["status"] == "approved":
        await context.bot.send_message(
            chat_id,
            f"⚠️ @{result['data']['username']} уже ОДОБРЕН.\nИспользуйте /unapprove сначала"
        )
        return
    
    if result["status"] == "pending":
        user_id = result["data"]["user_id"]
        
        class FakeQuery:
            def __init__(self, message, from_user, data):
                self.message = message
                self.from_user = from_user
                self.data = data
            async def answer(self, *args, **kwargs):
                return None
        
        fake_query = FakeQuery(msg, msg.from_user, f"reject_{user_id}")
        await reject_user(user_id, fake_query, context)
        
        reason_text = f" с причиной: {reason}" if reason else ""
        await context.bot.send_message(chat_id, f"❌ @{result['data']['username']} отклонён{reason_text}!")
        return
    
    if result["status"] == "not_found":
        try:
            if identifier.isdigit():
                user_id = int(identifier)
                user_info = await context.bot.get_chat(user_id)
                username = user_info.username or f"user_{user_id}"
                first_name = user_info.first_name or "Неизвестно"
                
                keyboard = InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ Да, отклонить", callback_data=f"force_reject_{user_id}"),
                    InlineKeyboardButton("❌ Отмена", callback_data="cancel")
                ]])
                
                reason_text = f"\n📝 Причина: {reason}" if reason else ""
                
                await context.bot.send_message(
                    chat_id,
                    f"⚠️ Пользователь {identifier} не найден в базе данных бота.\n\n"
                    f"👤 Информация из Telegram:\n"
                    f"ID: {user_id}\n"
                    f"Имя: {first_name}\n"
                    f"Username: @{username if username else 'нет'}{reason_text}\n\n"
                    f"❓ Хотите отклонить этого пользователя?\n"
                    f"(Он будет добавлен в чёрный список и не сможет подать заявку)",
                    reply_markup=keyboard
                )
            else:
                await context.bot.send_message(
                    chat_id,
                    f"❌ Не удалось найти пользователя {identifier}.\n\n"
                    f"💡 Чтобы отклонить пользователя без заявки, используйте его числовой ID:\n"
                    f"/reject 123456789 причина"
                )
                
        except Exception as e:
            await context.bot.send_message(
                chat_id,
                f"❌ Не удалось найти пользователя {identifier}.\nОшибка: {e}"
            )
        return
    

async def force_approve_user(user_id: int, query, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Принудительное одобрение пользователя без заявки"""
    try:
        user_info = await context.bot.get_chat(user_id)
        username = user_info.username or f"user_{user_id}"
        user_chat_id = user_id
        
        approval_message = (
            f"🎉 Администратор одобрил вашу заявку на сервер WufusCraft!\n\n"
            f"🔗 Вот ссылка для вступления в игровую группу:\n"
            f"{get_player_group_link()}\n\n"
            f"👮 Одобрил: @{query.from_user.username or 'администратор'}\n"
            f"📅 Дата: {now_str()}\n\n"
            f"Добро пожаловать! 🎮"
        )
        
        await context.bot.send_message(user_chat_id, approval_message)
        
        db_execute("DELETE FROM rejected_users WHERE user_id = ?", (user_id,))
        db_execute("""
            INSERT OR REPLACE INTO approved_users
            (user_id, username, approval_date, approved_by, user_chat_id)
            VALUES (?, ?, ?, ?, ?)
        """, (
            user_id,
            username,
            now_str(),
            query.from_user.username or "администратор",
            user_chat_id,
        ))
        
        await query.answer("Пользователь одобрен!")
        await query.edit_message_text(
            f"✅ Пользователь @{username} (ID: {user_id}) принудительно ОДОБРЕН!\n"
            f"👮 Одобрил: @{query.from_user.username or 'администратор'}\n"
            f"🔗 Ссылка на группу отправлена"
        )
        
    except Exception as e:
        logger.error(f"Error force approving user: {e}")
        await query.answer("Ошибка при одобрении", show_alert=True)


async def force_reject_user(user_id: int, query, context: ContextTypes.DEFAULT_TYPE, reason: str = None) -> None:
    """Принудительное отклонение пользователя без заявки"""
    try:
        user_info = await context.bot.get_chat(user_id)
        username = user_info.username or f"user_{user_id}"
        user_chat_id = user_id
        
        reason_text = f"\n\n📝 Причина: {reason}" if reason else ""
        
        await context.bot.send_message(
            user_chat_id,
            f"❌ Ваша заявка на сервер WufusCraft была отклонена администратором.{reason_text}\n\n"
            "С уважением, администрация"
        )
        
        db_execute("DELETE FROM approved_users WHERE user_id = ?", (user_id,))
        db_execute("""
            INSERT OR REPLACE INTO rejected_users
            (user_id, username, rejection_date, rejected_by, user_chat_id, reason)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            username,
            now_str(),
            query.from_user.username or "администратор",
            user_chat_id,
            reason or "Отклонён администратором",
        ))
        
        await query.answer("Пользователь отклонён!")
        await query.edit_message_text(
            f"❌ Пользователь @{username} (ID: {user_id}) принудительно ОТКЛОНЁН!\n"
            f"👮 Отклонил: @{query.from_user.username or 'администратор'}\n"
            f"📝 Причина: {reason or 'не указана'}"
        )
        
    except Exception as e:
        logger.error(f"Error force rejecting user: {e}")
        await query.answer("Ошибка при отклонении", show_alert=True)

async def handle_unreject_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /unreject [user_id или @username]
    Удаляет пользователя из списка отказанных
    """
    msg = update.effective_message
    if not msg or not msg.from_user:
        return
    
    chat_id = msg.chat_id
    if chat_id != ADMIN_GROUP_ID:
        return
    
    text = msg.text
    parts = text.split(maxsplit=1)
    
    if len(parts) < 2:
        await context.bot.send_message(
            chat_id,
            "❌ Укажите пользователя!\n\n"
            "Примеры:\n"
            "/unreject 123456789\n"
            "/unreject @username"
        )
        return
    
    identifier = parts[1].strip()
    
    result = await find_user_by_identifier(identifier)
    
    if result["status"] != "rejected":
        await context.bot.send_message(
            chat_id,
            f"❌ Пользователь {identifier} не найден в списке отказанных."
        )
        return
    
    user_id = result["data"]["user_id"]
    username = result["data"]["username"]
    
    db_execute("DELETE FROM rejected_users WHERE user_id = ?", (user_id,))
    
    db_execute(
        """
        INSERT INTO user_requests (user_id, username, request_time, chat_id)
        VALUES (?, ?, ?, ?)
        """,
        (user_id, username, now_str(), result["data"]["user_chat_id"])
    )
    
    await context.bot.send_message(
        chat_id,
        f"✅ Пользователь @{username} (ID: {user_id}) удалён из списка отказанных!\n"
        "Теперь он может подать новую заявку или вы можете одобрить его через /approve"
    )


async def handle_unapprove_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /unapprove [user_id или @username]
    Удаляет пользователя из списка одобренных и перемещает в отказанные
    """
    msg = update.effective_message
    if not msg or not msg.from_user:
        return
    
    chat_id = msg.chat_id
    if chat_id != ADMIN_GROUP_ID:
        return
    
    text = msg.text
    parts = text.split(maxsplit=2)
    
    if len(parts) < 2:
        await context.bot.send_message(
            chat_id,
            "❌ Укажите пользователя!\n\n"
            "Примеры:\n"
            "/unapprove 123456789\n"
            "/unapprove @username\n"
            "/unapprove username Причина отзыва одобрения"
        )
        return
    
    identifier = parts[1].strip()
    reason = parts[2] if len(parts) > 2 else "Причина не указана"
    
    result = await find_user_by_identifier(identifier)
    
    if result["status"] != "approved":
        await context.bot.send_message(
            chat_id,
            f"❌ Пользователь {identifier} не найден в списке одобренных."
        )
        return
    
    user_id = result["data"]["user_id"]
    username = result["data"]["username"]
    user_chat_id = result["data"]["user_chat_id"]
    
    db_execute("DELETE FROM approved_users WHERE user_id = ?", (user_id,))
    
    db_execute(
        """
        INSERT OR REPLACE INTO rejected_users
        (user_id, username, rejection_date, rejected_by, user_chat_id, reason)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, username, now_str(), msg.from_user.username or "администратор", user_chat_id, reason)
    )
    
    db_execute("DELETE FROM user_requests WHERE user_id = ?", (user_id,))
    
    try:
        await context.bot.send_message(
            user_chat_id,
            f"❌ Ваше одобрение на сервер WufusCraft было отозвано администратором.\n\n"
            f"Причина: {reason}\n\n"
            "С уважением, администрация WufusCraft"
        )
    except Exception as e:
        logger.error(f"Не удалось уведомить пользователя: {e}")
    
    await context.bot.send_message(
        chat_id,
        f"❌ Пользователь @{username} (ID: {user_id}) удалён из списка одобренных!\n"
        f"Причина: {reason}\n\n"
        "Статус изменён на 'отказан'."
    )


# ==================== ОТВЕТ АДМИНА НА ЗАЯВКУ ====================
async def handle_admin_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not msg.reply_to_message or not msg.from_user:
        return

    chat_id = msg.chat_id
    replied_msg = msg.reply_to_message
    admin_id = msg.from_user.id
    admin_name = msg.from_user.username or "администратор"
    reply_text = msg.text

    if not reply_text:
        await context.bot.send_message(chat_id, "❌ Нельзя отправить пустое сообщение")
        return

    try:
        admins = await context.bot.get_chat_administrators(chat_id)
        if not is_admin_in_list(admins, admin_id):
            logger.warning("⛔️ Не-админ %s пытался ответить на сообщение", admin_id)
            await context.bot.send_message(chat_id, "⛔️ Только администраторы могут отвечать на заявки")
            return

        target_user_id = None
        target_username = None

        forwarded_user_id, forwarded_username = extract_forwarded_user(replied_msg)
        if forwarded_user_id:
            target_user_id = forwarded_user_id
            target_username = forwarded_username
        if not target_user_id:
            msg_id = replied_msg.message_id

            row = db_fetchone(
                "SELECT * FROM user_requests WHERE admin_message_id = ? ORDER BY id DESC LIMIT 1",
                (msg_id,)
            )
            if row:
                target_user_id = row["user_id"]
                target_username = row["username"]
            else:
                row = db_fetchone(
                    "SELECT * FROM user_requests WHERE message_id = ? ORDER BY id DESC LIMIT 1",
                    (msg_id,)
                )
                if row:
                    target_user_id = row["user_id"]
                    target_username = row["username"]
                else:
                    row = db_fetchone(
                        "SELECT * FROM original_requests WHERE original_msg_id = ?",
                        (msg_id,)
                    )
                    if row:
                        target_user_id = row["user_id"]
                        target_username = row["username"]

        if not target_user_id:
            await context.bot.send_message(
                chat_id,
                "❌ Не удалось определить получателя.\n"
                "Используйте команду /say ID текст"
            )
            return

        await context.bot.send_message(
            target_user_id,
            "📩 Сообщение от администрации WufusCraft:\n\n"
            f"{reply_text}\n\n"
            "С уважением, администрация сервера."
        )

        await context.bot.send_message(
            chat_id,
            f"✅ Ответ отправлен пользователю @{target_username or ('ID: ' + str(target_user_id))}"
        )

        log_admin_action(admin_id, admin_name, "REPLY", target_user_id)

    except Exception as error:
        logger.error("❌ Ошибка при обработке ответа: %s", error)
        await context.bot.send_message(chat_id, f"❌ Ошибка: {error}")


# ==================== /say ====================
async def handle_say_command(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    msg = update.effective_message
    if not msg or not msg.from_user:
        return

    admin_name = msg.from_user.username or "администратор"

    match = re.match(r"^(\d+)\s+(.+)$", text[5:].strip())

    if not match:
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            "❌ Неправильный формат команды.\n\n"
            "Правильный формат: /say [ID_пользователя] [текст_сообщения]\n\n"
            "Пример: /say 123456789 Ваша заявка отклонена из-за пункта 5 анкеты\n\n"
            "Для помощи: /help_say"
        )
        return

    user_id = int(match.group(1))
    message_text = match.group(2)

    reject_data = db_fetchone(
        "SELECT * FROM rejected_users WHERE user_id = ?",
        (user_id,)
    )
    if reject_data:
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            f"❌ Пользователь ID: {user_id} был отказан, сообщение не отправлено."
        )
        return

    user_data = db_fetchone(
        "SELECT * FROM approved_users WHERE user_id = ?",
        (user_id,)
    )

    if not user_data:
        request_data = db_fetchone(
            "SELECT * FROM user_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_id,)
        )
        if not request_data:
            await context.bot.send_message(
                ADMIN_GROUP_ID,
                f"❌ Пользователь с ID {user_id} не найден."
            )
            return

        try:
            await context.bot.send_message(
                request_data["chat_id"],
                "📩 Сообщение от администрации WufusCraft:\n\n"
                f"{message_text}\n\n"
                "С уважением, администрация сервера."
            )
            await context.bot.send_message(
                ADMIN_GROUP_ID,
                f"✅ Сообщение отправлено @{request_data['username'] or 'пользователю'} "
                f"(ID: {user_id})\n\n"
                f'Текст: "{message_text}"\n'
                f"Отправил: @{admin_name}"
            )
        except Exception as error:
            logger.error("Error sending message to user: %s", error)
            await handle_send_error(
                error,
                context.bot,
                ADMIN_GROUP_ID,
                request_data["username"],
                user_id
            )
        return

    try:
        await context.bot.send_message(
            user_data["user_chat_id"],
            "📩 Сообщение от администрации WufusCraft:\n\n"
            f"{message_text}\n\n"
            "С уважением, администрация сервера."
        )

        await context.bot.send_message(
            ADMIN_GROUP_ID,
            f"✅ Сообщение отправлено @{user_data['username'] or 'пользователю'} "
            f"(ID: {user_id})\n\n"
            f'Текст: "{message_text}"\n'
            f"Отправил: @{admin_name}"
        )
    except Exception as error:
        logger.error("Error sending message to user: %s", error)
        await handle_send_error(
            error,
            context.bot,
            ADMIN_GROUP_ID,
            user_data["username"],
            user_id
        )


# ==================== /find ====================
async def handle_find_command(update: Update, context: ContextTypes.DEFAULT_TYPE, search_term: str) -> None:
    msg = update.effective_message
    if not msg:
        return

    chat_id = msg.chat_id
    search_term = search_term.strip()

    if chat_id != ADMIN_GROUP_ID:
        return

    if search_term.isdigit():
        user_id = int(search_term)

        approved = db_fetchone("SELECT * FROM approved_users WHERE user_id = ?", (user_id,))
        if approved:
            await context.bot.send_message(
                chat_id,
                "✅ Найден в ОДОБРЕННЫХ:\n"
                f"@{approved['username'] or 'нет username'} (ID: {approved['user_id']})\n"
                f"Дата одобрения: {approved['approval_date'] or 'неизвестно'}\n"
                f"Вступил в группу: {'да' if approved['joined_player_group'] else 'нет'}"
            )
            return

        rejected = db_fetchone("SELECT * FROM rejected_users WHERE user_id = ?", (user_id,))
        if rejected:
            await context.bot.send_message(
                chat_id,
                "❌ Найден в ОТКАЗАННЫХ:\n"
                f"@{rejected['username'] or 'нет username'} (ID: {rejected['user_id']})\n"
                f"Дата отказа: {rejected['rejection_date'] or 'неизвестно'}\n"
                f"Отклонил: {rejected['rejected_by'] or 'неизвестно'}\n"
                f"Причина: {rejected.get('reason', 'не указана')}"
            )
            return

        request_row = db_fetchone(
            "SELECT * FROM user_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_id,)
        )
        if request_row:
            await context.bot.send_message(
                chat_id,
                "📝 Найден в ЗАЯВКАХ:\n"
                f"@{request_row['username'] or 'нет username'} (ID: {request_row['user_id']})\n"
                f"Время заявки: {request_row['request_time'] or 'неизвестно'}"
            )
            return

        await context.bot.send_message(
            chat_id,
            f"🔍 Пользователь {user_id} не найден в данных бота.\nПроверяю через API..."
        )

        try:
            user_info = await context.bot.get_chat(user_id)
            username = f"@{user_info.username}" if user_info.username else "скрыт"
            name = user_info.first_name or "Неизвестно"
            await context.bot.send_message(
                chat_id,
                "👤 Информация от Telegram:\n"
                f"ID: {user_id}\n"
                f"Username: {username}\n"
                f"Имя: {name}\n\n"
                "⚠️ Пользователь не взаимодействовал с ботом"
            )
        except Exception as error:
            await context.bot.send_message(
                chat_id,
                f"❌ Пользователь {user_id} не найден.\nОшибка: {error}"
            )
        return

    if search_term.startswith("@"):
        username = search_term[1:]

        approved_rows = db_fetchall("SELECT * FROM approved_users WHERE LOWER(username) = ?", (username.lower(),))
        if approved_rows:
            for row in approved_rows:
                await context.bot.send_message(
                    chat_id,
                    "✅ Найден в ОДОБРЕННЫХ:\n"
                    f"@{row['username']} (ID: {row['user_id']})\n"
                    f"Дата одобрения: {row['approval_date'] or 'неизвестно'}\n"
                    f"Вступил в группу: {'да' if row['joined_player_group'] else 'нет'}"
                )
            return

        rejected_rows = db_fetchall("SELECT * FROM rejected_users WHERE LOWER(username) = ?", (username.lower(),))
        if rejected_rows:
            for row in rejected_rows:
                await context.bot.send_message(
                    chat_id,
                    "❌ Найден в ОТКАЗАННЫХ:\n"
                    f"@{row['username']} (ID: {row['user_id']})\n"
                    f"Дата отказа: {row['rejection_date'] or 'неизвестно'}\n"
                    f"Отклонил: {row['rejected_by'] or 'неизвестно'}\n"
                    f"Причина: {row.get('reason', 'не указана')}"
                )
            return

        request_rows = db_fetchall("SELECT * FROM user_requests WHERE LOWER(username) = ?", (username.lower(),))
        if request_rows:
            for row in request_rows:
                await context.bot.send_message(
                    chat_id,
                    "📝 Найден в ЗАЯВКАХ:\n"
                    f"@{row['username']} (ID: {row['user_id']})\n"
                    f"Время заявки: {row['request_time'] or 'неизвестно'}"
                )
            return

        await context.bot.send_message(
            chat_id,
            f"🔍 Пользователь @{username} не найден в данных бота."
        )
        return

    # Поиск по частичному совпадению
    approved_rows = db_fetchall(
        "SELECT * FROM approved_users WHERE username LIKE ?",
        (f"%{search_term}%",)
    )
    rejected_rows = db_fetchall(
        "SELECT * FROM rejected_users WHERE username LIKE ?",
        (f"%{search_term}%",)
    )
    request_rows = db_fetchall(
        "SELECT * FROM user_requests WHERE username LIKE ?",
        (f"%{search_term}%",)
    )

    results = []

    for row in approved_rows:
        results.append(f"✅ ОДОБРЕННЫЙ: @{row['username'] or 'нет'} (ID: {row['user_id']})")

    for row in rejected_rows:
        results.append(f"❌ ОТКАЗАННЫЙ: @{row['username'] or 'нет'} (ID: {row['user_id']})")

    for row in request_rows:
        results.append(f"📝 ЗАЯВКА: @{row['username'] or 'нет'} (ID: {row['user_id']})")

    if results:
        message = f'🔍 Результаты поиска по "{search_term}":\n\n'
        for i, result in enumerate(results[:10], start=1):
            message += f"{i}. {result}\n"
        if len(results) > 10:
            message += f"\n... и еще {len(results) - 10} результатов"

        await context.bot.send_message(chat_id, message)
    else:
        await context.bot.send_message(chat_id, f'🔍 Ничего не найдено по запросу "{search_term}"')


# ==================== АДМИНСКАЯ ГРУППА ====================
async def handle_admin_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg:
        return

    text = msg.text or ""

    # Обработка команд
    if text.startswith("/approve"):
        await handle_approve_command(update, context)
        return

    if text.startswith("/reject"):
        await handle_reject_command(update, context)
        return

    if text.startswith("/unreject"):
        await handle_unreject_command(update, context)
        return

    if text.startswith("/unapprove"):
        await handle_unapprove_command(update, context)
        return

    if text.startswith("/say "):
        await handle_say_command(update, context, text)
        return

    if text.startswith("/find "):
        await handle_find_command(update, context, text[6:].strip())
        return

    if text.startswith("/newlink"):
        await handle_newlink_command(update, context)
        return

    if msg.reply_to_message and text:
        try:
            await handle_admin_reply(update, context)
        except Exception as err:
            logger.error("Ошибка в handle_admin_reply: %s", err)
        return

    if text in ("/ping", "/status"):
        uptime = int(time.time() - start_time)
        uptime_minutes = uptime // 60
        uptime_seconds = uptime % 60

        approved = db_fetchone("SELECT COUNT(*) as count FROM approved_users")
        rejected = db_fetchone("SELECT COUNT(*) as count FROM rejected_users")
        requests = db_fetchone("SELECT COUNT(*) as count FROM user_requests")
        joined = db_fetchone(
            "SELECT COUNT(*) as count FROM approved_users WHERE joined_player_group = 1"
        )

        await context.bot.send_message(
            ADMIN_GROUP_ID,
            "🤖 Статус бота WufusCraft:\n\n"
            "✅ Бот активен и работает\n"
            f"🕒 Время работы: {uptime_minutes} мин {uptime_seconds} сек\n"
            "📊 Статистика из БД:\n"
            f"• Одобрено: {approved['count']} игроков\n"
            f"• Отказано: {rejected['count']} игроков\n"
            f"• Активных заявок: {requests['count']}\n"
            f"• Вступили в группу: {joined['count']}\n"
            "🔄 Автопинг: включен\n"
            f"📅 Время запуска: {datetime.fromtimestamp(start_time).strftime('%d.%m.%Y %H:%M:%S')}"
        )
        return

    if text == "/help_say":
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            "📝 Команда /say - отправка сообщений пользователям:\n\n"
            "Формат: /say [ID_пользователя] [текст_сообщения]\n\n"
            "Примеры:\n"
            "• /say 123456789 Ваша заявка отклонена из-за 5 пункта\n"
            "• /say 987654321 Добро пожаловать на сервер!\n"
            "• /say 555555555 Пожалуйста, уточните ответ на 3 вопрос\n\n"
            'Также можно использовать кнопку "💬 Написать" в заявке.'
        )
        return

    if text == "/stats":
        approved = db_fetchone("SELECT COUNT(*) as count FROM approved_users")
        rejected = db_fetchone("SELECT COUNT(*) as count FROM rejected_users")
        requests = db_fetchone("SELECT COUNT(*) as count FROM user_requests")
        joined = db_fetchone("SELECT COUNT(*) as count FROM approved_users WHERE joined_player_group = 1")
        
        current_link = get_player_group_link()
        link_info = db_fetchone("SELECT updated_at FROM bot_settings WHERE key = 'player_group_link'")
        
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            "📊 Статистика WufusCraft из БД:\n"
            f"✅ Одобрено игроков: {approved['count']}\n"
            f"❌ Отказано игрокам: {rejected['count']}\n"
            f"🎮 Вступили в игровую группу: {joined['count']}\n"
            f"📝 Активных заявок: {requests['count']}\n"
            f"🔗 Текущая ссылка на группу: {current_link}\n"
            f"📅 Ссылка обновлена: {link_info['updated_at'] if link_info else 'никогда'}\n\n"
            "Для обновления ссылки используйте: /newlink"
        )
        return

    if text == "/players":
        rows = db_fetchall("SELECT * FROM approved_users WHERE joined_player_group = 1")
        if not rows:
            await context.bot.send_message(ADMIN_GROUP_ID, "🎮 Пока никто не вступил в игровую группу.")
            return

        result = "🎮 Игроки в группе:\n\n"
        for index, row in enumerate(rows[:20], start=1):
            result += f"{index}. @{row['username'] or 'без_username'} (ID: {row['user_id']})\n"
            result += f"   Вступил: {row['join_date'] or 'неизвестно'}\n\n"

        if len(rows) > 20:
            result += f"... и еще {len(rows) - 20} игроков"

        await context.bot.send_message(ADMIN_GROUP_ID, result)
        return

    if text == "/rejected_list":
        rows = db_fetchall("SELECT * FROM rejected_users")
        if not rows:
            await context.bot.send_message(ADMIN_GROUP_ID, "❌ Список отказанных пользователей пуст.")
            return

        result = "❌ Отказанные пользователи:\n\n"
        for index, row in enumerate(rows[:20], start=1):
            result += f"{index}. @{row['username'] or 'без_username'} (ID: {row['user_id']})\n"
            result += f"   Отказано: {row['rejection_date']}\n"
            result += f"   Отклонил: {row['rejected_by']}\n"
            result += f"   Причина: {row.get('reason', 'не указана')}\n\n"

        if len(rows) > 20:
            result += f"... и еще {len(rows) - 20} пользователей"

        await context.bot.send_message(ADMIN_GROUP_ID, result)
        return

    if text == "/send_link":
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            "Чтобы отправить ссылку на игровую группу пользователю, используйте:\n"
            "/sendlink [ID_пользователя]\n\n"
            "Например: /sendlink 123456789"
        )
        return

    if text.startswith("/sendlink "):
        user_id = int(text.split(" ")[1])

        reject_data = db_fetchone("SELECT * FROM rejected_users WHERE user_id = ?", (user_id,))
        if reject_data:
            await context.bot.send_message(
                ADMIN_GROUP_ID,
                f"❌ Пользователь ID: {user_id} был отказан, ссылка не отправлена."
            )
            return

        user_data = db_fetchone("SELECT * FROM approved_users WHERE user_id = ?", (user_id,))
        if user_data and user_data["user_chat_id"]:
            try:
                await context.bot.send_message(
                    user_data["user_chat_id"],
                    "🔗 Вот ссылка для вступления в игровую группу WufusCraft:\n"
                    f"{get_player_group_link()}\n\n"
                    "Если вы уже вступили, проигнорируйте это сообщение."
                )
                await context.bot.send_message(
                    ADMIN_GROUP_ID,
                    f"✅ Ссылка отправлена @{user_data['username'] or 'пользователю'} (ID: {user_id})"
                )
            except Exception:
                await context.bot.send_message(
                    ADMIN_GROUP_ID,
                    f"❌ Не удалось отправить ссылку пользователю ID: {user_id}"
                )
        else:
            await context.bot.send_message(
                ADMIN_GROUP_ID,
                "Пользователь не найден или не был одобрен."
            )
        return

    if text.startswith("/unreject "):
        pass

    if text == "/set_player_group_info":
        await context.bot.send_message(
            ADMIN_GROUP_ID,
            "📌 Информация об игровой группе:\n"
            f"ID: {PLAYER_GROUP_ID or 'не определен'}\n"
            f"Ссылка: {get_player_group_link()}"
        )
        return


# ==================== ОБЩИЙ РОУТЕР ====================
async def route_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    global PLAYER_GROUP_ID

    msg = update.effective_message
    if not msg:
        return

    message_id = msg.message_id
    chat_id = msg.chat_id
    user_id = msg.from_user.id if msg.from_user else None
    text = msg.text
    chat_type = msg.chat.type

    message_key = f"{chat_id}_{message_id}"
    if message_key in processed_messages:
        logger.info("⏭️ Пропускаем уже обработанное сообщение %s", message_key)
        return

    processed_messages.add(message_key)
    update_activity_time()

    logger.info(
        "📨 Новое сообщение: chatId=%s, userId=%s, text=%s",
        chat_id,
        user_id,
        (text[:50] if text else "без текста"),
    )

    if PLAYER_GROUP_ID is None and chat_type != "private" and chat_id != ADMIN_GROUP_ID:
        PLAYER_GROUP_ID = chat_id
        logger.info("📌 Игровая группа определена автоматически: %s", PLAYER_GROUP_ID)

    if PLAYER_GROUP_ID is not None and chat_id == PLAYER_GROUP_ID:
        if msg.new_chat_members:
            logger.info("🔍 Найдены новые участники в игровой группе, обрабатываем...")
            await handle_new_player_group_members(update, context)
        return

    if chat_id == ADMIN_GROUP_ID:
        await handle_admin_group_message(update, context)
        return

    if chat_type == "private":
        await handle_private_message(update, context)
        return

    logger.warning("⚠️ Сообщение из неизвестной группы %s, игнорируем", chat_id)


# ==================== ИГРОВАЯ ГРУППА ====================
async def handle_new_player_group_members(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if not msg or not msg.new_chat_members:
        return

    player_group_id = msg.chat_id
    logger.info("🎮 Обработка новых участников в игровой группе %s", player_group_id)

    for new_member in msg.new_chat_members:
        user_id = new_member.id
        username = new_member.username or "без_username"

        reject_data = db_fetchone(
            "SELECT * FROM rejected_users WHERE user_id = ?",
            (user_id,)
        )
        if reject_data:
            logger.info("🚫 Пользователь %s (@%s) ОТКАЗАН, кикаем из группы...", user_id, username)

            try:
                await context.bot.ban_chat_member(player_group_id, user_id)
                await context.bot.unban_chat_member(player_group_id, user_id)

                await context.bot.send_message(
                    ADMIN_GROUP_ID,
                    f"🚫 @{username} (ID: {user_id}) был исключен из игровой группы,\n"
                    "так как ранее ему был ОТКАЗАН доступ к серверу.\n"
                    f"Дата отказа: {reject_data['rejection_date']}"
                )
                try:
                    await context.bot.send_message(
                        user_id,
                        "🚫 Вы были исключены из игровой группы WufusCraft, "
                        "так как ваша заявка была отклонена.\n\n"
                        "Если вы хотите обжаловать решение, свяжитесь с администрацией."
                    )
                except Exception as e:
                    logger.info("Не удалось уведомить отказанного пользователя: %s", e)

            except Exception as error:
                logger.error("Error kicking rejected user: %s", error)
            continue

        user_data = db_fetchone(
            "SELECT * FROM approved_users WHERE user_id = ?",
            (user_id,)
        )
        if not user_data:
            logger.info("❌ Пользователь %s (@%s) не одобрен, кикаем...", user_id, username)

            try:
                await context.bot.ban_chat_member(player_group_id, user_id)
                await context.bot.unban_chat_member(player_group_id, user_id)

                bot_info = await context.bot.get_me()
                bot_username = bot_info.username or "bot"

                await context.bot.send_message(
                    ADMIN_GROUP_ID,
                    f"⚠️ @{username} (ID: {user_id}) был исключен из ИГРОВОЙ группы,\n"
                    "так как не был предварительно одобрен через бота.\n"
                    f"Для вступления необходимо заполнить анкету: @{bot_username}"
                )

                try:
                    await context.bot.send_message(
                        user_id,
                        "❌ Вы были исключены из игровой группы WufusCraft, "
                        "так как не прошли процедуру одобрения заявки.\n\n"
                        f"Пожалуйста, подайте заявку через бота: @{bot_username}"
                    )
                except Exception as e:
                    logger.info("Не удалось уведомить пользователя: %s", e)

            except Exception as error:
                logger.error("Error kicking unauthorized user: %s", error)
            continue

        logger.info("✅ Пользователь %s (@%s) одобрен, приветствуем...", user_id, username)

        await context.bot.send_message(
            player_group_id,
            f"👋 Добро пожаловать на WufusCraft, @{username if username else 'игрок'}!\n"
            f"✅ Ваша заявка была одобрена {user_data['approval_date']}\n\n"
            "🔧 Информация о сервере: в группе\n"
            "Приятной игры и интересных приключений! 🎮🏰"
        )

        db_execute(
            "UPDATE approved_users SET joined_player_group = 1, join_date = ? WHERE user_id = ?",
            (now_str(), user_id)
        )

        await context.bot.send_message(
            ADMIN_GROUP_ID,
            f"🎮 @{username} (ID: {user_id}) вступил в игровую группу."
        )

# ==================== MAIN ====================
def main() -> None:
    init_db()

    app = (
        ApplicationBuilder()
        .token(TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler("myid", myid_command))
    app.add_handler(CommandHandler("newlink", handle_newlink_command))

    app.add_handler(CallbackQueryHandler(on_callback_query))
    
    app.add_handler(MessageHandler(filters.ALL, route_message))

    app.run_polling()


if __name__ == "__main__":
    main()