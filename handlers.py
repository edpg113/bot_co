import asyncio
import os
import uuid
import logging
from datetime import datetime
from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import ContextTypes, ConversationHandler
from supabase import AsyncClient

# Definisi State Percakapan
STORE_CODE, CATEGORY, DESCRIPTION, PHOTO = range(4)

# Pilihan Kategori Masalah Toko
CATEGORIES = [
    ["Jaringan / Internet", "POS / Komputer Kasir"],
    ["Printer / Scanner", "EDC / Perangkat Lainnya"]
]

# Helper untuk generate nomor tiket unik
def generate_ticket_number() -> str:
    tanggal = datetime.now().strftime("%Y%m%d")
    kode_unik = uuid.uuid4().hex[:4].upper()
    return f"CO-{tanggal}-{kode_unik}"

# Helper untuk menyimpan tiket ke database Supabase
async def save_ticket_to_db(supabase: AsyncClient, data: dict):
    response = await supabase.table("tickets").insert(data).execute()
    return response.data


# 1. Entry Point: /start atau /komplain
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    user = update.effective_user
    
    await update.message.reply_text(
        f"Halo *{user.first_name}*! 👋\n"
        "Silakan masukkan **Kode Toko** yang mengalami kendala (contoh: `T123`):\n\n"
        "_Ketik /cancel kapan saja untuk membatalkan._",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove()
    )
    return STORE_CODE


# 2. Menerima Kode Toko (Langsung lanjut tanpa cek ke tabel database)
async def get_store_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    store_code = update.message.text.strip().upper()
    context.user_data["store_code"] = store_code

    reply_markup = ReplyKeyboardMarkup(
        CATEGORIES, one_time_keyboard=True, resize_keyboard=True
    )
    await update.message.reply_text(
        f"🏪 Kode Toko: *{store_code}*\n\n"
        "Pilih **Kategori Kendala**:",
        parse_mode="Markdown",
        reply_markup=reply_markup
    )
    return CATEGORY


# 3. Menerima Kategori Kendala
async def get_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    category = update.message.text.strip()
    context.user_data["category"] = category

    await update.message.reply_text(
        f"Kategori: *{category}*\n\n"
        "Jelaskan **detail kendala / keluhan** yang terjadi di toko secara singkat dan jelas:",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardRemove()
    )
    return DESCRIPTION


# 4. Menerima Deskripsi Kendala
async def get_description(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    description = update.message.text.strip()
    context.user_data["description"] = description

    await update.message.reply_text(
        "📸 Kirimkan **foto bukti kendala** (layar error, perangkat, dll).\n\n"
        "Jika tidak ada foto, ketik /skip untuk langsung mengirim laporan.",
        parse_mode="Markdown"
    )
    return PHOTO


# 5A. Menerima Foto & Upload ke Supabase Storage
async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    supabase: AsyncClient = context.bot_data.get("supabase")
    bucket_name = os.getenv("SUPABASE_BUCKET", "ticket-images")
    
    msg = await update.message.reply_text("⏳ Mengunggah foto dan menyimpan laporan...")

    try:
        # Ambil foto resolusi tertinggi
        photo_file = await update.message.photo[-1].get_file()
        photo_bytes = await photo_file.download_as_bytearray()

        store_code = context.user_data["store_code"]
        ticket_number = generate_ticket_number()
        file_name = f"{store_code}/{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.jpg"

        # Upload ke Supabase Storage
        await supabase.storage.from_(bucket_name).upload(
            path=file_name,
            file=bytes(photo_bytes),
            file_options={"content-type": "image/jpeg"}
        )

        # Ambil Public URL foto
        public_url = await supabase.storage.from_(bucket_name).get_public_url(file_name)

        # Simpan ke tabel tickets
        ticket_payload = {
            "ticket_number": ticket_number,
            "store_code": store_code,
            "category": context.user_data["category"],
            "description": context.user_data["description"],
            "image_url": public_url,
            "telegram_chat_id": update.effective_chat.id,
            "status": "OPEN"
        }
        await save_ticket_to_db(supabase, ticket_payload)

        await msg.edit_text(
            "✅ *Laporan Komplain Berhasil Dibuat!*\n\n"
            f"🎫 No. Tiket: `{ticket_number}`\n"
            f"🏪 Kode Toko: *{store_code}*\n"
            f"📂 Kategori: *{context.user_data['category']}*\n"
            f"📝 Keluhan: {context.user_data['description']}\n"
            "🖼️ Bukti Foto: Terlampir\n"
            "📌 Status: *OPEN*",
            parse_mode="Markdown"
        )
    except Exception as e:
        logging.error(f"Gagal simpan tiket dengan foto: {e}")
        await msg.edit_text(f"❌ Gagal menyimpan laporan: `{e}`", parse_mode="Markdown")

    context.user_data.clear()
    return ConversationHandler.END


# 5B. Skip Foto & Langsung Simpan Tiket
async def skip_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    supabase: AsyncClient = context.bot_data.get("supabase")
    msg = await update.message.reply_text("⏳ Menyimpan laporan tanpa foto...")

    try:
        store_code = context.user_data["store_code"]
        ticket_number = generate_ticket_number()
        
        ticket_payload = {
            "ticket_number": ticket_number,
            "store_code": store_code,
            "category": context.user_data["category"],
            "description": context.user_data["description"],
            "image_url": None,
            "telegram_chat_id": update.effective_chat.id,
            "status": "OPEN"
        }
        await save_ticket_to_db(supabase, ticket_payload)

        await msg.edit_text(
            "✅ *Laporan Komplain Berhasil Dibuat!*\n\n"
            f"🎫 No. Tiket: `{ticket_number}`\n"
            f"🏪 Kode Toko: *{store_code}*\n"
            f"📂 Kategori: *{context.user_data['category']}*\n"
            f"📝 Keluhan: {context.user_data['description']}\n"
            "📌 Status: *OPEN*",
            parse_mode="Markdown"
        )
    except Exception as e:
        logging.error(f"Gagal simpan tiket tanpa foto: {e}")
        await msg.edit_text(f"❌ Gagal menyimpan laporan: `{e}`", parse_mode="Markdown")

    context.user_data.clear()
    return ConversationHandler.END


# 6. Pembatalan Percakapan (/cancel)
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.message.reply_text(
        "🚫 Pembuatan laporan dibatalkan.",
        reply_markup=ReplyKeyboardRemove()
    )
    return ConversationHandler.END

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
            f"💬 *Respon EDP:*\n{response_text}"
        )

        # Jadwalkan pengiriman pesan async di event loop aktif
        if chat_id:
            loop.create_task(send_telegram_notification(bot, int(chat_id), pesan))

    return on_ticket_updated