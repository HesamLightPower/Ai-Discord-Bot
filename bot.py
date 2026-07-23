import os
import asyncio
import logging
import time
from collections import defaultdict, deque

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MODEL_NAME = os.getenv("MODEL_NAME", "gemini-2.5-flash")
MAX_HISTORY_TURNS = int(os.getenv("MAX_HISTORY_TURNS", "10"))
MAX_TOKENS = int(os.getenv("MAX_TOKENS", "1024"))
COMMAND_PREFIX = os.getenv("COMMAND_PREFIX", "!")

DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful, friendly assistant living inside a Discord server. "
    "Keep responses conversational and reasonably concise unless the user "
    "asks for detail. Use Discord-flavored markdown (```code```` blocks, "
    "**bold**, *italics*) where it helps readability."
)

if not DISCORD_TOKEN:
    raise RuntimeError("DISCORD_TOKEN is not set. Add it to your .env file.")
if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is not set. Add it to your .env file.")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("ai-discord-bot")

# ---------------------------------------------------------------------------
# Gemini client
# ---------------------------------------------------------------------------

genai_client = genai.Client(api_key=GEMINI_API_KEY)

# ---------------------------------------------------------------------------
# In-memory state
# ---------------------------------------------------------------------------

# channel_id -> deque of {"role": "user"/"assistant", "content": str}
conversation_history: dict[int, deque] = defaultdict(
    lambda: deque(maxlen=MAX_HISTORY_TURNS * 2)
)

# channel_id -> custom system prompt (falls back to DEFAULT_SYSTEM_PROMPT)
channel_personas: dict[int, str] = {}

# simple per-user cooldown tracking: user_id -> last_request_timestamp
last_request_time: dict[int, float] = {}
COOLDOWN_SECONDS = float(os.getenv("COOLDOWN_SECONDS", "2"))

# ---------------------------------------------------------------------------
# Discord bot setup
# ---------------------------------------------------------------------------

intents = discord.Intents.default()
intents.message_content = True  # required to read message text for mentions

bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents)


def is_on_cooldown(user_id: int) -> float:
    """Return remaining cooldown seconds (0 if not on cooldown)."""
    now = time.time()
    last = last_request_time.get(user_id, 0)
    remaining = COOLDOWN_SECONDS - (now - last)
    return max(0.0, remaining)


def mark_request(user_id: int) -> None:
    last_request_time[user_id] = time.time()


def split_message(text: str, limit: int = 2000) -> list[str]:
    """Split a long message into Discord-safe chunks, preferring newline breaks."""
    if len(text) <= limit:
        return [text]

    chunks = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at == -1:
            split_at = limit
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


async def generate_reply(channel_id: int, user_message: str) -> str:
    """Call the Gemini API with channel history and return the reply text.

    Gemini's chat format uses role "user" / "model" (not "assistant") and
    wraps text in a "parts" list, so history is stored in our own simple
    {"role", "content"} shape and converted to Gemini's `types.Content` here.
    """
    history = conversation_history[channel_id]
    system_prompt = channel_personas.get(channel_id, DEFAULT_SYSTEM_PROMPT)

    contents = [
        types.Content(
            role=turn["role"], parts=[types.Part.from_text(text=turn["content"])]
        )
        for turn in history
    ]
    contents.append(
        types.Content(role="user", parts=[types.Part.from_text(text=user_message)])
    )

    def _call():
        return genai_client.models.generate_content(
            model=MODEL_NAME,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                max_output_tokens=MAX_TOKENS,
            ),
        )

    # Run the blocking SDK call in a thread so we don't block the event loop
    response = await asyncio.to_thread(_call)

    reply_text = (response.text or "").strip()

    if not reply_text:
        reply_text = "(I didn't get a text response back — try rephrasing?)"

    # Update history (Gemini calls the assistant role "model", not "assistant")
    history.append({"role": "user", "content": user_message})
    history.append({"role": "model", "content": reply_text})

    return reply_text


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@bot.event
async def on_ready():
    logger.info(f"Logged in as {bot.user} (id: {bot.user.id})")
    try:
        synced = await bot.tree.sync()
        logger.info(f"Synced {len(synced)} slash command(s).")
    except Exception as e:
        logger.exception(f"Failed to sync slash commands: {e}")
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.listening, name="mentions & /ask"
        )
    )


@bot.event
async def on_message(message: discord.Message):
    # Never respond to ourselves or other bots
    if message.author.bot:
        return

    # Let prefix commands (like !ping) still work
    await bot.process_commands(message)

    # Respond when the bot is mentioned, or when someone replies to one of its messages
    is_mentioned = bot.user in message.mentions
    is_reply_to_bot = False
    if message.reference and message.reference.resolved:
        resolved = message.reference.resolved
        if isinstance(resolved, discord.Message) and resolved.author == bot.user:
            is_reply_to_bot = True

    if not (is_mentioned or is_reply_to_bot):
        return

    remaining_cooldown = is_on_cooldown(message.author.id)
    if remaining_cooldown > 0:
        await message.reply(
            f"Slow down a bit! Try again in {remaining_cooldown:.1f}s.",
            mention_author=False,
        )
        return
    mark_request(message.author.id)

    # Strip the mention text out of the message content
    content = message.content
    for mention in message.mentions:
        content = content.replace(f"<@{mention.id}>", "").replace(
            f"<@!{mention.id}>", ""
        )
    content = content.strip()

    if not content:
        await message.reply(
            "You mentioned me but didn't say anything — what's up?",
            mention_author=False,
        )
        return

    async with message.channel.typing():
        try:
            reply_text = await generate_reply(message.channel.id, content)
        except APIError as e:
            logger.error(f"Gemini API error: {e}")
            await message.reply(
                "Sorry, I hit an API error trying to respond. Please try again shortly.",
                mention_author=False,
            )
            return
        except Exception as e:
            logger.exception(f"Unexpected error: {e}")
            await message.reply(
                "Unexpected error occurred. The issue has been logged.",
                mention_author=False,
            )
            return

    for chunk in split_message(reply_text):
        await message.reply(chunk, mention_author=False)


# ---------------------------------------------------------------------------
# Prefix commands
# ---------------------------------------------------------------------------

@bot.command(name="ping")
async def ping(ctx: commands.Context):
    await ctx.send(f"Pong! Latency: {round(bot.latency * 1000)}ms")


# ---------------------------------------------------------------------------
# Slash commands
# ---------------------------------------------------------------------------

@bot.tree.command(name="ask", description="Ask the AI a one-off question")
@app_commands.describe(question="What do you want to ask?")
async def ask(interaction: discord.Interaction, question: str):
    remaining_cooldown = is_on_cooldown(interaction.user.id)
    if remaining_cooldown > 0:
        await interaction.response.send_message(
            f"Slow down a bit! Try again in {remaining_cooldown:.1f}s.",
            ephemeral=True,
        )
        return
    mark_request(interaction.user.id)

    await interaction.response.defer(thinking=True)

    try:
        reply_text = await generate_reply(interaction.channel_id, question)
    except APIError as e:
        logger.error(f"Gemini API error: {e}")
        await interaction.followup.send(
            "Sorry, I hit an API error trying to respond. Please try again shortly."
        )
        return
    except Exception as e:
        logger.exception(f"Unexpected error: {e}")
        await interaction.followup.send("Unexpected error occurred.")
        return

    chunks = split_message(reply_text)
    await interaction.followup.send(chunks[0])
    for chunk in chunks[1:]:
        await interaction.channel.send(chunk)


@bot.tree.command(name="reset", description="Clear this channel's conversation memory")
async def reset(interaction: discord.Interaction):
    conversation_history.pop(interaction.channel_id, None)
    await interaction.response.send_message(
        "Conversation memory for this channel has been cleared.", ephemeral=True
    )


@bot.tree.command(
    name="persona",
    description="Set a custom system prompt / personality for the bot in this channel",
)
@app_commands.describe(prompt="Describe how the bot should behave")
async def persona(interaction: discord.Interaction, prompt: str):
    channel_personas[interaction.channel_id] = prompt
    conversation_history.pop(interaction.channel_id, None)  # fresh start with new persona
    await interaction.response.send_message(
        "Persona updated for this channel. Conversation history was reset.",
        ephemeral=True,
    )


@bot.tree.command(
    name="persona_reset",
    description="Reset this channel's persona back to the default",
)
async def persona_reset(interaction: discord.Interaction):
    channel_personas.pop(interaction.channel_id, None)
    conversation_history.pop(interaction.channel_id, None)
    await interaction.response.send_message(
        "Persona reset to default for this channel.", ephemeral=True
    )


@bot.tree.command(name="help_ai", description="Show help for the AI bot")
async def help_ai(interaction: discord.Interaction):
    embed = discord.Embed(
        title="AI Bot Help",
        description="Here's how to use me:",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Chat naturally",
        value="Mention me (@bot) or reply to one of my messages to chat.",
        inline=False,
    )
    embed.add_field(
        name="/ask <question>",
        value="Ask a one-off question without needing to mention me.",
        inline=False,
    )
    embed.add_field(
        name="/reset",
        value="Clear this channel's conversation memory.",
        inline=False,
    )
    embed.add_field(
        name="/persona <prompt>",
        value="Give the bot a custom personality/system prompt for this channel.",
        inline=False,
    )
    embed.add_field(
        name="/persona_reset",
        value="Restore the default personality for this channel.",
        inline=False,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)