from Videl.custom_filter import register
from Videl.utils.async_http import get


async def fetch_question(url):
    r = await get(url)
    try:
        data = r.json()
    except Exception:
        return None
    return data.get("question")


async def get_dare_question():
    return await fetch_question("https://api.truthordarebot.xyz/v1/dare")


async def get_truth_question():
    return await fetch_question("https://api.truthordarebot.xyz/v1/truth")


@register(pattern="dare")
async def dare(client, event):
    dare = await get_dare_question()
    if dare:
        await event.reply(f"{dare}")


@register(pattern="truth")
async def truth(client, event):
    truth = await get_truth_question()
    if truth:
        await event.reply(f"{truth}")
