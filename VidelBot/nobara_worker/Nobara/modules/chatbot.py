from Nobara import app, CHATBOT_GROUP, log
from Nobara.database.chatbotdb import enable_chatbot , disable_chatbot , is_chatbot_enabled
from pyrogram import Client , filters
from pyrogram.types import Message , CallbackQuery , InlineKeyboardButton , InlineKeyboardMarkup
from config import config
from Nobara.decorator.chatadmin import chatadmin
from pyrogram.enums import ChatAction
import httpx
from Nobara.decorator.save import save
from Nobara.decorator.errors import error

# Command to toggle announcement status
@app.on_message(filters.command("chatbot" , prefixes=config.COMMAND_PREFIXES) & filters.group)
@chatadmin
@error
@save
async def chatbot_handler(client: Client, message: Message):
    chat_id = message.chat.id

    if await is_chatbot_enabled(chat_id):
        # If already enabled, send a button to disable
        button = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔴 𝖣𝗂𝗌𝖺𝖻𝗅𝖾 𝖢𝗁𝖺𝗍𝖡𝗈𝗍", callback_data=f"disable_chatbot:{chat_id}")],
            [InlineKeyboardButton("🗑️", callback_data="delete")]]
        )
        await message.reply_text("**📢 𝖢𝗁𝖺𝗍𝖡𝗈𝗍 𝗂𝗌 𝖾𝗇𝖺𝖻𝗅𝖾𝖽 𝗂𝗇 𝗍𝗁𝗂𝗌 𝖼𝗁𝖺𝗍.**", reply_markup=button)
    else:
        # If not enabled, send a button to enable
        button = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🟢 𝖤𝗇𝖺𝖻𝗅𝖾 𝖢𝗁𝖺𝗍𝖡𝗈𝗍", callback_data=f"enable_chatbot:{chat_id}")],
            [InlineKeyboardButton("🗑️", callback_data="delete")]]

        )
        await message.reply_text("**📢 𝖢𝗁𝖺𝗍𝖡𝗈𝗍 𝗂𝗌 𝖽𝗂𝗌𝖺𝖻𝗅𝖾𝖽 𝗂𝗇 𝗍𝗁𝗂𝗌 𝖼𝗁𝖺𝗍.**", reply_markup=button)


# Callback query handler to enable/disable announcements
@app.on_callback_query(filters.regex("^(enable_chatbot|disable_chatbot):"))
@chatadmin
@error
async def toggle_announcements(client: Client, callback_query : CallbackQuery):
    action, chat_id = callback_query.data.split(":")
    chat_id = int(chat_id)
    chat = await client.get_chat(chat_id)

    if action == "enable_chatbot":
        await enable_chatbot(chat_id, chat.title, chat.username)
        await callback_query.message.edit_text("**🟢 𝖢𝗁𝖺𝗍𝖡𝗈𝗍 𝗁𝖺𝗌 𝖻𝖾𝖾𝗇 𝖾𝗇𝖺𝖻𝗅𝖾𝖽 𝖿𝗈𝗋 𝗍𝗁𝗂𝗌 𝖼𝗁𝖺𝗍.**")
    elif action == "disable_chatbot":
        await disable_chatbot(chat_id)
        await callback_query.message.edit_text("**🔴 𝖢𝗁𝖺𝗍𝖡𝗈𝗍 𝗁𝖺𝗏𝖾 𝖻𝖾𝖾𝗇 𝖽𝗂𝗌𝖺𝖻𝗅𝖾𝖽 𝖿𝗈𝗋 𝗍𝗁𝗂𝗌 𝖼𝗁𝖺𝗍.**")

@app.on_message(filters.group & filters.reply & filters.text, group=CHATBOT_GROUP)
@error
@save
async def handle_chatbot(client: Client, message: Message):
    # Group messages are filtered to replies, but be defensive: Pyrogram can
    # deliver service/channel messages without a user or reply author.
    user = getattr(message, "from_user", None)
    reply = getattr(message, "reply_to_message", None)
    replied_user = getattr(reply, "from_user", None) if reply is not None else None
    if user is None or replied_user is None or replied_user.id != config.BOT_ID:
        return

    if not await is_chatbot_enabled(message.chat.id):
        return

    if not config.BRAINSHOP_API_KEY:
        await message.reply_text("Chatbot is unavailable: its BrainShop API key is not configured by the operator.")
        return

    text = getattr(message, "text", None)
    if not isinstance(text, str) or not text.strip():
        return

    await client.send_chat_action(message.chat.id, action=ChatAction.TYPING)

    # A transient upstream failure must not permanently switch off the feature
    # for the entire chat. Keep diagnostics secret-free and fail this reply only.
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3)) as api_client:
            response = await api_client.get(
                "https://api.brainshop.ai/get",
                params={
                    "bid": 176809,
                    "key": config.BRAINSHOP_API_KEY,
                    "uid": user.id,
                    "msg": text.strip()[:1000],
                }
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("Invalid chatbot response")
            candidate = payload.get("cnt")
            if not isinstance(candidate, str) or not candidate.strip():
                raise ValueError("Chatbot response is empty")
            bot_response = candidate.strip()[:4000]
    except Exception as exc:
        log.warning("Chatbot API request failed (%s)", type(exc).__name__)
        await message.reply_text("Chatbot is temporarily unavailable. Please try again later.")
        return

    await message.reply_text(bot_response)

__module__ = "𝖢𝗁𝖺𝗍𝖻𝗈𝗍"

__help__ = "✧ /𝖼𝗁𝖺𝗍𝖻𝗈𝗍 : 𝖴𝗌𝖾 𝖨𝗍 𝖳𝗈 𝖤𝗇𝖺𝖻𝗅𝖾 𝖮𝗋 𝖣𝗂𝗌𝖺𝖻𝗅𝖾 𝖢𝗁𝖺𝗍𝖻𝗈𝗍 𝖨𝗇 𝖸𝗈𝗎𝗋 𝖦𝗋𝗈𝗎𝗉."
