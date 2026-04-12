import re
import asyncio
import random
from telethon import TelegramClient, events, errors

# --- CONFIGURATION ---
API_ID = 1234567  # Твой API ID
API_HASH = 'your_api_hash_here'
MY_ID = 000000000  # Твой Telegram ID (узнай через @userinfobot)
TARGET_COUNT = 50
MESSAGE_TEMPLATE = "Привет! Есть желание забрать твой nft подарок. Напиши, как освободишься, обсудим."
# ---------------------

class NFTManager:
    def __init__(self):
        self.client = TelegramClient('nft_manager_session', API_ID, API_HASH)
        self.links = []
        self.collected_set = set()
        self.is_ready = False
        self.is_running = False

    async def start(self):
        await self.client.start()
        print("--- NFT Manager (Telegram Controlled) Active ---")
        print(f"Logged in as: {await self.client.get_me()}")
        print("Waiting for messages and 'ПУСК' command...")
        
        @self.client.on(events.NewMessage)
        async def handler(event):
            # 1. Проверка на команду управления (только от тебя)
            if event.sender_id == MY_ID:
                if event.raw_text.strip().upper() == "ПУСК":
                    if self.is_ready and not self.is_running:
                        await event.respond("🚀 Команда принята. Начинаю рассылку...")
                        await self.execute_mailing()
                    elif self.is_running:
                        await event.respond("⚠️ Рассылка уже идет.")
                    else:
                        await event.respond("❌ Очередь еще не заполнена.")
                    return

            # 2. Сбор данных (если не в режиме рассылки)
            if not self.is_ready and not self.is_running:
                text = event.raw_text
                if not text: return

                found_links = re.findall(r't\.me/nft/[a-zA-Z0-9]+', text)
                
                for link in found_links:
                    if link not in self.collected_set:
                        self.collected_set.add(link)
                        self.links.append(link)
                        
                        # Отчет в консоль и (опционально) тебе в чат
                        print(f"Добавлен: {link} | База: [{len(self.links)}/{TARGET_COUNT}]")
                        
                        if len(self.links) >= TARGET_COUNT:
                            self.is_ready = True
                            print("Очередь заполнена.")
                            # Уведомление в Telegram, что можно жать ПУСК
                            await self.client.send_message(MY_ID, f"✅ Очередь заполнена ({TARGET_COUNT}/{TARGET_COUNT}). Жду команду ПУСК.")

        await self.client.run_until_disconnected()

    async def execute_mailing(self):
        self.is_running = True
        
        for i, link in enumerate(self.links):
            try:
                parts = link.split('/')
                if len(parts) < 4: continue
                target_identifier = parts[3]
                
                entity = await self.client.get_entity(target_identifier)
                await self.client.send_message(entity, MESSAGE_TEMPLATE)
                
                # Отчет тебе в Telegram, чтобы ты видел прогресс с телефона
                await self.client.send_message(MY_ID, f"📩 Доставлено: [{link}] — [Осталось: {len(self.links) - (i + 1)}/{TARGET_COUNT}]")
                
            except (errors.PeerIdInvalidError, errors.UsernameInvalidError, errors.UserPrivacyError):
                await self.client.send_message(MY_ID, f"🚫 Пропуск (закрытый профиль): [{link}]")
            except Exception as e:
                await self.client.send_message(MY_ID, f"⚠️ Ошибка {link}: {str(e)}")

            if i < len(self.links) - 1:
                delay = random.uniform(45, 90)
                await asyncio.sleep(delay)

        await self.client.send_message(MY_ID, "🏁 Миссия завершена. Готов к новому сбору.")
        self.links = []
        self.collected_set = set()
        self.is_ready = False
        self.is_running = False

if __name__ == "__main__":
    manager = NFTManager()
    asyncio.get_event_loop().run_until_complete(manager.start())
