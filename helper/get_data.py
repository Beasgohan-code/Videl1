from Videl.mongo.users_mongo import GetChatName


async def GetChat(chat_id: int, client=None):
    """This function return chat_title of the given chat_id from the database of the bot.

    Args:
        chat_id (int): chat_id: message.chat.id
        client (Client, optional): Pyrogram client instance.

    Returns:
        [type]: chat's title
    """
    if (await GetChatName(chat_id)) is not None:
        chat_title = await GetChatName(chat_id)
        return chat_title
    else:
        if client:
            await client.send_message(
                chat_id=chat_id,
                text=(
                    f"I couldn't find the chat in my database. Please execute /forcecachechat here to make me be able to store your chat's data!"
                ),
            )
        return
