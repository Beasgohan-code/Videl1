from pyrogram import Client, filters
from pyrogram.types import Message
import os
from Nobara import app
import yt_dlp
from pyrogram.types import InputMediaVideo
from Nobara.helper.on_start import clear_downloads_folder
from config import config
from Nobara.decorator.save import save
from Nobara.decorator.errors import error

class Downloader:
    def __init__(self, download_path='downloads'):
        self.download_path = download_path
        if not os.path.exists(self.download_path):
            os.makedirs(self.download_path)

    def download(self, url):
        ydl_opts = {
            'format': 'best',
            'outtmpl': os.path.join(self.download_path, '%(title)s.%(ext)s'),
            'writethumbnail': True,
            'postprocessors': [
                {
                    'key': 'FFmpegVideoConvertor',
                    'preferedformat': 'mp4',
                },
                {
                    'key': 'EmbedThumbnail',
                    'already_have_thumbnail': True,
                },
            ],
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

            video_path = ydl.prepare_filename(info)
            thumb_path = None
            for file in os.listdir(self.download_path):
                if file.startswith(info['title']) and file.endswith('.jpg'):
                    thumb_path = os.path.join(self.download_path, file)
                    break

            video_info = {
                'video_path': video_path,
                'thumb_path': thumb_path,
                'duration': info.get('duration'),
                'quality': info.get('format_note'),
                'height': info.get('height'),
                'width': info.get('width'),
                'title': info.get('title'),
            }
            return video_info

downloader = Downloader()

@app.on_message(filters.command("ytdl" , prefixes=config.COMMAND_PREFIXES))
@error
@save
async def download_video(client: Client, message: Message):
    if len(message.command) < 2:
        await message.reply("Please provide a link.")
        return

    a = await message.reply_text("**Please Wait Downloading.....**")


    url = message.command[1]
    try:
        video_info = downloader.download(url)
        await a.edit_media(InputMediaVideo(
            media=video_info['video_path'],
            thumb=video_info['thumb_path'],
            caption=f"**{video_info['title']}**",
            width=video_info['width'],
            height=video_info['height'],
            supports_streaming=True
        ))
        clear_downloads_folder()
    except Exception as e:
        return


__module__ = "𝖣𝗈𝗐𝗇𝗅𝗈𝖺𝖽𝖾𝗋"


__help__ = """**𝖵𝗂𝖽𝖾𝗈 𝖣𝗈𝗐𝗇𝗅𝗈𝖺𝖽𝖾𝗋:**

- **𝖢𝗈𝗆𝗆𝖺𝗇𝖽𝗌:**
 ✧ `/𝗒𝗍𝖽𝗅 <𝗅𝗂𝗇𝗄>` : 𝖣𝗈𝗐𝗇𝗅𝗈𝖺𝖽𝗌 𝗍𝗁𝖾 𝖸𝗈𝗎𝖳𝗎𝖻𝖾/𝖨𝗇𝗌𝗍𝖺𝗀𝗋𝖺𝗆/𝖮𝗍𝗁𝖾𝗋𝗌 𝗏𝗂𝖽𝖾𝗈 𝖿𝗋𝗈𝗆 𝗍𝗁𝖾 𝗉𝗋𝗈𝗏𝗂𝖽𝖾𝖽 𝗅𝗂𝗇𝗄 𝖺𝗇𝖽 𝗎𝗉𝗅𝗈𝖺𝖽𝗌 𝗂𝗍 𝗐𝗂𝗍𝗁 𝗆𝖾𝗍𝖺𝖽𝖺𝗍𝖺.

- **𝖴𝗌𝖺𝗀𝖾:**
   𝟣. 𝖴𝗌𝖾 𝗍𝗁𝖾 `/𝗒𝗍𝖽𝗅` 𝖼𝗈𝗆𝗆𝖺𝗇𝖽 𝖿𝗈𝗅𝗅𝗈𝗐𝖾𝖽 𝖻𝗒 𝖺 𝗏𝖺𝗅𝗂𝖽 𝖵𝗂𝖽𝖾𝗈 𝗅𝗂𝗇𝗄.
 """
