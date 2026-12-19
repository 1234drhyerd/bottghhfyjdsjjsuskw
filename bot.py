import os
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
import aiohttp
import json

# Telegram libraries
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, CallbackQueryHandler, filters

# --- Конфигурация ---
# Ключи теперь берутся из переменных окружения Render
API_TOKEN = os.getenv("BOT_TOKEN", "")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "") 
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL_NAME = "meta-llama/llama-3.1-70b-open-preview" 

# Логирование
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# База данных в памяти (для простоты демонстрации)
# Структура: { user_id: { "ai_prompt": "...", "is_active": False } }
users_db = {}

class TelegramBot:
    def __init__(self):
        # Инициализация приложения
        self.app = Application.builder().token(API_TOKEN).build()
        self._register_handlers()
        
        # Запуск HTTP сервера для UptimeRobot
        self._start_keep_alive_server()

    def _start_keep_alive_server(self):
        """Запускает локальный веб-сервер для ответа на пинги UptimeRobot"""
        class KeepAliveHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"OK")
            
            def log_message(self, format, *args):
                pass # Отключаем логирование запросов к keep-alive
            
        server = HTTPServer(('0.0.0.0', 8080), KeepAliveHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        logger.info("Keep-alive server started on port 8080")

    def _register_handlers(self):
        self.app.add_handler(CommandHandler("start", self.start))
        self.app.add_handler(CommandHandler("help", self.help))
        self.app.add_handler(CommandHandler("activate_ai", self.activate_ai))
        self.app.add_handler(CommandHandler("deactivate_ai", self.deactivate_ai))
        self.app.add_handler(CommandHandler("set_prompt", self.set_prompt))
        self.app.add_handler(CallbackQueryHandler(self.button_callback))
        # Обработка обычных сообщений (если AI активен)
        self.app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.ai_message_handler))

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if user_id not in users_db:
            users_db[user_id] = {"ai_prompt": "Ты полезный ассистент.", "is_active": False}
        
        keyboard = [
            [InlineKeyboardButton("🤖 Включить AI", callback_data="on_ai"),
             InlineKeyboardButton("Выкл AI", callback_data="off_ai")],
            [InlineKeyboardButton("⚙️ Задать Промпт", callback_data="set_p")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        status = "✅ Активен" if users_db[user_id]["is_active"] else "❌ Неактивен"
        
        await update.message.reply_text(
            f"Привет! Я твой менеджер аккаунтов.\n\n"
            f"Статус AI менеджера: {status}\n"
            f"Текущий промпт: {users_db[user_id]['ai_prompt'][:50]}...\n\n"
            f"Используй кнопки ниже:",
            reply_markup=reply_markup
        )

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text(
            "/start - Главное меню\n"
            "/activate_ai - Включить режим AI\n"
            "/deactivate_ai - Выключить режим AI\n"
            "/set_prompt <текст> - Установить роль AI (например: 'Отвечай кратко и по-русски')"
        )

    async def activate_ai(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if user_id not in users_db:
            users_db[user_id] = {"ai_prompt": "", "is_active": False}
        users_db[user_id]["is_active"] = True
        await update.message.reply_text("AI Менеджер включен! Теперь я буду отвечать за тебя.")

    async def deactivate_ai(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if user_id not in users_db:
            return
        users_db[user_id]["is_active"] = False
        await update.message.reply_text("AI Менеджер выключен.")

    async def set_prompt(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if user_id not in users_db:
            users_db[user_id] = {"ai_prompt": "", "is_active": False}
            
        # Получаем текст после команды /set_prompt
        prompt = " ".join(context.args)
        if not prompt:
            await update.message.reply_text("Использование: /set_prompt <ваш_промпт>")
            return
            
        users_db[user_id]["ai_prompt"] = prompt
        await update.message.reply_text(f"Промпт обновлен:\n{prompt}")

    async def button_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        if user_id not in users_db:
            users_db[user_id] = {"ai_prompt": "", "is_active": False}

        if query.data == "on_ai":
            users_db[user_id]["is_active"] = True
            await query.edit_message_text("✅ AI Менеджер включен!")
        elif query.data == "off_ai":
            users_db[user_id]["is_active"] = False
            await query.edit_message_text("❌ AI Менеджер выключен.")
        elif query.data == "set_p":
            await query.edit_message_text("Напиши новый промпт командой: /set_prompt <текст>")

    async def ai_message_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        if user_id not in users_db or not users_db[user_id]["is_active"]:
            return

        user_input = update.message.text
        system_prompt = users_db[user_id]["ai_prompt"]
        
        response_text = await self.call_openrouter(system_prompt, user_input)
        await update.message.reply_text(response_text)

    async def call_openrouter(self, system_prompt, user_message):
        if not OPENROUTER_API_KEY:
            return "Ошибка: Не задан ключ API в настройках среды (OPENROUTER_API_KEY)."

        headers = {
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json"
        }
        
        payload = {
            "model": MODEL_NAME,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ]
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(OPENROUTER_URL, headers=headers, json=payload) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return data["choices"][0]["message"]["content"]
                    else:
                        return f"Ошибка API ({resp.status})"
        except Exception as e:
            return f"Ошибка соединения: {str(e)}"

    def run(self):
        logger.info("Бот запущен...")
        self.app.run_polling()

if __name__ == "__main__":
    bot = TelegramBot()
    bot.run()