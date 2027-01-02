"""Pastki klaviatura tartibi (v30).

Bu modulda faqat ma'lumot (matnlar). aiogram talab qilinmaydi, shuning uchun
testlar uni to'g'ridan-to'g'ri tekshira oladi. Qoida: bir-biriga vazifasi yaqin
tugmalar bitta qatorda yonma-yon turadi.
"""

# Hamma foydalanuvchi uchun: natija → kuzatuv → savdo → sozlama
USER_ROWS: tuple[tuple[str, ...], ...] = (
    ("🔥 Signallar", "📈 Statistika"),
    ("🔎 Jonli kuzatuv", "🗓 Hisobotlar"),
    ("⚡ Broker (Exness)",),
    ("⚙️ Sozlamalar", "📰 Yangiliklar"),
)

# Faqat admin uchun: boshqaruv → AI/odamlar → vositalar
ADMIN_ROWS: tuple[tuple[str, ...], ...] = (
    ("📡 Kanallar", "🔐 Access (ro'yxat)"),
    ("🤖 AI suhbat", "🛡 Adminlar"),
    ("🧮 Kalkulyator", "💲 Narx"),
    ("👥 Odamlar soni", "📢 Hammaga xabar"),
)

# v30: olib tashlangan tugmalar (klaviaturada yo'q)
REMOVED_BUTTONS: tuple[str, ...] = ("📚 Strategiyalar", "ℹ️ Ma'lumot")


def rows_for(is_admin: bool) -> tuple[tuple[str, ...], ...]:
    return USER_ROWS + ADMIN_ROWS if is_admin else USER_ROWS
