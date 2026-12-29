"""Discord 봇. 카드를 버튼으로 올리고 누른 답을 창구(desk.py)에 전달한다.

실행: uv run --env-file .env python -m globee.bot
봇이 Discord에 먼저 접속하는 방식이라 공개 주소가 필요 없다.
정해 둔 서버와 채널에서, 정해 둔 사람이 누른 것과 적은 말만 받는다.
"""

import asyncio
import base64
import logging
import os
import re
import sys
from collections.abc import Mapping
from datetime import datetime, time
from uuid import UUID

import discord
from discord import app_commands
from discord.ext import tasks

from globee.adapters.discord import channel_for
from globee.adapters.tracing import decision_feedback, start_tracing
from globee.agents import AGENTS
from globee.bot.desk import Desk, Prompt
from globee.core import words
from globee.core.contract import Asks
from globee.core.db import open_checkpointer
from globee.core.outbox import SEOUL
from globee.core.runner import Runner
from globee.install import install

log = logging.getLogger(__name__)
MAX_IMAGE = 8 * 1024 * 1024
MAX_CHAT = 4000  # /쓰기 입력 창과 같다
BUTTON = re.compile(r"globee:(b|p|m):([0-9a-f-]{36}):(\d+)")  # 버튼, 고르기, 입력 창
WRITE = re.compile(r"globee:w:([a-z0-9_-]+)")  # /쓰기 입력 창
NOBODY = discord.AllowedMentions.none()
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


def make_write_modal(
    agent: str, title: str, fields: dict[str, str] | None = None
) -> discord.ui.Modal:
    """입력 창으로 받은 글은 채팅방에 남지 않는다."""
    modal = discord.ui.Modal(title=title[:45], custom_id=f"globee:w:{agent}")
    modal.add_item(
        discord.ui.TextInput(
            label="내용",
            custom_id="text",
            style=discord.TextStyle.paragraph,
            max_length=4000,
        )
    )
    for name, label in (fields or {}).items():
        modal.add_item(
            discord.ui.TextInput(
                label=label[:45], custom_id=name, required=False, max_length=50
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
    def __init__(
        self,
        desk: Desk,
        guild: int,
        channel: int,
        approvers: int | frozenset[int],
        chat: bool = True,
        channels: Mapping[str, int] | None = None,
    ) -> None:
        intents = discord.Intents.none()
        # 적은 말을 읽는 권한. 개발자 화면에서 켜지 않았으면 Discord가 접속을 끊는다
        intents.guild_messages = intents.message_content = chat
        super().__init__(intents=intents)
        self.desk, self.guild_id = desk, guild
        self.channel_id = channel  # 공용 채널
        self.channels = dict(channels or {})  # 따로 정한 요정의 채널
        self.approvers = (
            frozenset({approvers}) if isinstance(approvers, int) else approvers
        )
        self.tree = app_commands.CommandTree(self)
        self.busy = asyncio.Lock()  # 실행은 한 번에 하나씩 한다
        self.posting = asyncio.Lock()  # 카드 올리기도 한 번에 하나씩 한다
        self.connected = True  # 끊겨도 is_ready()는 참으로 남아서 따로 적는다
        add_commands(self)

    def listens(self, channel: int | None) -> bool:
        return channel == self.channel_id or channel in self.channels.values()

    def allowed(
        self, interaction: discord.Interaction, posted: int | None = None
    ) -> bool:
        """누른 사람은 Discord가 확인해 준 ID로 본다. 이름은 보지 않는다.

        posted는 누른 카드를 올린 채널. 설정을 바꾸기 전에 올린 카드도 누를 수 있다.
        """
        return (
            interaction.guild_id == self.guild_id
            and (
                self.listens(interaction.channel_id)
                or (posted is not None and interaction.channel_id == posted)
            )
            and interaction.user.id in self.approvers
        )

    async def call(self, work, *args):
        """DB와 외부 도구를 기다리는 동안 봇이 멈추지 않게 다른 스레드에서 한다."""
        async with self.busy:
            return await asyncio.to_thread(work, *args)

    async def setup_hook(self) -> None:
        guild = discord.Object(self.guild_id)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        self.post_cards.start()
        self.heartbeat.start()

    # 글 올리기와 따로 돈다. 올리기가 3분 넘게 걸려도 살아 있다고 적는다
    @tasks.loop(seconds=30)
    async def heartbeat(self) -> None:
        # Discord에 못 닿으면 적지 않는다. 그래야 서버가 웹훅으로 알린다
        if not (self.connected and self.is_ready() and not self.is_closed()):
            return
        try:  # busy도 기다리지 않는다
            await asyncio.to_thread(self.desk.beat)
        except Exception as error:
            log.error("살아 있음을 적지 못했습니다 (%s)", type(error).__name__)

    @tasks.loop(seconds=10)
    async def post_cards(self) -> None:
        # 스스로 올릴 때만 방해 금지를 지킨다. 명령이나 버튼 뒤에는 바로 올린다
        await self.post_now(datetime.now(SEOUL).time())

    @heartbeat.before_loop
    @post_cards.before_loop
    async def _wait_login(self) -> None:
        await self.wait_until_ready()

    async def post_now(self, quiet_at: time | None = None) -> None:
        # 올렸다고 적기 전에 또 읽으면 같은 카드가 두 번 올라간다. busy와는 다른 잠금이다
        async with self.posting:
            try:
                args = () if quiet_at is None else (quiet_at,)
                prompts = await self.call(self.desk.pending, *args)
            except Exception as error:  # 한 번 실패해도 다음 차례에 다시 한다
                log.error("카드를 올리지 못했습니다 (%s)", type(error).__name__)
                return
            for prompt in prompts:
                try:  # 한 채널의 권한 문제가 다른 채널의 카드를 막지 않는다
                    sent, channel = await self.put(prompt)
                    # 올린 직후 꺼지면 같은 카드가 한 번 더 올라올 수 있다. 답은 한 번만 받는다
                    await self.call(self.desk.mark_posted, prompt.id, sent, channel)
                except Exception as error:
                    log.error("카드를 올리지 못했습니다 (%s)", type(error).__name__)

    def channel(self, channel_id: int) -> discord.PartialMessageable:
        return self.get_partial_messageable(channel_id, guild_id=self.guild_id)

    async def put(self, prompt: Prompt) -> tuple[int | None, int]:
        """고칠 글이 있으면 고치고, 없거나 못 고치면 새로 올린다. (글 ID, 채널 ID)."""
        if prompt.message:
            posted = prompt.channel or self.channel_id
            try:
                await (
                    self.channel(posted)
                    .get_partial_message(prompt.message)
                    .edit(content=make_text(prompt), view=None, allowed_mentions=NOBODY)
                )
                return prompt.message, posted
            except discord.HTTPException:  # 누가 지웠을 수 있다
                pass
        target = self.channels.get(prompt.agent, self.channel_id)
        sent = await self.channel(target).send(
            make_text(prompt), view=make_view(prompt), allowed_mentions=NOBODY
        )
        return getattr(sent, "id", None), target

    async def tell(self, interaction: discord.Interaction, text: str) -> None:
        """본인에게만 답한다. 못 보내도 일은 이미 끝났으니 다음 처리를 이어 간다."""
        try:
            await interaction.followup.send(
                text[:1900], ephemeral=True, allowed_mentions=NOBODY
            )
        except Exception as error:
            log.error("답을 보내지 못했습니다 (%s)", type(error).__name__)

    async def run_command(self, interaction: discord.Interaction, work, *args) -> None:
        if not self.allowed(interaction):
            await interaction.response.send_message(words.NO_COMMAND, ephemeral=True)
            return
        if not interaction.response.is_done():  # 사진을 읽느라 먼저 했을 수 있다
            await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            said = await self.call(work, *args)
        except Exception as error:
            log.error("명령 실패 (%s)", type(error).__name__)
            said = words.LATER
        await self.tell(
            interaction, "\n".join(said) if isinstance(said, list) else said
        )
        await self.post_now()

    async def open_write(
        self,
        interaction: discord.Interaction,
        agent: str,
        title: str,
        fields: dict[str, str] | None = None,
    ) -> None:
        if not self.allowed(interaction):
            await interaction.response.send_message(words.NO_COMMAND, ephemeral=True)
            return
        await interaction.response.send_modal(make_write_modal(agent, title, fields))

    async def on_message(self, message: discord.Message) -> None:
        """정해 둔 채널들에 정해 둔 사람이 적은 말. 채널 ID는 서버가 달라도 겹치지 않는다."""
        if (
            not self.listens(message.channel.id)
            or message.author.id not in self.approvers
            or message.author.bot
            or message.webhook_id
            or message.type
            not in (discord.MessageType.default, discord.MessageType.reply)
        ):
            return
        text = message.content.strip()
        # 긴 글은 Discord가 message.txt 파일로 바꿔 보낸다
        filed = any(a.filename == "message.txt" for a in message.attachments)
        if len(text) > MAX_CHAT or (not text and filed):
            said: str | None = words.TOO_LONG
        elif not text or text.startswith("/"):
            return
        else:
            try:
                said = await self.call(self.desk.chat, text)
            except Exception as error:  # 적은 글은 로그에 남기지 않는다
                log.error("채팅 처리 실패 (%s)", type(error).__name__)
                said = words.LATER
        if said is None:
            return
        try:
            await message.reply(
                said[:1900], mention_author=False, allowed_mentions=NOBODY
            )
        except Exception as error:
            log.error("답을 보내지 못했습니다 (%s)", type(error).__name__)
        await self.post_now()

    async def on_disconnect(self) -> None:
        self.connected = False

    async def on_connect(self) -> None:
        self.connected = True

    async def on_resumed(self) -> None:
        self.connected = True

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        data: dict = dict(interaction.data or {})
        custom_id = str(data.get("custom_id", ""))
        if written := WRITE.fullmatch(custom_id):
            typed = read_fields(data)
            text = typed.pop("text", "")
            await self.run_command(
                interaction, self.desk.write, written[1], text, typed
            )
            return
        found = BUTTON.fullmatch(custom_id)
        if not found:
            return  # 명령어는 tree가 처리한다
        kind, prompt_id, number = found[1], UUID(found[2]), int(found[3])
        prompt = await asyncio.to_thread(self.desk.prompt, prompt_id)
        if not self.allowed(interaction, prompt.channel if prompt else None):
            log.warning("허가되지 않은 사람이 카드를 눌렀습니다")
            await interaction.response.send_message(words.NO_CARD, ephemeral=True)
            return
        if prompt is None:
            await interaction.response.send_message(words.CLOSED, ephemeral=True)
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
        try:
            said = await self.call(
                self.desk.answer, prompt_id, button, by, fields, picks
            )
        except Exception as error:  # 승인은 이미 처리됐을 수 있어 버튼을 남긴다
            log.error("답 처리 실패 (%s)", type(error).__name__)
            said = words.UNSURE
        await self.tell(interaction, said)
        if not said.startswith("⚠️") and interaction.message is not None:
            try:  # 답한 카드의 버튼을 지운다. 못 지워도 답은 한 번만 받는다
                await interaction.message.edit(view=None)
            except discord.HTTPException:
                pass
        await self.post_now()


def add_commands(bot: Bot) -> None:
    run = bot.run_command
    agents = bot.desk.runner.agents.values()

    def choices(wanted) -> list[app_commands.Choice[str]]:
        found = [a for a in agents if wanted(a)]
        return [app_commands.Choice(name=a.title, value=a.name) for a in found]

    @bot.tree.command(name="정리", description="앞으로 10일 일정을 지금 확인해요")
    async def scan(interaction: discord.Interaction) -> None:
        await run(interaction, bot.desk.submit, "organizer", {"scan": True})

    @bot.tree.command(
        name="일정", description="글로 일정을 넣어요. 날짜를 꼭 적어 주세요"
    )
    @app_commands.describe(내용="예: 금요일 7시 을지로에서 저녁")
    async def event(interaction: discord.Interaction, 내용: str) -> None:
        payload = {"kind": "text", "text": 내용}
        await run(interaction, bot.desk.submit, "calendar", payload)

    @bot.tree.command(
        name="루틴추천", description="핏 글로비에게 운동 루틴을 추천받아요"
    )
    async def recommend_workout(interaction: discord.Interaction) -> None:
        await run(interaction, bot.desk.recommend_workout)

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
                await interaction.response.send_message(words.BIG_PHOTO, ephemeral=True)
                return
            # 내려받기가 Discord의 3초 제한보다 길 수 있다
            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                data = await 사진.read()
            except Exception as error:
                log.error("사진을 읽지 못했습니다 (%s)", type(error).__name__)
                await interaction.followup.send(words.BAD_PHOTO, ephemeral=True)
                return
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
    @app_commands.choices(
        요정=choices(lambda a: isinstance(a, Asks) and getattr(a, "has_overview", True))
    )
    async def overview(
        interaction: discord.Interaction, 요정: app_commands.Choice[str]
    ) -> None:
        await run(interaction, bot.desk.overview, 요정.value)

    @bot.tree.command(name="쓰기", description="입력 창으로 글을 보내요")
    @app_commands.choices(
        에이전트=choices(lambda a: getattr(a, "write_payload", None) is not None)
    )
    async def write(
        interaction: discord.Interaction, 에이전트: app_commands.Choice[str]
    ) -> None:
        await bot.open_write(interaction, 에이전트.value, 에이전트.name)

    def opener(agent: str, title: str, fields: dict[str, str]):
        async def open_modal(interaction: discord.Interaction) -> None:
            await bot.open_write(interaction, agent, title, fields)

        return open_modal

    for agent in agents:  # 이름과 칸은 에이전트가 정한다
        if command := getattr(agent, "write_command", None):
            bot.tree.command(name=command["name"], description=command["description"])(
                opener(agent.name, agent.title, command["fields"])
            )

    @bot.tree.command(name="시세", description="동네 실거래를 나만 보게 보여줘요")
    @app_commands.describe(동="예: 강동구 천호동")
    @app_commands.choices(
        집종류=[
            app_commands.Choice(name=kind, value=kind)
            for kind in ("아파트", "빌라", "오피스텔")
        ]
    )
    async def market(
        interaction: discord.Interaction, 동: str, 집종류: app_commands.Choice[str]
    ) -> None:
        await run(interaction, bot.desk.market, 동, 집종류.value)

    @bot.tree.command(name="기록", description="최근 기록을 본인에게만 보여줘요")
    @app_commands.choices(에이전트=choices(lambda a: True))
    async def records(
        interaction: discord.Interaction,
        에이전트: app_commands.Choice[str] | None = None,
    ) -> None:
        only = 에이전트.value if 에이전트 else None
        await run(interaction, bot.desk.records, only)


def main() -> None:
    names = ("DISCORD_GUILD_ID", "DISCORD_CHANNEL_ID", "DISCORD_APPROVER_ID")
    guild, channel, approved = (os.environ.get(name, "") for name in names)
    token = os.environ.get("DISCORD_BOT_TOKEN")
    approvers = read_ids(approved)
    if not token or not (guild.isdigit() and channel.isdigit() and approvers):
        sys.exit(f"DISCORD_BOT_TOKEN과 {', '.join(names)}를 .env에 적어 주세요")
    # 봇에서 부른 LLM도 남긴다. 글, 사진, 답은 보내지 않는다
    if endpoint := os.environ.get("PHOENIX_COLLECTOR_ENDPOINT"):
        start_tracing(endpoint)
    runner = Runner(
        AGENTS, checkpointer=open_checkpointer(), feedback=decision_feedback()
    )
    desk = Desk(runner, install())
    default = int(channel)
    own = {a.name: int(channel_for(a.name)) for a in AGENTS}
    channels = {name: id_ for name, id_ in own.items() if id_ != default}
    run_bot(desk, token, int(guild), default, approvers, channels)


def read_ids(value: str) -> frozenset[int]:
    """쉼표로 나눈 사용자 ID. 하나라도 비었거나 숫자가 아니면 빈 값(켜지 않는다)."""
    parts = [part.strip() for part in value.split(",")]
    if not all(part.isdecimal() and int(part) for part in parts):
        return frozenset()
    return frozenset(map(int, parts))


def run_bot(
    desk: Desk,
    token: str,
    guild: int,
    channel: int,
    approvers: int | frozenset[int],
    channels: Mapping[str, int] | None = None,
) -> None:
    try:
        bot = Bot(desk, guild, channel, approvers, channels=channels)
        bot.run(token, log_handler=None)
    except discord.PrivilegedIntentsRequired:
        log.warning(
            "말로 시키기를 끄고 켭니다. Discord 개발자 화면에서 "
            "Message Content Intent를 켜면 쓸 수 있어요"
        )
        bot = Bot(desk, guild, channel, approvers, chat=False, channels=channels)
        bot.run(token, log_handler=None)
