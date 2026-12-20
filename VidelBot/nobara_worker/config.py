"""Clone-scoped runtime configuration for the vendored Nobara application.

All credential-bearing values are supplied through a sanitized parent process
environment. Each clone receives its own MongoDB database and working directory.
"""
import os


def _int(name, default=0):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class config:
    API_ID = _int("NOBARA_API_ID")
    API_HASH = os.environ.get("NOBARA_API_HASH", "")
    BOT_TOKEN = os.environ.get("NOBARA_BOT_TOKEN", "")
    MUSIC_SESSION = os.environ.get("NOBARA_MUSIC_SESSION", "").strip()
    SUPPORT_CHAT_LINK = os.environ.get("NOBARA_SUPPORT_CHAT_LINK", "").strip()
    BOT_NAME = os.environ.get("NOBARA_BOT_NAME", "NobaraClone")
    BOT_USERNAME = os.environ.get("NOBARA_BOT_USERNAME", "")
    BOT_ID = _int("NOBARA_BOT_ID")
    WORKERS = 8
    MAX_MESSAGE_CACHE_SIZE = 100
    MAX_CONCURRENT_TRANSMISSIONS = 4

    BOT_VERSION = "Videl Manager"
    UPSTREAM_COMMIT = "e711418700d34ef7ea651b483f9f76ac5345853c"
    OWNER_ID = _int("NOBARA_OWNER_ID")
    OWNER_USERNAME = ""
    SUPPORT_CHAT = 0
    SUPPORT_CHAT_USERNAME = ""
    LOG_CHANNEL = _int("NOBARA_LOG_CHANNEL")
    ERROR_LOG_CHANNEL = _int("NOBARA_LOG_CHANNEL")
    DOWNLOAD_LOCATION = "downloads"
    COMMAND_PREFIXES = ["/", "!", "."]
    CMD_STARTERS = "/.!"
    STATS_IMG_URL = ""
    START_IMG_URL = ""
    HELP_IMG_URL = ""
    ALIVE_IMG_URL = ""

    MONGODB_URI = os.environ.get("NOBARA_MONGODB_URI", "")
    DATABASE_NAME = os.environ.get("NOBARA_DATABASE_NAME", "")

    # Optional upstream integrations remain unset unless explicitly supported.
    ARQ_API_KEY = os.environ.get("NOBARA_ARQ_API_KEY", "")
    BRAINSHOP_API_KEY = os.environ.get("NOBARA_BRAINSHOP_KEY", "")
    ARQ_API_URL = "https://arq.hamker.dev"
    CRICKET_API_URL = ""
    FOOTBALL_API_URL = ""
    BINGSEARCH_URL = ""
    NEWS_URL = ""
    shayri_api_url = ""
    BASE_URL = "https://api.waifu.pics"
    Movie_Api = ""
    Movie_RAC = ""
    Pokedex = ""
    OPENAI_KEY = os.environ.get("NOBARA_OPENAI_KEY", "")
    LYRICS_GENIUS_TOKEN = os.environ.get("NOBARA_LYRICS_GENIUS_TOKEN", "")
    GIT_USERNAME = ""
    GIT_URL_WITH_TOKEN = ""

    config = None


config.config = config
