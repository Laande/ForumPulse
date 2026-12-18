import discord
import asyncio

from src import db
from src.utils import get_channel
from src.config import BATCH_SIZE, ARCHIVED_THREADS_LIMIT


ARCHIVED_PAGE_SIZE = 100
ARCHIVED_REQUEST_DELAY = 0.5


async def forum_update(bot: discord.Client):
    server_ids = await db.get_servers()
    for i in range(0, len(server_ids), BATCH_SIZE):
        batch = server_ids[i:i + BATCH_SIZE]
        tasks = [process_server(server_id, bot) for server_id in batch]
        await asyncio.gather(*tasks)


async def check_still_exist(server_id: int, bot: discord.Client):
    guild = bot.get_guild(server_id)
    if not guild:
        await db.remove_server(server_id)
        return

    channels = await db.get_channels(server_id)
    for channel_id in channels['category'] + channels['forum'] + channels['post']:
        channel = guild.get_channel(channel_id)
        if not channel:
            await db.remove_channel(server_id, channel_id)


async def process_server(server_id: int, bot: discord.Client) -> int:
    already_check = set()
    unarchived_threads = 0

    await check_still_exist(server_id, bot)

    posts = await db.get_posts_for_server(server_id)
    for post_id in posts:
        if post_id not in already_check:
            already_check.add(post_id)
            if await update_post(post_id, bot):
                unarchived_threads += 1

    scanned_forums = set()

    forums = await db.get_forums_for_server(server_id)
    for forum_id in forums:
        if forum_id in scanned_forums:
            continue
        scanned_forums.add(forum_id)
        channel = bot.get_channel(forum_id)
        if channel:
            unarchived_threads += await update_forum(channel, bot, already_check)

    categories = await db.get_categories_for_server(server_id)
    for category_id in categories:
        channel = bot.get_channel(category_id)
        if channel:
            unarchived_threads += await update_category(channel, bot, already_check, scanned_forums)

    return unarchived_threads


async def update_category(category: discord.CategoryChannel, bot: discord.Client, already_check: set, scanned_forums: set) -> int:
    count = 0
    for channel in category.channels:
        if isinstance(channel, discord.ForumChannel) and channel.id not in scanned_forums:
            scanned_forums.add(channel.id)
            count += await update_forum(channel, bot, already_check)
    return count


async def update_forum(forum: discord.ForumChannel, bot: discord.Client, already_check: set) -> int:
    count = 0
    seen = 0
    before = None
    while ARCHIVED_THREADS_LIMIT is None or seen < ARCHIVED_THREADS_LIMIT:
        page_limit = ARCHIVED_PAGE_SIZE
        if ARCHIVED_THREADS_LIMIT is not None:
            page_limit = min(page_limit, ARCHIVED_THREADS_LIMIT - seen)
        kwargs = {"limit": page_limit}
        if before is not None:
            kwargs["before"] = before
        try:
            page = [thread async for thread in forum.archived_threads(**kwargs)]
        except discord.errors.Forbidden:
            break
        if not page:
            break
        seen += len(page)
        for thread in page:
            if thread.id not in already_check:
                already_check.add(thread.id)
                if thread.archived:
                    try:
                        await thread.edit(archived=False)
                        count += 1
                    except (discord.errors.NotFound, discord.errors.Forbidden):
                        pass
        if len(page) < page_limit:
            break
        before = page[-1].archive_timestamp
        await asyncio.sleep(ARCHIVED_REQUEST_DELAY)
    return count


async def update_post(thread_id: int, bot: discord.Client) -> bool:
    try:
        thread = await bot.fetch_channel(thread_id)
        if thread.archived:
            await thread.edit(archived=False)
            return True
    except (discord.errors.NotFound, discord.errors.Forbidden):
        pass
    return False


async def get_monitored_posts(bot: discord.Client, guild_id: int = None) -> set:
    post_set = set()
    if guild_id:
        channels = await db.list_channels_for_server(guild_id)
    else:
        channels = await db.list_all_channels()
    
    for item_id, category_type in channels:
        channel = await get_channel(item_id, bot)
        
        if not channel:
            continue
        
        if category_type == 'forum':
            for thread in channel.threads:
                post_set.add(thread.id)
            try:
                async for thread in channel.archived_threads(limit=ARCHIVED_THREADS_LIMIT):
                    post_set.add(thread.id)
            except discord.errors.Forbidden:
                pass

        elif category_type == 'category':
            for forum in channel.channels:
                if isinstance(forum, (discord.ForumChannel, discord.TextChannel)):
                    for thread in forum.threads:
                        post_set.add(thread.id)
                    try:
                        async for thread in forum.archived_threads(limit=ARCHIVED_THREADS_LIMIT):
                            post_set.add(thread.id)
                    except discord.errors.Forbidden:
                        pass

        elif category_type == 'post':
            post_set.add(item_id)

    return post_set