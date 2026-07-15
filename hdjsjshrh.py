import telebot
import sqlite3
import time
import threading
import re
from datetime import datetime
import os
import logging
from dotenv import load_dotenv

# Загружаем переменные из .env
load_dotenv()

# Получаем токен из .env файла
TOKEN = os.getenv("BOT_TOKEN")

if not TOKEN:
    raise ValueError("❌ BOT_TOKEN не найден в .env файле!")

# Инициализация бота
bot = telebot.TeleBot(TOKEN)

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot_monitor.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# База данных
class Database:
    def __init__(self, db_name='monitoring.db'):
        self.db_name = db_name
        self.init_db()
    
    def get_connection(self):
        return sqlite3.connect(self.db_name, check_same_thread=False)
    
    def init_db(self):
        conn = self.get_connection()
        cursor = conn.cursor()
        
        # Основная таблица мониторинга
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS monitors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            target TEXT UNIQUE,
            target_name TEXT,
            target_type TEXT,
            added_at TEXT,
            last_check TEXT,
            status TEXT DEFAULT 'active',
            delete_time TEXT
        )
        ''')
        
        # Таблица истории удалений
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS deletion_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            target TEXT,
            target_name TEXT,
            target_type TEXT,
            deleted_at TEXT,
            notified BOOLEAN DEFAULT 0
        )
        ''')
        
        conn.commit()
        conn.close()
        logger.info("База данных инициализирована")

db = Database()

# Парсинг ссылок
def parse_target(text):
    """Парсинг различных форматов ссылок"""
    text = text.strip()
    
    # Удаляем @ если есть
    if text.startswith('@'):
        text = text[1:]
    
    # Проверяем разные форматы
    patterns = [
        (r't\.me/(joinchat/|\+)([a-zA-Z0-9_-]+)', 'invite'),
        (r't\.me/([a-zA-Z0-9_]+)', 'public'),
        (r'^([a-zA-Z0-9_]+)$', 'public'),
    ]
    
    for pattern, kind in patterns:
        match = re.search(pattern, text)
        if match:
            if kind == 'invite':
                return match.group(2), kind
            else:
                return match.group(1), kind
    
    return text, 'public'

# Получение информации о цели
def get_target_info(target, target_kind):
    """Получение информации о цели мониторинга"""
    try:
        if target_kind == 'invite':
            try:
                chat = bot.get_chat(target)
                return chat
            except:
                chat = bot.get_chat(target)
                return chat
        else:
            chat = bot.get_chat(target)
            return chat
            
    except telebot.apihelper.ApiTelegramException as e:
        error = str(e).lower()
        if 'chat not found' in error:
            raise Exception("Цель не найдена")
        elif 'bot was blocked' in error:
            raise Exception("Бот заблокирован")
        elif 'forbidden' in error:
            raise Exception("Доступ запрещен")
        else:
            raise Exception(f"Ошибка API: {str(e)}")

# Команды
@bot.message_handler(commands=['start'])
def start(message):
    welcome_text = """
🤖 **Монитор Telegram**
Я отслеживаю аккаунты, каналы и ботов 24/7!

📌 **Как использовать:**
• Отправь мне ссылку или username
• Я буду проверять каждую минуту
• Если объект удалят - я сообщу

✅ **Поддерживаемые форматы:**
• `@username`
• `t.me/username`
• `t.me/+invite_link`
• `t.me/joinchat/hash`

📊 **Команды:**
/monitors - список отслеживаемых
/remove @username - удалить из мониторинга
/stats - статистика
/clear - очистить все
/help - помощь
"""
    bot.reply_to(message, welcome_text, parse_mode='Markdown')

@bot.message_handler(commands=['help'])
def help_command(message):
    help_text = """
📚 **Помощь по боту**

**Добавление в мониторинг:**
Просто отправь мне:
• `@username` - для пользователя
• `t.me/username` - для канала/группы
• `t.me/+invite_link` - для приватного канала

**Управление:**
/monitors - показать все отслеживаемые
/remove @username - удалить из списка
/clear - удалить все
/stats - статистика мониторинга

**Важно:**
• Для приватных каналов бот должен быть участником
• Мониторинг работает 24/7
• При удалении вы получите уведомление
"""
    bot.reply_to(message, help_text, parse_mode='Markdown')

@bot.message_handler(commands=['monitors', 'list'])
def list_monitors(message):
    conn = db.get_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT target_name, target_type, added_at, last_check, status, target 
        FROM monitors 
        WHERE user_id = ? AND status = 'active'
        ORDER BY added_at DESC
    """, (message.chat.id,))
    rows = cursor.fetchall()
    conn.close()
    
    if not rows:
        return bot.reply_to(message, "📭 Нет активных мониторингов")
    
    text = "📋 **Активные мониторинги:**\n\n"
    for i, row in enumerate(rows, 1):
        target_name, target_type, added_at, last_check, status, target = row
        status_emoji = "🟢" if status == 'active' else "🔴"
        text += f"{status_emoji} {i}. **{target_name}**\n"
        text += f"   Тип: {target_type}\n"
        text += f"   Добавлен: {added_at}\n"
        text += f"   ID: `{target}`\n\n"
    
    bot.reply_to(message, text, parse_mode='Markdown')

@bot.message_handler(commands=['remove', 'delete'])
def remove_monitor(message):
    parts = message.text.split()
    if len(parts) < 2:
        return bot.reply_to(message, 
            "❌ Использование: `/remove @username` или `/remove t.me/username`",
            parse_mode='Markdown')
    
    target_query = ' '.join(parts[1:])
    target, _ = parse_target(target_query)
    
    conn = db.get_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT target_name FROM monitors WHERE user_id = ? AND target = ?", 
                   (message.chat.id, target))
    row = cursor.fetchone()
    
    if not row:
        conn.close()
        return bot.reply_to(message, "❌ Не найден в мониторинге")
    
    cursor.execute("DELETE FROM monitors WHERE user_id = ? AND target = ?", 
                   (message.chat.id, target))
    conn.commit()
    conn.close()
    
    bot.reply_to(message, f"✅ Удален из мониторинга: **{row[0]}**", parse_mode='Markdown')

@bot.message_handler(commands=['clear'])
def clear_monitors(message):
    # Подтверждение
    markup = telebot.types.InlineKeyboardMarkup()
    markup.add(
        telebot.types.InlineKeyboardButton("✅ Да, очистить все", callback_data="confirm_clear"),
        telebot.types.InlineKeyboardButton("❌ Отмена", callback_data="cancel_clear")
    )
    
    bot.reply_to(message, 
        "⚠️ **Внимание!** Вы уверены, что хотите удалить все мониторинги?",
        parse_mode='Markdown',
        reply_markup=markup)

@bot.message_handler(commands=['stats'])
def show_stats(message):
    conn = db.get_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) FROM monitors WHERE user_id = ?", (message.chat.id,))
    total = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM monitors WHERE user_id = ? AND status = 'active'", (message.chat.id,))
    active = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM deletion_history WHERE user_id = ?", (message.chat.id,))
    deleted = cursor.fetchone()[0]
    
    cursor.execute("""
        SELECT target_type, COUNT(*) 
        FROM monitors 
        WHERE user_id = ? 
        GROUP BY target_type
    """, (message.chat.id,))
    types = cursor.fetchall()
    
    conn.close()
    
    stats_text = f"""
📊 **Статистика мониторинга**

📌 Всего: {total}
🟢 Активных: {active}
🔴 Удалено: {deleted}

📁 **По типам:**
"""
    for type_name, count in types:
        stats_text += f"• {type_name}: {count}\n"
    
    if deleted > 0:
        stats_text += f"\n⚠️ Всего удалений: {deleted}"
    
    bot.reply_to(message, stats_text, parse_mode='Markdown')

# Обработка callback кнопок
@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call):
    if call.data == "confirm_clear":
        conn = db.get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM monitors WHERE user_id = ?", (call.message.chat.id,))
        deleted = cursor.rowcount
        conn.commit()
        conn.close()
        
        bot.edit_message_text(f"✅ Очищено {deleted} записей", 
                            call.message.chat.id, call.message.message_id)
        bot.answer_callback_query(call.id, f"Очищено {deleted} записей")
    
    elif call.data == "cancel_clear":
        bot.edit_message_text("❌ Отменено", 
                            call.message.chat.id, call.message.message_id)
        bot.answer_callback_query(call.id)

# Обработка текстовых сообщений (добавление в мониторинг)
@bot.message_handler(func=lambda m: True and not m.text.startswith('/'))
def add_monitor(message):
    raw = message.text.strip()
    
    if raw.startswith('/'):
        return
    
    target, target_kind = parse_target(raw)
    
    if not target or len(target) < 3:
        return bot.reply_to(message, "❌ Некорректная ссылка или username")
    
    conn = db.get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM monitors WHERE user_id = ? AND target = ?", 
                   (message.chat.id, target))
    if cursor.fetchone():
        conn.close()
        return bot.reply_to(message, "⚠️ Уже в мониторинге")
    conn.close()
    
    status_msg = bot.reply_to(message, "⏳ Проверка цели...")
    
    try:
        chat_info = get_target_info(target, target_kind)
        
        if chat_info.type == 'channel':
            target_type = "канал"
        elif chat_info.type in ['group', 'supergroup']:
            target_type = "группа"
        else:
            if hasattr(chat_info, 'username') and chat_info.username:
                if chat_info.username.lower().endswith('bot'):
                    target_type = "бот"
                else:
                    target_type = "аккаунт"
            else:
                target_type = "пользователь"
        
        target_name = chat_info.title or chat_info.username or target
        added_at = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        
        conn = db.get_connection()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT OR REPLACE INTO monitors 
            (user_id, target, target_name, target_type, added_at, last_check, status) 
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (message.chat.id, target, target_name, target_type, added_at, added_at, 'active'))
        conn.commit()
        conn.close()
        
        success_text = f"""
✅ **Добавлен в мониторинг!**

📌 **{target_name}**
Тип: {target_type}
ID: `{target}`
Добавлен: {added_at}

🔄 Проверка каждую минуту
📢 При удалении - получите уведомление
"""
        bot.edit_message_text(success_text, status_msg.chat.id, status_msg.message_id, 
                            parse_mode='Markdown')
        
        logger.info(f"Добавлен мониторинг: {target_name} ({target}) для пользователя {message.chat.id}")
        
    except Exception as e:
        error_msg = str(e)
        if "участником" in error_msg or "member" in error_msg:
            response = "❌ Бот не является участником приватного канала.\n\nДобавьте бота в канал и попробуйте снова."
        elif "не найден" in error_msg or "not found" in error_msg:
            response = "❌ Цель не найдена. Проверьте правильность ссылки."
        elif "заблокирован" in error_msg or "blocked" in error_msg:
            response = "❌ Бот заблокирован этим пользователем/каналом."
        elif "доступ" in error_msg or "forbidden" in error_msg:
            response = "❌ Нет доступа. Для приватных каналов бот должен быть участником."
        else:
            response = f"❌ Ошибка: {error_msg[:200]}"
        
        bot.edit_message_text(response, status_msg.chat.id, status_msg.message_id)

# Фоновый мониторинг
def background_checker():
    """Фоновый процесс проверки"""
    logger.info("Запущен фоновый мониторинг")
    
    while True:
        try:
            conn = db.get_connection()
            cursor = conn.cursor()
            
            # Получаем активные мониторинги
            cursor.execute("""
                SELECT id, user_id, target, target_name, target_type 
                FROM monitors 
                WHERE status = 'active'
            """)
            monitors = cursor.fetchall()
            conn.close()
            
            current_time = datetime.now()
            
            for mid, user_id, target, target_name, target_type in monitors:
                try:
                    # Проверяем существует ли цель
                    bot.get_chat(target)
                    
                    # Обновляем время проверки
                    conn = db.get_connection()
                    cursor = conn.cursor()
                    cursor.execute("""
                        UPDATE monitors 
                        SET last_check = ? 
                        WHERE id = ?
                    """, (current_time.strftime("%d.%m.%Y %H:%M:%S"), mid))
                    conn.commit()
                    conn.close()
                    
                    logger.debug(f"✅ Цель активна: {target_name} ({target})")
                    
                except telebot.apihelper.ApiTelegramException as e:
                    error = str(e).lower()
                    
                    # Проверяем критические ошибки
                    if any(x in error for x in [
                        "chat not found", 
                        "user not found", 
                        "bot was blocked",
                        "forbidden",
                        "chat_deleted"
                    ]):
                        delete_time = current_time.strftime("%d.%m.%Y %H:%M:%S")
                        
                        # Вычисляем время жизни
                        conn = db.get_connection()
                        cursor = conn.cursor()
                        cursor.execute("SELECT added_at FROM monitors WHERE id = ?", (mid,))
                        added = cursor.fetchone()
                        conn.close()
                        
                        lifetime = "неизвестно"
                        if added:
                            try:
                                added_time = datetime.strptime(added[0], "%d.%m.%Y %H:%M:%S")
                                duration = current_time - added_time
                                hours = duration.total_seconds() / 3600
                                if hours < 1:
                                    minutes = int(duration.total_seconds() / 60)
                                    lifetime = f"{minutes} мин"
                                elif hours < 24:
                                    lifetime = f"{int(hours)} ч"
                                else:
                                    days = int(hours / 24)
                                    lifetime = f"{days} д"
                            except:
                                pass
                        
                        # Отправляем уведомление
                        try:
                            notification = f"""
🚨 **ОБНАРУЖЕНО УДАЛЕНИЕ!**

📌 **{target_name}**
Тип: {target_type}
ID: `{target}`

⏰ Удален: {delete_time}
📅 Существовал: {lifetime}

❌ Мониторинг автоматически остановлен
"""
                            bot.send_message(user_id, notification, parse_mode='Markdown')
                            logger.info(f"Уведомление отправлено пользователю {user_id} о удалении {target_name}")
                            
                        except Exception as e:
                            logger.error(f"Не удалось отправить уведомление пользователю {user_id}: {e}")
                        
                        # Сохраняем в историю удалений
                        conn = db.get_connection()
                        cursor = conn.cursor()
                        cursor.execute("""
                            INSERT INTO deletion_history 
                            (user_id, target, target_name, target_type, deleted_at, notified) 
                            VALUES (?, ?, ?, ?, ?, ?)
                        """, (user_id, target, target_name, target_type, delete_time, 1))
                        
                        # Удаляем из активных
                        cursor.execute("DELETE FROM monitors WHERE id = ?", (mid,))
                        conn.commit()
                        conn.close()
                        
                        logger.info(f"Удален из мониторинга: {target_name} ({target})")
                
                # Пауза между запросами
                time.sleep(1.5)
            
            # Ждем минуту до следующей проверки
            time.sleep(60)
            
        except Exception as e:
            logger.error(f"Ошибка в фоновом мониторинге: {e}")
            time.sleep(60)

# Запуск бота
if __name__ == "__main__":
    try:
        # Запускаем фоновый мониторинг
        monitor_thread = threading.Thread(target=background_checker, daemon=True)
        monitor_thread.start()
        
        # Получаем информацию о боте
        bot_info = bot.get_me()
        logger.info(f"🚀 Бот запущен: @{bot_info.username}")
        logger.info("🔄 Мониторинг активен, проверка каждую минуту")
        
        # Запускаем бота
        bot.infinity_polling(timeout=60, long_polling_timeout=60)
        
    except Exception as e:
        logger.error(f"Критическая ошибка: {e}")