import asyncio
import datetime as dt
import re
from contextvars import ContextVar
from typing import TYPE_CHECKING, NamedTuple, final, override

import discord as dc
import httpx2
from discord.ext import commands
from pydantic import BaseModel, Field

from toolbox.cache import TTLCache
from toolbox.discord import SUPPORTED_IMAGE_FORMATS
from toolbox.linker import (
    ItemActions,
    MessageLinker,
    ProcessedMessage,
    remove_view_after_delay,
)

if TYPE_CHECKING:
    from app.bot import GhosttyBot

type XKCDResult = XKCD | UnknownXKCD | XKCDFetchFailed

XKCD_REGEX = re.compile(r"\bxkcd#(\d+)", re.IGNORECASE)


class XKCD(BaseModel):
    comic_id: int = Field(alias="num")
    day: int
    month: int
    year: int
    title: str
    img: str
    link: str
    transcript: str
    alt: str
    extra_parts: dict[str, str] | None = None

    @property
    def url(self) -> str:
        return f"https://xkcd.com/{self.comic_id}"


class UnknownXKCD(NamedTuple):
    comic_id: int


class XKCDFetchFailed(NamedTuple):
    comic_id: int


@final
class XKCDMentionCache(TTLCache[int, XKCDResult]):
    @override
    async def fetch(self, key: int) -> None:
        async with httpx2.AsyncClient() as client:
            resp = await client.get(f"https://xkcd.com/{key}/info.0.json")
        if resp.is_success:
            self[key] = XKCD(**resp.json())
        else:
            self[key] = (
                UnknownXKCD(key) if resp.status_code == 404 else XKCDFetchFailed(key)
            )

    @override
    async def get(self, key: int) -> XKCDResult:
        if xkcd_result := await super().get(key):
            return xkcd_result
        msg = "fetch always sets the key so this should not be reachable"
        raise AssertionError(msg)


xkcd_mention_cache_var = ContextVar[XKCDMentionCache]("xkcd_mention_cache")
xkcd_mention_cache = xkcd_mention_cache_var.get


@final
class XKCDActions(ItemActions):
    action_singular = "linked this xkcd comic"
    action_plural = "linked these xkcd comics"


@final
class XKCDMentions(commands.Cog):
    def __init__(self, bot: GhosttyBot) -> None:
        self.bot = bot
        self.linker = MessageLinker()
        XKCDActions.linker = self.linker

    @staticmethod
    def get_embed(xkcd: XKCDResult) -> dc.Embed:
        match xkcd:
            case XKCD():
                date = dt.datetime(
                    day=xkcd.day, month=xkcd.month, year=xkcd.year, tzinfo=dt.UTC
                )
                embed = dc.Embed(title=xkcd.title, url=xkcd.url).set_footer(
                    text=f"{xkcd.alt}  •  {date:%B %-d, %Y}"
                )
                # Some comics like #3338 have an extremely long image, with
                # a `social_preview` image that's used in the website's og:image
                # instead.
                image = (xkcd.extra_parts or {}).get("social_preview", xkcd.img)
                # Some interactive comics have https://imgs.xkcd.com/comics/ as
                # their image, which results in no image showing because that
                # URL is not an image and also 403s. Check the extension
                # instead of hardcoding that URL since there could be other
                # comics with a different problematic image URL.
                _, _, ext = image.rpartition(".")
                if f".{ext}" in SUPPORTED_IMAGE_FORMATS:
                    embed.set_image(url=image)
                elif xkcd.transcript:
                    embed.description = xkcd.transcript
                if xkcd.extra_parts:
                    embed.add_field(
                        name="",
                        value="*This is an interactive comic; [press "
                        f"here]({xkcd.url}) to view it on xkcd.com.*",
                    )
                    embed.color = dc.Color.yellow()
                if xkcd.link:
                    embed.add_field(
                        name="",
                        value=f"[Press here]({xkcd.link}) to view the image's link.",
                    )
                return embed
            case UnknownXKCD(comic_id):
                return dc.Embed(color=dc.Color.red()).set_footer(
                    text=f"xkcd #{comic_id} does not exist"
                )
            case XKCDFetchFailed(comic_id):
                return dc.Embed(color=dc.Color.red()).set_footer(
                    text=f"Unable to fetch xkcd #{comic_id}"
                )

    async def process(self, message: dc.Message) -> ProcessedMessage:
        matches = dict.fromkeys(m[1] for m in XKCD_REGEX.finditer(message.content))
        xkcds = await asyncio.gather(
            *(xkcd_mention_cache().get(int(m)) for m in matches)
        )
        embeds = list(map(self.get_embed, xkcds))
        if len(embeds) > 10:
            omitted = dc.Embed(color=dc.Color.orange()).set_footer(
                text=f"{len(embeds) - 9} xkcd comics were omitted"
            )
            embeds = [*embeds[:9], omitted]
        return ProcessedMessage(embeds=embeds, item_count=len(embeds))

    @commands.Cog.listener("on_accepted_message")
    async def handle_mentions(self, message: dc.Message) -> None:
        output = await self.process(message)
        if output.item_count < 1:
            return
        try:
            sent_message = await message.reply(
                embeds=output.embeds,
                mention_author=False,
                view=XKCDActions(message, output.item_count),
            )
        except dc.HTTPException:
            return
        self.linker.link(message, sent_message)
        await remove_view_after_delay(sent_message)

    @commands.Cog.listener()
    async def on_message_delete(self, message: dc.Message) -> None:
        await self.linker.delete(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before: dc.Message, after: dc.Message) -> None:
        await self.linker.edit(
            before,
            after,
            message_processor=self.process,
            interactor=self.handle_mentions,
            view_type=XKCDActions,
        )


async def setup(bot: GhosttyBot) -> None:
    await bot.add_cog(XKCDMentions(bot))
