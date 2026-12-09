import os
import asyncio
import signal
import logging
from dotenv import load_dotenv
from supabase import create_async_client
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    filters,
)

# Import fungsi dan state dari handlers.py
from handlers import (
    STORE_CODE,
    CATEGORY,
    DESCRIPTION,
    PHOTO,
    start,
    get_store_code,
    get_category,
    get_description,
    handle_photo,
    skip_photo,
    cancel,
)

class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is alive!")

def run_healt_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()

# 1. Muat konfigurasi dari .env
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
ALLOWED_GROUP_ID = os.getenv("ALLOWED_GROUP_ID")  # Opsional: ID grup notifikasi pusat

if not all([BOT_TOKEN, SUPABASE_URL, SUPABASE_KEY]):
    raise ValueError("❌ Pastikan BOT_TOKEN, SUPABASE_URL, dan SUPABASE_KEY sudah diisi di .env!")

# Konfigurasi Logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
# Kurangi log HTTP request yang terlalu ramai dari library httpx/telegram
logging.getLogger("httpx").setLevel(logging.WARNING)

# 7 . Handler untuk menerima notifikasi perubahan status tiket dari Supabase Realtime
async def send_telegram_notification(bot, chat_id: int, text: str) -> None:
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="Markdown"
        )
    except Exception as e:
        logging.error(f"Gagal kirim notif Telegram ke {chat_id}: {e}")

# 8. Callback Realtime Supabase untuk perubahan status tiket
def create_realtime_callback(bot, loop: asyncio.AbstractEventLoop):
    def on_ticket_updated(payload: dict) -> None:
        # ambil data baru dan data lama dari payload realtime
        data_wrapper = payload.get("data", {})
        record = payload.get("record") or data_wrapper.get("record", {})
        old_record = payload.get("old_record") or data_wrapper.get("old_record") or {}

        if not record:
            return

        new_status = record.get("status")
        old_status = old_record.get("status")
        new_response = record.get("response")
        old_response = old_record.get("response")

        # Kirim notifikasi jika status berubah ATAU kolom response baru diisi/diperbarui
        status_changed = bool(new_status and new_status != old_status)
        response_changed = bool(new_response and new_response != old_response)

        if not (status_changed or response_changed):
            return

        ticket_number = record.get("ticket_number", "-")
        store_code = record.get("store_code", "-")
        category = record.get("category", "-")
        response_text = new_response or "-"
        chat_id = record.get("telegram_chat_id")

        pesan = (
            "🔔 *UPDATE TIKET KOMPLAIN*\n\n"
            f"🎫 No. Tiket: `{ticket_number}`\n"
            f"🏪 Kode Toko: *{store_code}*\n"
            f"📂 Kategori: *{category}*\n"
            f"📌 Status: *{new_status}*\n"
            f"💬 Respon EDP: *{response_text}*"
        )

        # Jadwalkan pengiriman pesan async di event loop aktif
        if chat_id:
            loop.create_task(send_telegram_notification(bot, int(chat_id), pesan))

    return on_ticket_updated

# 3. Fungsi Utama (Main Async Loop)
async def main():
    loop = asyncio.get_running_loop()
    # Inisialisasi Bot Telegram
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    # Inisialisasi Async Client Supabase & simpan ke bot_data agar bisa diakses handlers.py
    supabase = await create_async_client(SUPABASE_URL, SUPABASE_KEY)
    app.bot_data["supabase"] = supabase

    # Daftarkan ConversationHandler
    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CommandHandler("komplain", start),
        ],
        states={
            STORE_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_store_code)],
            CATEGORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_category)],
            DESCRIPTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_description)],
            PHOTO: [
                MessageHandler(filters.PHOTO, handle_photo),
                CommandHandler("skip", skip_photo),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )
    app.add_handler(conv_handler)

    # Aktifkan Supabase Async Realtime Listener
    print("🔄 Mengaktifkan Supabase Realtime Listener...")
    channel = supabase.channel("db-tickets-changes")
    await channel.on_postgres_changes(
        event="UPDATE",
        schema="public",
        table="tickets",
        callback=create_realtime_callback(app.bot, loop),
    ).subscribe()

    # Setup Event untuk menangkap Ctrl+C / SIGTERM secara bersih
    stop_event = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    threading.Thread(target=run_healt_server, daemon=True).start()

    # Jalankan Bot Polling secara Async
    print("🚀 Bot EDP & Realtime Listener Siap Berjalan! (Tekan Ctrl+C untuk berhenti)")
    async with app:
        await app.start()
        await app.updater.start_polling(drop_pending_updates=True)

        try:
            await stop_event.wait()
        finally:
            print("\n🛑 Menghentikan bot dan menutup koneksi Supabase...")
            await app.updater.stop()
            await app.stop()
            await supabase.remove_channel(channel)
            print("✅ Bot berhenti dengan aman.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass