import os
import datetime
import asyncio
import signal
from dotenv import load_dotenv
from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)
# Gunakan create_async_client untuk mendukung fitur Realtime
from supabase import create_async_client, AsyncClient

# 1. Environment & Setup
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

# Global variables (akan di-init di dalam main)
supabase: AsyncClient = None
app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

# 2. State & Constants
STORE_CODE, CATEGORY, DESCRIPTION, PHOTO = range(4)

STATUS_MESSAGES = {
    "SCHEDULED": "📅 *Komplain Dijadwalkan*\n\nKomplain No. `{ticket_number}` telah dijadwalkan oleh EDP untuk kunjungan/penanganan.",
    "OTW": "🛵 *EDP Dalam Perjalanan*\n\nEDP sedang menuju ke toko Anda untuk menangani komplain No. `{ticket_number}`. Harap siapkan area perbaikan.",
    "RESOLVED": "✅ *Komplain Selesai (Resolved)*\n\nKomplain No. `{ticket_number}` telah diselesaikan oleh EDP. Terima kasih!"
}

# 3. Handlers Conversation
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "Halo! Selamat datang di Bot Komplain EDP.\n\n"
        "Silakan masukkan *Kode Toko* Anda (Contoh: T001):",
        parse_mode="Markdown",
    )
    return STORE_CODE

async def get_store_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["store_code"] = update.message.text.upper()
    reply_keyboard = [["POS / Kasir", "EDC"], ["Jaringan / Router", "Printer"], ["CPU / Server", "Lainnya"]]
    await update.message.reply_text(
        f"Kode Toko tersimpan: *{context.user_data['store_code']}*\n\n"
        "Pilih kategori kendala yang dialami:",
        reply_markup=ReplyKeyboardMarkup(reply_keyboard, one_time_keyboard=True, resize_keyboard=True),
        parse_mode="Markdown",
    )
    return CATEGORY

async def get_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["category"] = update.message.text
    await update.message.reply_text(
        f"Kategori: *{context.user_data['category']}*\n\n"
        "Jelaskan rincian kendala yang terjadi secara detail:",
        reply_markup=ReplyKeyboardRemove(),
        parse_mode="Markdown",
    )
    return DESCRIPTION

async def get_description(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["description"] = update.message.text
    await update.message.reply_text(
        "Silakan kirimkan *Foto Bukti Kendala* (layar error / perangkat).\n\n"
        "Jika tidak ada foto, ketik /skip untuk melanjutkan.",
        parse_mode="Markdown",
    )
    return PHOTO

async def save_ticket_to_supabase(user_data: dict, chat_id: int, photo_url: str = None) -> str:
    now = datetime.datetime.now()
    ticket_number = f"EDP-{now.strftime('%Y%m%d%H%M%S')}"
    ticket_data = {
        "ticket_number": ticket_number,
        "store_code": user_data["store_code"],
        "category": user_data["category"],
        "description": user_data["description"],
        "image_url": photo_url,
        "telegram_chat_id": chat_id,
        "status": "OPEN",
    }
    # Operasi Async DB
    await supabase.table("tickets").insert(ticket_data).execute()
    return ticket_number

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("Memproses komplain dan mengunggah foto...")
    photo_file = await update.message.photo[-1].get_file()
    file_bytes = await photo_file.download_as_bytearray()
    file_path = f"tickets/{context.user_data['store_code']}_{int(datetime.datetime.now().timestamp())}.jpg"

    try:
        # Operasi Async Storage
        await supabase.storage.from_("ticket-images").upload(
            file=bytes(file_bytes),
            path=file_path,
            file_options={"content-type": "image/jpeg"},
        )
        photo_url = f"{SUPABASE_URL}/storage/v1/object/public/ticket-images/{file_path}"
    except Exception as e:
        print(f"Error uploading image: {e}")
        photo_url = None

    ticket_number = await save_ticket_to_supabase(context.user_data, update.effective_chat.id, photo_url)
    await update.message.reply_text(
        f"✅ *Komplain Berhasil Dibuat!*\n\n"
        f"🎫 No. Tiket: `{ticket_number}`\n"
        f"🏬 Toko: {context.user_data['store_code']}\n"
        f"🛠 Kategori: {context.user_data['category']}\n"
        f"📌 Status: *OPEN (Menunggu Konfirmasi EDP)*\n\n"
        f"EDP akan segera mengecek komplain ini.",
        parse_mode="Markdown",
    )
    return ConversationHandler.END

async def skip_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("Memproses komplain...")
    ticket_number = await save_ticket_to_supabase(context.user_data, update.effective_chat.id)
    await update.message.reply_text(
        f"✅ *Komplain Berhasil Dibuat (Tanpa Foto)!*\n\n"
        f"🎫 No. Tiket: `{ticket_number}`\n"
        f"🏬 Toko: {context.user_data['store_code']}\n"
        f"🛠 Kategori: {context.user_data['category']}\n"
        f"📌 Status: *OPEN (Menunggu Konfirmasi EDP)*\n\n"
        f"EDP akan segera mengecek komplain ini.",
        parse_mode="Markdown",
    )
    return ConversationHandler.END

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("Pembuatan komplain dibatalkan.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END

# 4. Callback Status Update (Async)
async def handle_status_update(payload):
    record = payload.get("new", {})
    old_record = payload.get("old", {})
    
    status_baru = record.get("status")
    status_lama = old_record.get("status")
    chat_id = record.get("telegram_chat_id")
    ticket_number = record.get("ticket_number")

    if status_baru != status_lama and status_baru in STATUS_MESSAGES and chat_id:
        text = STATUS_MESSAGES[status_baru].format(ticket_number=ticket_number)
        await app.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")
        print(f"🔔 Notifikasi status '{status_baru}' terkirim ke chat_id: {chat_id}")

# 5. Async Execution Utama
async def main():
    global supabase
    # Inisialisasi Async Client Supabase
    supabase = await create_async_client(SUPABASE_URL, SUPABASE_KEY)

    # Register Handlers Bot
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler("start", start), CommandHandler("komplain", start)],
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

    channel = supabase.channel("db-changes")
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)

    try:
        print("🔄 Mengaktifkan Supabase Realtime Listener...")
        await channel.on_postgres_changes(
            event="UPDATE",
            schema="public",
            table="tickets",
            callback=handle_status_update,
        ).subscribe()

        for sig in signals:
            loop.add_signal_handler(sig, stop_event.set)

        print("🚀 Bot EDP & Realtime Listener Siap Berjalan...")
        async with app:
            try:
                await app.start()
                await app.updater.start_polling(drop_pending_updates=True)
                await stop_event.wait()
            finally:
                print("\n🛑 Menghentikan bot dan menutup koneksi...")
                try:
                    if app.updater.running:
                        await app.updater.stop()
                finally:
                    if app.running:
                        await app.stop()
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)
        await supabase.remove_channel(channel)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass