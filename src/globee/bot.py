"""Discord 봇. 카드를 버튼으로 올리고 누른 답을 창구(desk.py)에 전달한다.

실행: uv run --env-file .env python -m globee.bot
봇이 Discord에 먼저 접속하는 방식이라 공개 주소가 필요 없다.
정해 둔 서버와 채널에서, 정해 둔 사람이 누른 것만 받는다.
"""

import asyncio
import base64
import logging
import os
import re
import sys
from uuid import UUID

import discord
from discord import app_commands
from discord.ext import tasks

from globee.agents import AGENTS
from globee.core.db import open_checkpointer
from globee.core.log import setup_logging
from globee.core.runner import Runner
from globee.desk import Desk, Prompt
from globee.install import install

log = logging.getLogger(__name__)
MAX_IMAGE = 8 * 1024 * 1024
BUTTON = re.compile(r"globee:(b|p|m):([0-9a-f-]{36}):(\d+)")  # 버튼, 고르기, 입력 창
WRITE_MODAL = re.compile(r"globee:w:([a-z0-9_]+)")  # 공용 /쓰기 입력 창
NOBODY = discord.AllowedMentions.none()
DEFAULT_AGENTS = [
    app_commands.Choice(name="멘탈리티제련소", value="forge"),
    app_commands.Choice(name="전세사기탐지", value="dog"),
    app_commands.Choice(name="정리 요정", value="organizer"),
    app_commands.Choice(name="냉장고 요정", value="fridge"),
    app_commands.Choice(name="캘린더 요정", value="calendar"),
]
FAIRIES = [
    app_commands.Choice(name="정리 요정", value="organizer"),
    app_commands.Choice(name="냉장고 요정", value="fridge"),
    app_commands.Choice(name="캘린더 요정", value="calendar"),
]
LEVELS = [
    app_commands.Choice(name="충분해요", value="enough"),
    app_commands.Choice(name="조금 남았어요", value="low"),
    app_commands.Choice(name="다 썼어요", value="finished"),
]


def make_view(prompt: Prompt) -> discord.ui.View:
    """custom_id에 카드 ID를 적어 두어서 봇을 다시 켜도 버튼이 살아 있다."""
    view = discord.ui.View(timeout=None)
    if prompt.picks:
        view.add_item(
            discord.ui.Select(
                custom_id=f"globee:p:{prompt.id}:0",
                placeholder="여러 개 고를 수 있어요",
                min_values=1,
                max_values=min(len(prompt.picks), 25),
                options=[
                    discord.SelectOption(label=name[:100], value=str(n))
                    for n, name in enumerate(prompt.picks[:25])
                ],
            )
        )
    for n, button in enumerate(prompt.buttons[:20]):
        no = button.get("approved") is False or button.get("answer") == "stop"
        view.add_item(
            discord.ui.Button(
                label=button["label"][:80],
                style=discord.ButtonStyle.secondary
                if no
                else discord.ButtonStyle.primary,
                custom_id=f"globee:b:{prompt.id}:{n}",
            )
        )
    return view


def make_modal(prompt: Prompt, button: int) -> discord.ui.Modal:
    modal = discord.ui.Modal(
        title=prompt.title[:45], custom_id=f"globee:m:{prompt.id}:{button}"
    )
    for name, label in list(prompt.fields.items())[:5]:
        modal.add_item(
            discord.ui.TextInput(label=label[:45], custom_id=name, max_length=200)
        )
    return modal


def make_write_modal(agent: str, title: str) -> discord.ui.Modal:
    """채팅방에 원문을 남기지 않도록 Discord 팝업 입력창으로 글을 받는다."""
    modal = discord.ui.Modal(title=title[:45], custom_id=f"globee:w:{agent}")
    modal.add_item(
        discord.ui.TextInput(
            label="내용 (채팅방에 남지 않고 바로 전달돼요)",
            custom_id="text",
            style=discord.TextStyle.paragraph,
            max_length=3000,
        )
    )
    return modal


def make_text(prompt: Prompt) -> str:
    return "\n".join([f"**{prompt.title}**", *prompt.lines])[:1900]


def read_fields(data: dict) -> dict[str, str]:
    """입력 창에서 온 값. Discord는 칸마다 한 겹씩 싸서 보낸다."""
    found = {}
    for row in data.get("components", []):
        for part in row.get("components", [row.get("component", {})]):
            if "custom_id" in part:
                found[part["custom_id"]] = str(part.get("value", ""))
    return found


class Bot(discord.Client):
    def __init__(self, desk: Desk, guild: int, channel: int, approver: int) -> None:
        super().__init__(intents=discord.Intents.none())
        self.desk, self.guild_id = desk, guild
        self.channel_id, self.approver = channel, approver
        self.tree = app_commands.CommandTree(self)
        self._locks: dict[str, asyncio.Lock] = {}  # 서로 다른 작업은 막지 않는다
        add_commands(self)

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def allowed(self, interaction: discord.Interaction) -> bool:
        """누른 사람은 Discord가 확인해 준 ID로 본다. 이름은 보지 않는다."""
        return (
            interaction.guild_id == self.guild_id
            and interaction.channel_id == self.channel_id
            and interaction.user.id == self.approver
        )

    async def call(self, work, *args, key: str = "global"):
        """DB와 외부 도구를 기다리는 동안 봇이 멈추지 않게 다른 스레드에서 한다."""
        async with self._lock(key):
            return await asyncio.to_thread(work, *args)

    async def setup_hook(self) -> None:
        guild = discord.Object(self.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        self.post_cards.start()

    @tasks.loop(seconds=10)
    async def post_cards(self) -> None:
        try:
            await self.post_now()
        except Exception as error:  # 한 번 실패해도 다음 차례에 다시 한다
            log.error("카드를 올리지 못했습니다 (%s)", type(error).__name__)

    @post_cards.before_loop
    async def _wait_login(self) -> None:
        await self.wait_until_ready()

    async def post_now(self) -> None:
        channel = self.get_partial_messageable(self.channel_id, guild_id=self.guild_id)
        for prompt in await self.call(self.desk.pending):
            await channel.send(
                make_text(prompt), view=make_view(prompt), allowed_mentions=NOBODY
            )
            # 올린 직후 꺼지면 같은 카드가 한 번 더 올라올 수 있다. 답은 한 번만 받는다
            await self.call(self.desk.mark_posted, prompt.id)

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        data: dict = dict(interaction.data or {})
        custom_id = str(data.get("custom_id", ""))
        write_match = WRITE_MODAL.fullmatch(custom_id)
        if write_match:
            if not self.allowed(interaction):
                await interaction.response.send_message(
                    "이 명령을 쓸 권한이 없어요", ephemeral=True
                )
                return
            agent_name = write_match[1]
            text = read_fields(data).get("text", "")
            await interaction.response.defer(ephemeral=True, thinking=True)
            said = await self.call(
                self.desk.submit,
                agent_name,
                {"text": text},
                key=f"agent:{agent_name}",
            )
            await interaction.followup.send(
                said[:1900], ephemeral=True, allowed_mentions=NOBODY
            )
            await self.post_now()
            return
        found = BUTTON.fullmatch(custom_id)
        if not found:
            return  # 명령어는 tree가 처리한다
        if not self.allowed(interaction):
            log.warning("허가되지 않은 사람이 카드를 눌렀습니다")
            await interaction.response.send_message(
                "이 카드에 답할 권한이 없어요", ephemeral=True
            )
            return
        kind, prompt_id, number = found[1], UUID(found[2]), int(found[3])
        prompt = await asyncio.to_thread(self.desk.prompt, prompt_id)
        if prompt is None:
            await interaction.response.send_message(
                "이미 끝난 카드예요", ephemeral=True
            )
            return
        button: int | None = number
        fields: dict[str, str] = {}
        picks: list[str] = []
        if kind == "b" and number < len(prompt.buttons):
            if prompt.buttons[number].get("form"):
                await interaction.response.send_modal(make_modal(prompt, number))
                return
        elif kind == "p":
            button = None
            chosen = {int(v) for v in data.get("values", []) if str(v).isdigit()}
            picks = [name for n, name in enumerate(prompt.picks) if n in chosen]
        elif kind == "m":
            fields = read_fields(data)
        await interaction.response.defer(ephemeral=True, thinking=True)
        by = f"discord:{interaction.user.id}"
        said = await self.call(
            self.desk.answer,
            prompt_id,
            button,
            by,
            fields,
            picks,
            key=f"prompt:{prompt_id}",
        )
        await interaction.followup.send(said, ephemeral=True, allowed_mentions=NOBODY)
        if not said.startswith("⚠️") and interaction.message is not None:
            try:  # 답한 카드의 버튼을 지운다. 못 지워도 답은 한 번만 받는다
                await interaction.message.edit(view=None)
            except discord.HTTPException:
                pass
        await self.post_now()


def add_commands(bot: Bot) -> None:
    async def run(interaction: discord.Interaction, work, *args) -> None:
        if not bot.allowed(interaction):
            await interaction.response.send_message(
                "이 명령을 쓸 권한이 없어요", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            said = await bot.call(work, *args)
        except Exception as error:
            log.error("명령 실패 (%s)", type(error).__name__)
            said = "지금은 할 수 없어요. 잠시 뒤 다시 해 주세요"
        text = "\n".join(said) if isinstance(said, list) else said
        await interaction.followup.send(
            text[:1900], ephemeral=True, allowed_mentions=NOBODY
        )
        await bot.post_now()

    @bot.tree.command(name="정리", description="10일 뒤 일정을 지금 확인해요")
    async def scan(interaction: discord.Interaction) -> None:
        await run(interaction, bot.desk.submit, "organizer", {"scan": True})

    @bot.tree.command(name="일정", description="글로 일정을 넣어요")
    @app_commands.describe(내용="예: 금요일 7시 을지로에서 저녁")
    async def event(interaction: discord.Interaction, 내용: str) -> None:
        payload = {"kind": "text", "text": 내용}
        await run(interaction, bot.desk.submit, "calendar", payload)

    @bot.tree.command(name="저녁", description="있는 재료로 저녁 메뉴를 정해요")
    async def cook(interaction: discord.Interaction) -> None:
        await run(interaction, bot.desk.submit, "fridge", {"cook": True})

    @bot.tree.command(name="영수증", description="영수증 사진이나 산 것을 적어요")
    @app_commands.describe(사진="영수증 사진", 내용="예: 계란 10개, 대파 한 단")
    async def receipt(
        interaction: discord.Interaction,
        사진: discord.Attachment | None = None,
        내용: str | None = None,
    ) -> None:
        payload: dict = {"text": 내용 or ""}
        if 사진 is not None and bot.allowed(interaction):
            if 사진.size > MAX_IMAGE:
                await interaction.response.send_message(
                    "8MB 이하의 사진만 받아요", ephemeral=True
                )
                return
            data = await 사진.read()
            payload = {
                "image": base64.b64encode(data).decode(),
                "media_type": (사진.content_type or "").split(";")[0],
            }
        await run(interaction, bot.desk.submit, "fridge", payload)

    @bot.tree.command(name="재고", description="재료의 남은 양을 고쳐요")
    @app_commands.choices(상태=LEVELS)
    async def stock(
        interaction: discord.Interaction, 재료: str, 상태: app_commands.Choice[str]
    ) -> None:
        payload = {"stock": {"name": 재료, "level": 상태.value}}
        await run(interaction, bot.desk.submit, "fridge", payload)

    @bot.tree.command(name="현황", description="요정이 알고 있는 것을 보여줘요")
    @app_commands.choices(요정=FAIRIES)
    async def overview(
        interaction: discord.Interaction, 요정: app_commands.Choice[str]
    ) -> None:
        await run(interaction, bot.desk.overview, 요정.value)

    @bot.tree.command(name="쓰기", description="채팅에 남기지 않고 입력창으로 글을 보내요")
    @app_commands.choices(에이전트=DEFAULT_AGENTS)
    async def write_modal(
        interaction: discord.Interaction, 에이전트: app_commands.Choice[str]
    ) -> None:
        if not bot.allowed(interaction):
            await interaction.response.send_message(
                "이 명령을 쓸 권한이 없어요", ephemeral=True
            )
            return
        await interaction.response.send_modal(
            make_write_modal(에이전트.value, f"{에이전트.name} 입력")
        )

    @bot.tree.command(name="기록", description="최근 처리 기록을 본인에게만 보여줘요")
    @app_commands.choices(에이전트=DEFAULT_AGENTS)
    async def records(
        interaction: discord.Interaction, 에이전트: app_commands.Choice[str]
    ) -> None:
        await run(interaction, bot.desk.records, 에이전트.value)

    @bot.tree.command(name="보기", description="저장된 정리·시세 화면을 본인에게만 보여줘요")
    @app_commands.choices(에이전트=DEFAULT_AGENTS)
    async def view(
        interaction: discord.Interaction, 에이전트: app_commands.Choice[str]
    ) -> None:
        await run(interaction, bot.desk.view, 에이전트.value)


def main() -> None:
    names = ("DISCORD_GUILD_ID", "DISCORD_CHANNEL_ID", "DISCORD_APPROVER_ID")
    ids = [os.environ.get(name, "") for name in names]
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token or not all(i.isdigit() for i in ids):
        sys.exit(f"DISCORD_BOT_TOKEN과 {', '.join(names)}를 .env에 적어 주세요")
    runner = Runner(AGENTS, checkpointer=open_checkpointer())
    desk = Desk(runner, install())
    Bot(desk, *(int(i) for i in ids)).run(token, log_handler=None)


if __name__ == "__main__":
    setup_logging()
    main()
