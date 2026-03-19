import os
import sys
import requests
import time
import json
import asyncio
import threading
import queue
import sqlite3
import logging
from datetime import datetime
from telethon import TelegramClient, events
from dotenv import load_dotenv

# ============ ЛОГИРОВАНИЕ ============
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# ============ ЗАГРУЗКА ПЕРЕМЕННЫХ ОКРУЖЕНИЯ ============
load_dotenv()

TOKEN = os.getenv('BOT_TOKEN')
ADMIN_ID_STR = os.getenv('ADMIN_ID')
API_ID_STR = os.getenv('API_ID')
API_HASH = os.getenv('API_HASH')
PHONE = os.getenv('PHONE')

# Проверка обязательных переменных
if not TOKEN:
    raise ValueError("❌ BOT_TOKEN не задан в .env файле!")
if not ADMIN_ID_STR:
    raise ValueError("❌ ADMIN_ID не задан в .env файле!")
if not API_ID_STR:
    raise ValueError("❌ API_ID не задан в .env файле!")
if not API_HASH:
    raise ValueError("❌ API_HASH не задан в .env файле!")
if not PHONE:
    raise ValueError("❌ PHONE не задан в .env файле!")

ADMIN_ID = int(ADMIN_ID_STR)
API_ID = int(API_ID_STR)
URL = f"https://api.telegram.org/bot{TOKEN}/"

# ============ БАЗА ДАННЫХ ============
DB_FILE = 'vault_bot.db'
db_lock = threading.Lock()

def init_database():
    """Инициализация базы данных"""
    try:
        with db_lock:
            conn = sqlite3.connect(DB_FILE, check_same_thread=False)
            cursor = conn.cursor()
            
            # Включаем WAL режим для лучшей конкурентности
            cursor.execute('PRAGMA journal_mode=WAL')
            cursor.execute('PRAGMA synchronous=NORMAL')
            
            # Таблица клиентов
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS clients (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER UNIQUE,
                    username TEXT,
                    first_name TEXT,
                    phone TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_activity TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            
            # Таблица заказов
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_id INTEGER,
                    category TEXT,
                    description TEXT,
                    status TEXT DEFAULT 'new',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (client_id) REFERENCES clients (id)
                )
            ''')
            
            # Таблица сообщений
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_id INTEGER,
                    message_text TEXT,
                    is_from_admin BOOLEAN,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (client_id) REFERENCES clients (id)
                )
            ''')
            
            conn.commit()
            conn.close()
            logger.info("✅ База данных инициализирована")
    except Exception as e:
        logger.error(f"❌ Ошибка инициализации БД: {e}")
        raise

def get_db_connection():
    """Получение соединения с БД"""
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def save_client(user_id, username, first_name):
    """Сохранение или обновление клиента"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT INTO clients (user_id, username, first_name, last_activity)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    first_name = excluded.first_name,
                    last_activity = excluded.last_activity
            ''', (user_id, username, first_name, datetime.now()))
            
            conn.commit()
            conn.close()
    except Exception as e:
        logger.error(f"❌ Ошибка save_client: {e}")

def save_order(user_id, category, description=""):
    """Сохранение заказа"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            
            cursor.execute('SELECT id FROM clients WHERE user_id = ?', (user_id,))
            result = cursor.fetchone()
            
            if result:
                client_id = result[0]
                cursor.execute('''
                    INSERT INTO orders (client_id, category, description, status)
                    VALUES (?, ?, ?, 'new')
                ''', (client_id, category, description))
                conn.commit()
                order_id = cursor.lastrowid
            else:
                order_id = None
            
            conn.close()
            return order_id
    except Exception as e:
        logger.error(f"❌ Ошибка save_order: {e}")
        return None

def save_message(user_id, text, is_from_admin=False):
    """Сохранение сообщения"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            
            cursor.execute('SELECT id FROM clients WHERE user_id = ?', (user_id,))
            result = cursor.fetchone()
            
            if result:
                cursor.execute('''
                    INSERT INTO messages (client_id, message_text, is_from_admin)
                    VALUES (?, ?, ?)
                ''', (result[0], text, is_from_admin))
                conn.commit()
            
            conn.close()
    except Exception as e:
        logger.error(f"❌ Ошибка save_message: {e}")

def get_all_clients():
    """Получение списка всех клиентов"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT c.*, COUNT(o.id) as orders_count 
                FROM clients c 
                LEFT JOIN orders o ON c.id = o.client_id 
                GROUP BY c.id
                ORDER BY c.last_activity DESC
            ''')
            
            clients = cursor.fetchall()
            conn.close()
            return clients
    except Exception as e:
        logger.error(f"❌ Ошибка get_all_clients: {e}")
        return []

def get_client_orders(user_id):
    """Получение заказов клиента"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT o.* FROM orders o
                JOIN clients c ON o.client_id = c.id
                WHERE c.user_id = ?
                ORDER BY o.created_at DESC
            ''', (user_id,))
            
            orders = cursor.fetchall()
            conn.close()
            return orders
    except Exception as e:
        logger.error(f"❌ Ошибка get_client_orders: {e}")
        return []

def get_new_orders():
    """Получение новых заказов"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            
            cursor.execute('''
                SELECT o.*, c.user_id, c.username, c.first_name 
                FROM orders o
                JOIN clients c ON o.client_id = c.id
                WHERE o.status = 'new'
                ORDER BY o.created_at DESC
            ''')
            
            orders = cursor.fetchall()
            conn.close()
            return orders
    except Exception as e:
        logger.error(f"❌ Ошибка get_new_orders: {e}")
        return []

def update_order_status(order_id, status):
    """Обновление статуса заказа"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            
            cursor.execute('UPDATE orders SET status = ? WHERE id = ?', (status, order_id))
            conn.commit()
            conn.close()
            return True
    except Exception as e:
        logger.error(f"❌ Ошибка update_order_status: {e}")
        return False

def update_order_description(order_id, description):
    """Обновление описания заказа"""
    try:
        with db_lock:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE orders SET description = ? WHERE id = ?',
                (description, order_id)
            )
            conn.commit()
            conn.close()
            return True
    except Exception as e:
        logger.error(f"❌ Ошибка update_order_description: {e}")
        return False

# ============ ХРАНИЛИЩЕ ============
message_to_client = {}
clients_db = {}
pending_messages = queue.Queue()
user_states_lock = threading.Lock()

# ============ TELETHON ============
telethon_client = TelegramClient('vault_session', API_ID, API_HASH)
telethon_loop = None

# ============ ФОТО КАТАЛОГА ============
FURNITURE_PHOTOS = {
    'кухня': [
        'https://images.unsplash.com/photo-1556911220-e15b29be8c8f?w=800',
        'https://images.unsplash.com/photo-1556909114-f6e7ad7d3136?w=800'
    ],
    'детская': [
        'https://images.unsplash.com/photo-1560448204-e02f11c3d0e2?w=800',
        'https://images.unsplash.com/photo-1595526114035-0d45ed16cfbf?w=800'
    ],
    'прихожая': [
        'https://images.unsplash.com/photo-1595515106969-1ce29566ff1c?w=800'
    ],
    'рабочий стол': [
        'https://images.unsplash.com/photo-1518455027359-f3f8164ba6bd?w=800',
        'https://images.unsplash.com/photo-1586023492125-27b2c045efd7?w=800'
    ],
    'спальня': [
        'https://images.unsplash.com/photo-1505693416388-ac5ce068fe85?w=800',
        'https://images.unsplash.com/photo-1616594039964-ae9021a400a0?w=800'
    ],
    'шкаф': [
        'https://images.unsplash.com/photo-1595428774223-ef52624120d2?w=800'
    ]
}

# ============ БАЗА ЗНАНИЙ ============
FURNITURE_ADVICE = {
    'кухня': """🍽 <b>КУХНЯ</b>

✅ <b>Рекомендации:</b>
• Материал: МДФ эмалированный или акрил
• Фурнитура: Blum или Hettich (Австрия/Германия)
• Столешница: кварц или постформинг
• Срок изготовления: 25-35 дней

💰 <b>Цена:</b> от 450$ за погонный метр

📞 Для точного расчёта напишите @bzbddn7763""",

    'детская': """🧒 <b>ДЕТСКАЯ КОМНАТА</b>

✅ <b>Рекомендации:</b>
• Только экологичные материалы (E0, E1)
• Закруглённые углы для безопасности
• Регулируемая мебель "на вырост"
• Яркие цвета по желанию

💰 <b>Цена:</b> от 800$ за комплект

📞 Для точного расчёта напишите @bzbddn7763""",

    'прихожая': """🚪 <b>ПРИХОЖАЯ</b>

✅ <b>Рекомендации:</b>
• Шкаф-купе или распашной — по пространству
• Зеркало с подсветкой
• Тумба для обуви с вентиляцией
• Вешалка с полками

💰 <b>Цена:</b> от 350$

📞 Для точного расчёта напишите @bzbddn7763""",

    'рабочий стол': """💻 <b>РАБОЧЕЕ МЕСТО</b>

✅ <b>Рекомендации:</b>
• Глубина столешницы: 60-80 см
• Толщина столешницы: от 25 мм
• Кабель-менеджмент
• Полки/ящики под документы

💰 <b>Цена:</b> от 200$

📞 Для точного расчёта напишите @bzbddn7763""",

    'спальня': """🛏 <b>СПАЛЬНЯ</b>

✅ <b>Рекомендации:</b>
• Кровать с подъёмным механизмом
• Встроенный шкаф-купе
• Тумбочки в комплекте
• Мягкое изголовье (опционально)

💰 <b>Цена:</b> от 600$ за комплект

📞 Для точного расчёта напишите @bzbddn7763""",

    'шкаф': """🚪 <b>ШКАФ / ГАРДЕРОБНАЯ</b>

✅ <b>Рекомендации:</b>
• Система хранения: полки + штанги + ящики
• Раздвижные или распашные двери
• Подсветка внутри
• Зеркало на дверях

💰 <b>Цена:</b> от 400$

📞 Для точного расчёта напишите @bzbddn7763"""
}

def get_ai_response(user_text, category=None):
    """БЕСПЛАТНАЯ версия без OpenAI"""
    
    if category:
        category_lower = category.lower()
        for key in FURNITURE_ADVICE:
            if key in category_lower:
                return FURNITURE_ADVICE[key]
        return FURNITURE_ADVICE.get('кухня', "📞 Свяжитесь с менеджером @bzbddn7763")
    
    text_lower = user_text.lower()
    
    if any(word in text_lower for word in ['кухня', 'кухню', 'кухонный']):
        return FURNITURE_ADVICE['кухня']
    elif any(word in text_lower for word in ['детская', 'ребёнок', 'малыш']):
        return FURNITURE_ADVICE['детская']
    elif any(word in text_lower for word in ['прихожая', 'коридор', 'вход']):
        return FURNITURE_ADVICE['прихожая']
    elif any(word in text_lower for word in ['стол', 'рабочее', 'офис']):
        return FURNITURE_ADVICE['рабочий стол']
    elif any(word in text_lower for word in ['спальня', 'кровать', 'спать']):
        return FURNITURE_ADVICE['спальня']
    elif any(word in text_lower for word in ['шкаф', 'гардероб', 'хранение']):
        return FURNITURE_ADVICE['шкаф']
    
    return """🤖 <b>СПАСИБО ЗА ОБРАЩЕНИЕ!</b>

Мы изготавливаем мебель любой сложности:
🍽 Кухни
🧒 Детские комнаты  
🚪 Прихожие
💻 Рабочие места
🛏 Спальни
🚪 Шкафы и гардеробные

✅ Индивидуальный дизайн
✅ Бесплатный замер
✅ Гарантия 2 года

📞 <b>Напишите менеджеру @bzbddn7763</b> для бесплатной консультации!"""

# ============ ФУНКЦИИ BOT API ============
def get_updates(offset=None):
    params = {'timeout': 30, 'offset': offset}
    try:
        response = requests.get(URL + 'getUpdates', params=params, timeout=40)
        return response.json()
    except Exception as e:
        logger.error(f"❌ Ошибка get_updates: {e}")
        return {}

def send_message(chat_id, text, keyboard=None, parse_mode='HTML'):
    params = {
        'chat_id': chat_id,
        'text': text,
        'parse_mode': parse_mode,
        'disable_web_page_preview': True
    }
    if keyboard:
        params['reply_markup'] = json.dumps(keyboard)
    
    try:
        response = requests.post(URL + 'sendMessage', json=params, timeout=10)
        result = response.json()
        
        if result.get('ok'):
            logger.info(f"✅ Сообщение отправлено {chat_id}")
            return result
        else:
            logger.error(f"❌ Ошибка API: {result}")
            return None
            
    except Exception as e:
        logger.error(f"❌ Ошибка send_message: {e}")
        return None

def send_photo(chat_id, photo_url, caption="", keyboard=None):
    """Отправка фото по URL или file_id"""
    params = {
        'chat_id': chat_id,
        'photo': photo_url,
        'caption': caption,
        'parse_mode': 'HTML'
    }
    if keyboard:
        params['reply_markup'] = json.dumps(keyboard)
    
    try:
        response = requests.post(URL + 'sendPhoto', json=params, timeout=10)
        result = response.json()
        
        if result.get('ok'):
            logger.info(f"✅ Фото отправлено {chat_id}")
            if 'result' in result and 'photo' in result['result']:
                file_id = result['result']['photo'][-1]['file_id']
                return file_id
        else:
            logger.error(f"❌ Ошибка send_photo: {result}")
            
    except Exception as e:
        logger.error(f"❌ Ошибка send_photo: {e}")
    
    return None

def send_media_group(chat_id, media_list):
    """Отправка нескольких фото"""
    params = {
        'chat_id': chat_id,
        'media': json.dumps(media_list)
    }
    
    try:
        response = requests.post(URL + 'sendMediaGroup', json=params, timeout=10)
        result = response.json()
        
        if result.get('ok'):
            logger.info(f"✅ Медиа группа отправлена {chat_id}")
            return True
        else:
            logger.error(f"❌ Ошибка send_media_group: {result}")
            return False
            
    except Exception as e:
        logger.error(f"❌ Ошибка send_media_group: {e}")
        return False

def send_catalog_photos(chat_id, category):
    """Отправка фото каталога для категории"""
    category_map = {
        '🍽 Кухня': 'кухня',
        '🧒 Детская комната': 'детская',
        '🚪 Прихожая': 'прихожая',
        '💻 Рабочий стол': 'рабочий стол',
        '🛏 Спальня': 'спальня',
        '🚪 Шкаф': 'шкаф'
    }
    
    cat_key = category_map.get(category, category.lower())
    photos = FURNITURE_PHOTOS.get(cat_key, [])
    
    if not photos:
        send_message(chat_id, "📷 Фото для этой категории пока не добавлены", back_menu())
        return
    
    caption = FURNITURE_ADVICE.get(cat_key, f"📸 {category}")
    send_photo(chat_id, photos[0], caption=caption, keyboard=back_menu())
    
    if len(photos) > 1:
        media = []
        for i, photo in enumerate(photos[1:8]):
            media.append({
                'type': 'photo',
                'media': photo
            })
        
        if media:
            send_media_group(chat_id, media)

# ============ ПЕРЕСЫЛКА В АДМИНА ============
async def forward_to_admin_telethon(client_id, client_username, client_first_name, text, bot_message_id):
    """Пересылает сообщение клиента админу"""
    if client_id == ADMIN_ID:
        return True
    
    username_display = f"@{client_username}" if client_username else "нет username"
    name_display = client_first_name if client_first_name else "Неизвестно"
    
    save_client(client_id, client_username, client_first_name)
    save_message(client_id, text, is_from_admin=False)
    
    clients_db[client_id] = {
        'name': name_display,
        'username': client_username,
        'id': client_id,
        'bot_msg_id': bot_message_id
    }
    
    forward_text = (
        f"📩 <b>НОВОЕ СООБЩЕНИЕ ОТ КЛИЕНТА</b>\n\n"
        f"👤 <b>Имя:</b> {name_display}\n"
        f"🔗 <b>Username:</b> {username_display}\n"
        f"🆔 <b>ID:</b> <code>{client_id}</code>\n\n"
        f"💬 <b>Сообщение:</b>\n{text}\n\n"
        f"<i>Ответьте на это сообщение (Reply), чтобы ответить клиенту</i>"
    )
    
    try:
        msg = await telethon_client.send_message(ADMIN_ID, forward_text, parse_mode='html')
        message_to_client[msg.id] = {
            'client_id': client_id,
            'client_name': name_display,
            'client_username': client_username
        }
        logger.info(f"✅ Переслано админу. Client: {client_id}")
        return True
    except Exception as e:
        logger.error(f"❌ Ошибка пересылки: {e}")
        return False

# ============ ОТВЕТ КЛИЕНТУ ============
async def reply_to_client(admin_message_id, reply_text):
    if admin_message_id not in message_to_client:
        logger.error(f"❌ Не найден клиент для msg_id {admin_message_id}")
        return False
    
    client_info = message_to_client[admin_message_id]
    client_id = client_info['client_id']
    
    save_message(client_id, reply_text, is_from_admin=True)
    
    client_text = (
        f"📨 <b>ОТВЕТ ОТ МЕНЕДЖЕРА</b> @bzbddn7763:\n\n"
        f"{reply_text}\n\n"
        f"<i>Вы можете продолжить диалог, просто напишите сообщение</i>"
    )
    
    pending_messages.put({
        'chat_id': client_id,
        'text': client_text,
        'keyboard': main_menu()
    })
    
    try:
        await telethon_client.send_message(
            ADMIN_ID,
            f"✅ <b>ОТПРАВЛЕНО КЛИЕНТУ</b> {client_info['client_name']}:\n\n{reply_text}",
            parse_mode='html'
        )
    except Exception as e:
        logger.error(f"❌ Ошибка подтверждения админу: {e}")
    
    logger.info(f"✅ Ответ клиенту {client_id}")
    return True

def process_pending_messages():
    """Обработка очереди исходящих сообщений"""
    while True:
        try:
            msg = pending_messages.get(timeout=1)
            send_message(msg['chat_id'], msg['text'], msg.get('keyboard'))
            pending_messages.task_done()
        except queue.Empty:
            continue
        except Exception as e:
            logger.error(f"❌ Ошибка отправки из очереди: {e}")

# ============ КОМАНДЫ АДМИНА ============
def handle_admin_commands(text, chat_id):
    """Обработка команд админа в Bot API"""
    
    if text == '/clients':
        clients = get_all_clients()
        if not clients:
            send_message(chat_id, "📭 Пока нет клиентов")
            return True
        
        msg = "📋 <b>Список клиентов:</b>\n\n"
        for client in clients:
            msg += f"👤 {client[3]} (ID: <code>{client[1]}</code>)\n"
            msg += f"   @{client[2] or 'нет'}\n"
            msg += f"   Заказов: {client[7]}\n"
            msg += f"   Последняя активность: {client[6][:16]}\n\n"
        
        send_message(chat_id, msg)
        return True
    
    elif text == '/orders':
        orders = get_new_orders()
        if not orders:
            send_message(chat_id, "📭 Нет новых заказов")
            return True
        
        msg = "🛒 <b>Новые заказы:</b>\n\n"
        for order in orders:
            msg += f"📦 Заказ #{order[0]}\n"
            msg += f"   Клиент: {order[8]} (@{order[7] or 'нет'})\n"
            msg += f"   🆔 ID: <code>{order[6]}</code>\n"
            msg += f"   Категория: {order[2]}\n"
            msg += f"   Описание: {order[3] or 'Нет'}\n"
            msg += f"   Дата: {order[5][:16]}\n\n"
        
        send_message(chat_id, msg)
        return True
    
    elif text.startswith('/status '):
        parts = text.split(' ', 2)
        if len(parts) >= 3:
            try:
                order_id = int(parts[1])
                status = parts[2]
                if update_order_status(order_id, status):
                    send_message(chat_id, f"✅ Статус заказа #{order_id} изменён на: <b>{status}</b>")
                else:
                    send_message(chat_id, "❌ Ошибка обновления статуса")
            except ValueError:
                send_message(chat_id, "❌ Формат: /status ID статус\nПример: /status 1 processing")
        else:
            send_message(chat_id, "❌ Формат: /status ID статус")
        return True
    
    elif text.startswith('/reply '):
        parts = text.split(' ', 2)
        if len(parts) >= 3:
            try:
                target_id = int(parts[1])
                message = parts[2]
                
                save_message(target_id, message, is_from_admin=True)
                
                send_message(target_id,
                    f"📨 <b>ОТВЕТ ОТ МЕНЕДЖЕРА</b> @bzbddn7763:\n\n{message}\n\n"
                    f"<i>Вы можете продолжить диалог</i>",
                    main_menu()
                )
                
                send_message(chat_id, f"✅ Отправлено клиенту {target_id}")
                
            except ValueError:
                send_message(chat_id, "❌ Неверный ID. Формат: /reply 123456789 текст")
        else:
            send_message(chat_id, "❌ Формат: /reply ID текст")
        return True
    
    elif text == '/start':
        send_message(chat_id,
            "👑 <b>Вы администратор бота Vault</b>\n\n"
            "<b>Команды:</b>\n"
            "/clients — список клиентов\n"
            "/orders — новые заказы\n"
            "/reply ID текст — ответить клиенту\n"
            "/status ID статус — изменить статус заказа\n\n"
            "<i>Или просто ответьте (Reply) на сообщение клиента</i>"
        )
        return True
    
    return False

# ============ TELETHON ОБРАБОТЧИКИ ============
@telethon_client.on(events.NewMessage)
async def telethon_handler(event):
    if event.sender_id != ADMIN_ID or event.out:
        return
    
    text = event.text
    
    if event.is_reply:
        reply_msg = await event.get_reply_message()
        if reply_msg and reply_msg.id in message_to_client:
            await reply_to_client(reply_msg.id, text)
            return
    
    # Обработка команд в Telethon
    if text == '/clients':
        clients = get_all_clients()
        if not clients:
            await event.reply("📭 Пока нет клиентов")
            return
        
        msg = "📋 <b>Список клиентов:</b>\n\n"
        for client in clients:
            msg += f"👤 {client[3]} (ID: <code>{client[1]}</code>)\n"
            msg += f"   @{client[2] or 'нет'}\n"
            msg += f"   Заказов: {client[7]}\n"
            msg += f"   Последняя активность: {client[6][:16]}\n\n"
        
        await event.reply(msg, parse_mode='html')
    
    elif text == '/orders':
        orders = get_new_orders()
        if not orders:
            await event.reply("📭 Нет новых заказов")
            return
        
        msg = "🛒 <b>Новые заказы:</b>\n\n"
        for order in orders:
            msg += f"📦 Заказ #{order[0]}\n"
            msg += f"   Клиент: {order[8]} (@{order[7] or 'нет'})\n"
            msg += f"   🆔 ID: <code>{order[6]}</code>\n"
            msg += f"   Категория: {order[2]}\n"
            msg += f"   Описание: {order[3] or 'Нет'}\n"
            msg += f"   Дата: {order[5][:16]}\n\n"
        
        await event.reply(msg, parse_mode='html')
    
    elif text.startswith('/status '):
        parts = text.split(' ', 2)
        if len(parts) >= 3:
            try:
                order_id = int(parts[1])
                status = parts[2]
                if update_order_status(order_id, status):
                    await event.reply(f"✅ Статус заказа #{order_id} изменён на: <b>{status}</b>", parse_mode='html')
                else:
                    await event.reply("❌ Ошибка обновления статуса")
            except ValueError:
                await event.reply("❌ Формат: /status ID статус")
    
    elif text.startswith('/reply '):
        parts = text.split(' ', 2)
        if len(parts) >= 3:
            try:
                target_id = int(parts[1])
                message = parts[2]
                
                save_message(target_id, message, is_from_admin=True)
                
                send_message(target_id,
                    f"📨 <b>ОТВЕТ ОТ МЕНЕДЖЕРА</b> @bzbddn7763:\n\n{message}\n\n"
                    f"<i>Вы можете продолжить диалог</i>",
                    main_menu()
                )
                
                await event.reply(f"✅ Отправлено клиенту {target_id}")
                
            except ValueError:
                await event.reply("❌ Неверный ID. Формат: /reply 123456789 текст")
        else:
            await event.reply("❌ Формат: /reply ID текст")

# ============ КЛАВИАТУРЫ ============
def main_menu():
    return {
        "keyboard": [
            [{"text": "🏢 О нас"}, {"text": "⭐ Топ 5 причин"}],
            [{"text": "🛋️ Каталог мебели"}, {"text": "🎯 Подобрать мебель"}],
            [{"text": "📱 Наши соцсети"}, {"text": "📞 Связаться с нами"}],
            [{"text": "🛒 Сделать заказ"}]
        ],
        "resize_keyboard": True
    }

def next_button():
    return {"keyboard": [[{"text": "▶️ Далее"}]], "resize_keyboard": True}

def catalog_menu():
    return {
        "keyboard": [
            [{"text": "🍽 Кухня"}, {"text": "🧒 Детская комната"}],
            [{"text": "🚪 Прихожая"}, {"text": "💻 Рабочий стол"}],
            [{"text": "🛏 Спальня"}, {"text": "🚪 Шкаф"}],
            [{"text": "◀️ Назад в меню"}]
        ],
        "resize_keyboard": True
    }

def ai_menu():
    return {
        "keyboard": [
            [{"text": "🍽 Кухня"}, {"text": "🧒 Детская"}],
            [{"text": "🚪 Прихожая"}, {"text": "💻 Рабочий стол"}],
            [{"text": "🛏 Спальня"}, {"text": "🚪 Шкаф"}],
            [{"text": "◀️ Назад в меню"}]
        ],
        "resize_keyboard": True
    }

def back_menu():
    return {
        "keyboard": [[{"text": "🛋️ Другие категории"}], [{"text": "◀️ Назад в меню"}]],
        "resize_keyboard": True
    }

def contact_menu():
    return {
        "keyboard": [[{"text": "👤 Написать @bzbddn7763"}], [{"text": "◀️ Назад в меню"}]],
        "resize_keyboard": True
    }

def order_menu():
    return {
        "keyboard": [
            [{"text": "🍽 Кухня"}, {"text": "🧒 Детская"}],
            [{"text": "🚪 Прихожая"}, {"text": "💻 Рабочий стол"}],
            [{"text": "🛏 Спальня"}, {"text": "🚪 Шкаф"}],
            [{"text": "◀️ Назад в меню"}]
        ],
        "resize_keyboard": True
    }

def social_inline():
    return {
        "inline_keyboard": [
            [{"text": "📸 Instagram", "url": "https://www.instagram.com/vault.uz"}],
            [{"text": "✈️ Telegram канал", "url": "https://t.me/vault_only"}],
            [{"text": "💬 Написать менеджеру", "url": "https://t.me/bzbddn7763"}]
        ]
    }

# ============ ТЕКСТЫ ============
WELCOME_TEXT = """👋 Добро пожаловать в мир идеальной мебели!

Мы рады видеть вас в нашем боте. Здесь вы найдёте:
✨ Уникальные решения для вашего интерьера
🎨 Индивидуальный подход к каждому проекту
🔨 Качество, проверенное временем

Давайте вместе создадим пространство вашей мечты!"""

INVITATION_TEXT = """🌟 Мы — команда профессионалов, создающая мебель с душой!

Наши преимущества:
• Эксклюзивный дизайн под ваш интерьер
• Премиальные материалы и фурнитура
• Точные сроки изготовления
• Полный сервис «под ключ»

Готовы преобразить ваше пространство? Нажмите «Далее»! 👇"""

ABOUT_TEXT = """🏢 О НАС

Мы создаём мебель, которая превращает обычное пространство в место силы, уюта и стиля. 

Наша цель — сочетать европейское качество, продуманный дизайн и долговечность в каждом проекте. 

В производстве мы используем новые мебельные технологии, современное оборудование и высококачественную древесину. 

Каждый проект для нас — индивидуальный. Мы учитываем размеры помещения, стиль интерьера и пожелания клиента.

Наша мебель — это инвестиция в комфорт вашего дома или бизнеса. 💎"""

REASONS_TEXT = """⭐ ТОП 5 ПРИЧИН ВЫБРАТЬ ИМЕННО НАС

𝟭. Индивидуальный дизайн под ваш дом
Мы не продаём «как у всех». Мы создаём мебель под ваши размеры, планировку и стиль жизни.

𝟮. Качество, которое служит годами
Используем проверенные материалы и надёжную фурнитуру. Никаких дешёвых решений.

𝟯. Честные цены без переплат
Прямое производство = разумная цена и прозрачная смета.

𝟰. Точные сроки изготовления
Сроки фиксируются в договоре — без «ещё чуть-чуть подождите».

𝟱. Полный сервис под ключ
Замер, 3D-проект, производство, доставка, установка — всё в одном месте."""

CATALOG_TEXT = """🛋️ КАТАЛОГ МЕБЕЛИ

Выберите категорию для просмотра фото:"""

AI_TEXT = """🤖 УМНЫЙ ПОДБОР МЕБЕЛИ

Я помогу подобрать идеальную мебель! 

Просто опишите:
• Какая комната (кухня, спальня, детская...)
• Что вам важно (стиль, цвет, функционал)
• Ваши пожелания

Или выберите категорию ниже 👇"""

CONTACT_TEXT = """📞 СВЯЗАТЬСЯ С НАМИ

Наш менеджер:
👤 @bzbddn7763

Нажмите на username выше или кнопку ниже, чтобы написать!"""

ORDER_TEXT = """🛒 СДЕЛАТЬ ЗАКАЗ

Выберите категорию мебели для заказа:"""

# ============ BOT API LOOP ============
def bot_api_loop():
    logger.info("🤖 Bot API запущен!")
    
    offset = None
    user_states = {}
    
    while True:
        try:
            updates = get_updates(offset)
            
            if updates and updates.get('result'):
                for update in updates['result']:
                    offset = update['update_id'] + 1
                    
                    if 'message' not in update:
                        continue
                    
                    message = update['message']
                    chat_id = message['chat']['id']
                    text = message.get('text', '')
                    user_id = message['from']['id']
                    username = message['from'].get('username', '')
                    first_name = message['from'].get('first_name', '')
                    
                    # Сохраняем клиента
                    save_client(user_id, username, first_name)
                    
                    # ОБРАБОТКА КОМАНД АДМИНА
                    if user_id == ADMIN_ID and text.startswith('/'):
                        if handle_admin_commands(text, chat_id):
                            continue
                    
                    # Безопасный доступ к состоянию пользователя
                    with user_states_lock:
                        state = user_states.get(user_id, 'start')
                    
                    handled = False
                    
                    if text == '/start':
                        send_message(chat_id, WELCOME_TEXT, next_button())
                        with user_states_lock:
                            user_states[user_id] = 'welcome'
                        handled = True
                    
                    elif text == '▶️ Далее' and state == 'welcome':
                        send_message(chat_id, INVITATION_TEXT, main_menu())
                        with user_states_lock:
                            user_states[user_id] = 'main'
                        handled = True
                    
                    elif text == '🏢 О нас':
                        send_message(chat_id, ABOUT_TEXT, main_menu())
                        handled = True
                    
                    elif text == '⭐ Топ 5 причин':
                        send_message(chat_id, REASONS_TEXT, main_menu())
                        handled = True
                    
                    elif text == '🛋️ Каталог мебели':
                        send_message(chat_id, CATALOG_TEXT, catalog_menu())
                        with user_states_lock:
                            user_states[user_id] = 'catalog'
                        handled = True
                    
                    elif text in ['🍽 Кухня', '🧒 Детская комната', '🚪 Прихожая', '💻 Рабочий стол', '🛏 Спальня', '🚪 Шкаф']:
                        if state == 'catalog':
                            send_catalog_photos(chat_id, text)
                        elif state == 'ai':
                            ai_response = get_ai_response(text, text)
                            send_message(chat_id, ai_response, contact_menu())
                        elif state == 'order':
                            order_id = save_order(user_id, text)
                            if order_id:
                                send_message(chat_id, 
                                    f"✅ <b>Заказ #{order_id} создан!</b>\n\n"
                                    f"Категория: {text}\n"
                                    f"Менеджер @bzbddn7763 скоро свяжется с вами для уточнения деталей.\n\n"
                                    f"Вы можете описать ваши пожелания прямо здесь.",
                                    main_menu())
                                
                                # Уведомляем админа
                                if telethon_loop and telethon_loop.is_running():
                                    asyncio.run_coroutine_threadsafe(
                                        telethon_client.send_message(
                                            ADMIN_ID,
                                            f"🛒 <b>НОВЫЙ ЗАКАЗ #{order_id}</b>\n\n"
                                            f"👤 Клиент: {first_name} (@{username or 'нет'})\n"
                                            f"🆔 ID: <code>{user_id}</code>\n"
                                            f"📦 Категория: {text}",
                                            parse_mode='html'
                                        ),
                                        telethon_loop
                                    )
                            with user_states_lock:
                                user_states[user_id] = 'main'
                        handled = True
                    
                    elif text == '🛋️ Другие категории':
                        send_message(chat_id, CATALOG_TEXT, catalog_menu())
                        with user_states_lock:
                            user_states[user_id] = 'catalog'
                        handled = True
                    
                    elif text == '◀️ Назад в меню':
                        send_message(chat_id, "Главное меню:", main_menu())
                        with user_states_lock:
                            user_states[user_id] = 'main'
                        handled = True
                    
                    elif text == '📱 Наши соцсети':
                        send_message(chat_id, "📱 НАШИ СОЦИАЛЬНЫЕ СЕТИ", social_inline())
                        handled = True
                    
                    elif text == '📞 Связаться с нами':
                        send_message(chat_id, CONTACT_TEXT, contact_menu())
                        handled = True
                    
                    elif text == '🛒 Сделать заказ':
                        send_message(chat_id, ORDER_TEXT, order_menu())
                        with user_states_lock:
                            user_states[user_id] = 'order'
                        handled = True
                    
                    elif text == '👤 Написать @bzbddn7763':
                        send_message(chat_id, "✉️ Напишите менеджеру @bzbddn7763", main_menu())
                        with user_states_lock:
                            user_states[user_id] = 'main'
                        handled = True
                    
                    elif text == '🎯 Подобрать мебель':
                        send_message(chat_id, AI_TEXT, ai_menu())
                        with user_states_lock:
                            user_states[user_id] = 'ai'
                        handled = True
                    
                    elif state == 'ai' and text:
                        ai_response = get_ai_response(text)
                        send_message(chat_id, ai_response, contact_menu())
                        handled = True
                    
                    if not handled and text:
                        msg_id = message['message_id']
                        
                        # Проверка на добавление описания к заказу
                        if state == 'order':
                            orders = get_client_orders(user_id)
                            if orders:
                                last_order = orders[0]
                                if update_order_description(last_order[0], text):
                                    send_message(chat_id,
                                        "✅ Ваши пожелания добавлены к заказу!\n"
                                        "Менеджер свяжется с вами в ближайшее время.",
                                        main_menu())
                                    with user_states_lock:
                                        user_states[user_id] = 'main'
                                    handled = True
                        
                        if not handled:
                            # Пересылаем админу
                            if telethon_loop and telethon_loop.is_running():
                                asyncio.run_coroutine_threadsafe(
                                    forward_to_admin_telethon(user_id, username, first_name, text, msg_id),
                                    telethon_loop
                                )
                            
                            if user_id != ADMIN_ID:
                                send_message(chat_id,
                                    "✅ Сообщение получено!\n\n"
                                    "Менеджер @bzbddn7763 скоро ответит вам лично.\n"
                                    "Обычно отвечаем в течение 45 минут ⏰",
                                    main_menu())
                            
                            with user_states_lock:
                                user_states[user_id] = 'main'
            
            time.sleep(0.1)
            
        except Exception as e:
            logger.error(f"❌ Ошибка Bot API: {e}")
            time.sleep(1)

# ============ MAIN ============
async def main():
    try:
        init_database()
        
        logger.info("🔐 Запускаем Telethon...")
        
        await telethon_client.start(phone=PHONE)
        
        me = await telethon_client.get_me()
        logger.info(f"✅ Telethon подключен как: {me.first_name} (@{me.username})")
        
        global telethon_loop
        telethon_loop = asyncio.get_event_loop()
        
        # Запуск потоков
        sender_thread = threading.Thread(target=process_pending_messages, daemon=True)
        sender_thread.start()
        
        bot_thread = threading.Thread(target=bot_api_loop, daemon=True)
        bot_thread.start()
        
        logger.info("\n" + "="*50)
        logger.info("🚀 БОТ ПОЛНОСТЬЮ ЗАПУЩЕН!")
        logger.info("="*50)
        logger.info(f"🤖 Bot API: активен")
        logger.info(f"👤 Telethon: @{me.username}")
        logger.info(f"👑 Админ ID: {ADMIN_ID}")
        logger.info(f"💾 База данных: {DB_FILE}")
        logger.info("\n💡 Команды для админа:")
        logger.info("   /start - помощь")
        logger.info("   /clients - список клиентов")
        logger.info("   /orders - новые заказы")
        logger.info("   /reply ID текст - ответить клиенту")
        logger.info("   /status ID статус - изменить статус заказа")
        
        await telethon_client.run_until_disconnected()
        
    except Exception as e:
        logger.critical(f"❌ Критическая ошибка: {e}")
        raise

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("👋 Бот остановлен пользователем")
    except Exception as e:
        logger.critical(f"❌ Фатальная ошибка: {e}")
        sys.exit(1)