"""
AMN Assistant - drafts replies to students for Adeel to approve.

Every SCAN_MINUTES it checks:
  - every student 1-1 channel under the "Mentorship Group" categories
  - every message in the Premium Area "questions" channel
  - any message in the Premium Area that @mentions Adeel
For anything unanswered it writes a draft reply with Claude and posts it in a
private #ai-drafts channel with Send / Edit / Skip buttons. Nothing is sent to a
student until Adeel presses Send.
"""
import asyncio, base64, json, os, re, time, logging
from pathlib import Path

import aiohttp
import discord
from discord.ext import tasks

# ----------------------------------------------------------------- settings
DISCORD_TOKEN   = os.environ["DISCORD_TOKEN"].strip().strip("\"'")
ANTHROPIC_KEY   = re.sub(r"[^A-Za-z0-9_\-]", "", os.environ["ANTHROPIC_API_KEY"])   # drop any spaces, line breaks or stray characters
OWNER_ID        = int(os.environ.get("OWNER_ID", "711798614799679549"))
MODEL           = os.environ.get("MODEL", "claude-sonnet-5")
SCAN_MINUTES    = int(os.environ.get("SCAN_MINUTES", "60"))
MAX_AGE_HOURS   = int(os.environ.get("MAX_AGE_HOURS", "48"))   # ignore unanswered messages older than this
DRAFTS_CHANNEL  = os.environ.get("DRAFTS_CHANNEL", "ai-drafts")
MENTOR_PREFIX   = os.environ.get("MENTOR_CATEGORY_PREFIX", "mentorship group").lower()
PREMIUM_PREFIX  = os.environ.get("PREMIUM_CATEGORY_PREFIX", "premium area").lower()
SKIP_CHANNELS   = [s.strip() for s in os.environ.get("SKIP_CHANNELS", "group-sessions,mentorship-chat").split(",") if s.strip()]
DATA_DIR        = Path(os.environ.get("DATA_DIR", "data")); DATA_DIR.mkdir(exist_ok=True)
STATE_FILE      = DATA_DIR / "state.json"
EXAMPLES_FILE   = DATA_DIR / "examples.json"
KNOWLEDGE_DIR   = Path(__file__).parent / "knowledge"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("amn")

# ----------------------------------------------------------------- storage
def load_json(path, default):
    try: return json.loads(path.read_text())
    except Exception: return default

state = load_json(STATE_FILE, {"drafts": {}, "handled": {}, "next_id": 1})
# drafts:  id -> {channel_id, reply_to, text, status, student, question, flag}
# handled: channel_id -> id of the latest student message already drafted

def save_state(): STATE_FILE.write_text(json.dumps(state, indent=1))

examples = load_json(EXAMPLES_FILE, [])   # [{"q": "...", "a": "..."}]

def knowledge_text():
    parts = []
    for f in sorted(KNOWLEDGE_DIR.glob("*")):
        parts.append(f"=== {f.name} ===\n{f.read_text()}")
    return "\n\n".join(parts)

SYSTEM_BASE = """You draft Discord replies for Adeel, founder of AMN Trading, a futures trading mentorship.
Adeel reviews every draft before it is sent, so write exactly what he would send.

How to write:
- Sound like Adeel: casual, friendly, direct, short. Match the style of his real replies shown below.
- Answer using ONLY the AMN model and plans in the knowledge below and what Adeel has said in his past replies.
  Never invent rules, numbers, prices, dates or links. If you're not sure, say you'll check / ask a short question back.
- If a student shares a chart, look at it and judge it against the AMN rules (trend, zone, 6 tap, 50%, 100 EMA).
- Never promise profits or tell someone to take a trade right now.
- Keep it to what a quick Discord reply would be (usually 1-6 lines).

Flag the draft as sensitive (it still gets drafted) when it involves: refunds, payments, renewals or money owed;
a live "should I take this trade now" call; someone struggling, upset or wanting to quit; or a complaint.

If the message needs no reply at all (e.g. just "thanks", an emoji, or chat between students), set skip to true.

Respond with ONLY a JSON object, no other text:
{"reply": "<the message to send>", "sensitive": true/false, "reason": "<why sensitive, or empty>", "skip": true/false}
"""

def pick_examples(question, k=12):
    words = set(re.findall(r"[a-z0-9]{3,}", question.lower()))
    scored = []
    for ex in examples:
        ew = set(re.findall(r"[a-z0-9]{3,}", ex["q"].lower()))
        scored.append((len(words & ew), ex))
    scored.sort(key=lambda x: -x[0])
    top = [e for s, e in scored[:k] if s > 0] or [e for _, e in scored[:k]]
    return top

# ----------------------------------------------------------------- discord
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
client = discord.Client(intents=intents)
async def call_claude(body):
    """Call the Claude API directly, so only the API key header is ever sent."""
    headers = {"x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    async with aiohttp.ClientSession() as s:
        async with s.post("https://api.anthropic.com/v1/messages", headers=headers, json=body,
                          timeout=aiohttp.ClientTimeout(total=180)) as r:
            data = await r.json(content_type=None)
            if r.status != 200:
                msg = (data.get("error") or {}).get("message", "") if isinstance(data, dict) else str(data)
                raise RuntimeError(f"Claude API {r.status}: {msg}")
            return data

def is_owner(user): return user and user.id == OWNER_ID
def is_me(user): return user and client.user and user.id == client.user.id

def channel_kind(ch):
    """'student', 'questions', 'premium' or None."""
    if not isinstance(ch, discord.TextChannel) or ch.category is None: return None
    cat = ch.category.name.lower()
    if cat.startswith(MENTOR_PREFIX):
        if any(ch.name.lower().startswith(s.lower()) for s in SKIP_CHANNELS): return None
        return "student"
    if cat.startswith(PREMIUM_PREFIX):
        return "questions" if "questions" in ch.name.lower() else "premium"
    return None

async def drafts_channel(guild):
    ch = discord.utils.get(guild.text_channels, name=DRAFTS_CHANNEL)
    if ch: return ch
    owner = guild.get_member(OWNER_ID) or await guild.fetch_member(OWNER_ID)
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        owner: discord.PermissionOverwrite(view_channel=True, send_messages=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
    }
    return await guild.create_text_channel(DRAFTS_CHANNEL, overwrites=overwrites, position=0,
                                           topic="Private: AMN Assistant drafts for Adeel to approve")

async def images_from(msgs, limit=3):
    out = []
    async with aiohttp.ClientSession() as s:
        for m in msgs:
            for a in m.attachments:
                if len(out) >= limit: return out
                ct = (a.content_type or "").split(";")[0]
                if ct in ("image/png", "image/jpeg", "image/gif", "image/webp") and a.size < 4_500_000:
                    async with s.get(a.url) as r:
                        data = await r.read()
                    out.append({"type": "image", "source": {"type": "base64", "media_type": ct,
                                "data": base64.b64encode(data).decode()}})
    return out

def label(m):
    if is_owner(m.author): return "Adeel"
    if is_me(m.author): return "Adeel (via assistant)"
    return m.author.display_name

async def write_draft(channel, history, pending):
    convo = "\n".join(f"{label(m)}: {m.clean_content or '[image]'}" for m in history[-25:])
    question = "\n".join(m.clean_content for m in pending)
    ex = pick_examples(question)
    ex_text = "\n\n".join(f"Student: {e['q']}\nAdeel: {e['a']}" for e in ex)
    content = [{"type": "text", "text":
        f"Channel: #{channel.name}\n\nRecent conversation (oldest first):\n{convo}\n\n"
        f"Messages that need a reply:\n{question}\n\nWrite Adeel's reply."}]
    content += await images_from(pending)
    system = [
        {"type": "text", "text": SYSTEM_BASE + "\n\nKNOWLEDGE\n" + knowledge_text(),
         "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "Examples of Adeel's real replies (copy his tone):\n\n" + (ex_text or "(none yet)")},
    ]
    resp = await call_claude({"model": MODEL, "max_tokens": 2000, "system": system,
                              "messages": [{"role": "user", "content": content}]})
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text").strip()
    m = re.search(r"\{.*\}", text, re.S)
    try: data = json.loads(m.group(0)) if m else {}
    except Exception: data = {}
    if not data: data = {"reply": text, "sensitive": False, "reason": "", "skip": False}
    return data

class DraftView(discord.ui.View):
    def __init__(self, did):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="Send", style=discord.ButtonStyle.success, emoji="✅", custom_id=f"amn:send:{did}"))
        self.add_item(discord.ui.Button(label="Edit", style=discord.ButtonStyle.primary, emoji="✏️", custom_id=f"amn:edit:{did}"))
        self.add_item(discord.ui.Button(label="Skip", style=discord.ButtonStyle.secondary, emoji="❌", custom_id=f"amn:skip:{did}"))

class EditModal(discord.ui.Modal, title="Edit reply"):
    def __init__(self, did):
        super().__init__()
        self.did = did
        self.box = discord.ui.TextInput(label="Reply", style=discord.TextStyle.paragraph,
                                        default=state["drafts"][did]["text"][:4000], max_length=4000)
        self.add_item(self.box)
    async def on_submit(self, inter):
        state["drafts"][self.did]["text"] = str(self.box.value); save_state()
        await send_draft(inter, self.did)

def card(did):
    d = state["drafts"][did]
    colour = discord.Colour.orange() if d.get("flag") else discord.Colour.green()
    e = discord.Embed(title=("⚠️ Check carefully: " + d["flag"]) if d.get("flag") else f"Reply to {d['student']}",
                      colour=colour)
    e.add_field(name=f"{d['student']} in <#{d['channel_id']}>", value=(d["question"] or "[image]")[:1000], inline=False)
    e.add_field(name="Draft", value=d["text"][:1000], inline=False)
    e.set_footer(text=f"Draft #{did} · status: {d['status']}")
    return e

async def send_draft(inter, did):
    d = state["drafts"][did]
    if d["status"] != "pending":
        return await inter.response.send_message(f"Already {d['status']}.", ephemeral=True)
    ch = client.get_channel(d["channel_id"])
    chunks = [d["text"][i:i + 1900] for i in range(0, len(d["text"]), 1900)] or ["(empty)"]
    try:
        ref = await ch.fetch_message(d["reply_to"])
        await ref.reply(chunks[0], mention_author=False)
    except Exception:
        await ch.send(chunks[0])
    for c in chunks[1:]:
        await ch.send(c)
    d["status"] = "sent"; save_state()
    await inter.response.edit_message(embed=card(did), view=None) if inter.message else await inter.response.send_message("Sent.", ephemeral=True)

@client.event
async def on_interaction(inter: discord.Interaction):
    cid = (inter.data or {}).get("custom_id", "")
    if not cid.startswith("amn:"): return
    if not is_owner(inter.user):
        return await inter.response.send_message("Only Adeel can use these.", ephemeral=True)
    _, action, did = cid.split(":")
    if did not in state["drafts"]:
        return await inter.response.send_message("Draft not found.", ephemeral=True)
    if action == "send": await send_draft(inter, did)
    elif action == "edit": await inter.response.send_modal(EditModal(did))
    elif action == "skip":
        state["drafts"][did]["status"] = "skipped"; save_state()
        await inter.response.edit_message(embed=card(did), view=None)

# ----------------------------------------------------------------- scanning
async def pending_in(ch, kind, since_ts):
    """Return (history, pending student messages) for one channel."""
    history = [m async for m in ch.history(limit=40)][::-1]
    if not history: return history, []
    if kind in ("student", "questions"):
        pending = []
        for m in reversed(history):
            if is_owner(m.author) or is_me(m.author): break
            if not m.author.bot: pending.insert(0, m)
        return history, pending
    # premium: only messages that @ Adeel, newer than the last scan, not answered by Adeel afterwards
    pending = []
    for i, m in enumerate(history):
        if m.created_at.timestamp() < since_ts or m.author.bot: continue
        if any(u.id == OWNER_ID for u in m.mentions):
            later = history[i + 1:]
            if not any(is_owner(x.author) or is_me(x.author) for x in later):
                pending.append(m)
    return history, pending

stats = {}

async def scan(guild, since_ts):
    out = await drafts_channel(guild)
    made = 0
    stats["checked"] = stats["blocked"] = stats["waiting"] = stats["skipped"] = 0; stats["errors"] = []
    for ch in guild.text_channels:
        kind = channel_kind(ch)
        if not kind: continue
        stats["checked"] += 1
        try:
            history, pending = await pending_in(ch, kind, since_ts)
        except discord.Forbidden:
            stats["blocked"] += 1; continue
        pending = [m for m in pending if m.created_at.timestamp() > time.time() - MAX_AGE_HOURS * 3600]
        if not pending: continue
        stats["waiting"] += 1
        last_id = str(pending[-1].id)
        if state["handled"].get(str(ch.id)) == last_id: continue      # already drafted
        try:
            data = await write_draft(ch, history, pending)
        except Exception as e:
            log.exception("draft failed in #%s: %s", ch.name, e)
            stats["errors"].append(f"#{ch.name}: {type(e).__name__}: {str(e)[:120]} {repr(e.__cause__)[:160] if e.__cause__ else ''}"); continue
        state["handled"][str(ch.id)] = last_id
        if data.get("skip"): stats["skipped"] += 1; save_state(); continue
        for od in state["drafts"].values():          # an older draft for this channel is now out of date
            if od["channel_id"] == ch.id and od["status"] == "pending": od["status"] = "replaced by newer draft"
        did = str(state["next_id"]); state["next_id"] += 1
        state["drafts"][did] = {"channel_id": ch.id, "reply_to": pending[-1].id, "text": data.get("reply", ""),
                                "status": "pending", "student": pending[-1].author.display_name,
                                "question": "\n".join(m.clean_content for m in pending)[-1000:],
                                "flag": data.get("reason") if data.get("sensitive") else ""}
        save_state()
        await out.send(embed=card(did), view=DraftView(did))
        text = data.get("reply", "") or "(empty)"                      # plain copy, easy to long-press and copy on a phone
        for i in range(0, len(text), 1900):
            await out.send(text[i:i + 1900])
        made += 1
        await asyncio.sleep(1)
    return made

async def learn_examples(guild, per_channel=300):
    """Build (student message -> Adeel reply) pairs from history so drafts copy his style."""
    pairs = []
    for ch in guild.text_channels:
        if channel_kind(ch) not in ("student", "questions"): continue
        try:
            msgs = [m async for m in ch.history(limit=per_channel)][::-1]
        except discord.Forbidden:
            continue
        q = []
        for m in msgs:
            if is_owner(m.author) and m.clean_content.strip():
                if q: pairs.append({"q": " ".join(q)[-600:], "a": m.clean_content[:800]})
                q = []
            elif not m.author.bot and m.clean_content.strip():
                q.append(m.clean_content)
    global examples
    examples = pairs[-1500:]
    EXAMPLES_FILE.write_text(json.dumps(examples))
    log.info("learned %d example replies", len(examples))

last_scan = time.time() - 3600

@tasks.loop(minutes=SCAN_MINUTES)
async def hourly():
    global last_scan
    since = last_scan; last_scan = time.time()
    for g in client.guilds:
        try:
            n = await scan(g, since)
            log.info("scan done in %s: %d drafts", g.name, n)
        except Exception:
            log.exception("scan failed in %s", g.name)

@tasks.loop(hours=24)
async def daily_learn():
    for g in client.guilds:
        try:
            await learn_examples(g)
        except Exception:
            log.exception("learning failed in %s", g.name)

@client.event
async def on_ready():
    log.info("logged in as %s", client.user)
    for g in client.guilds:
        try:
            ch = await drafts_channel(g)
            log.info("drafts channel ready in %s: #%s", g.name, ch.name)
            await ch.send("👋 AMN Assistant is online. Drafts will appear here. Type **!scan** to check now.")
        except Exception:
            log.exception("could not create the drafts channel in %s", g.name)
    for did, d in state["drafts"].items():
        if d["status"] == "pending": client.add_view(DraftView(did))
    if not daily_learn.is_running(): daily_learn.start()
    await asyncio.sleep(5)
    if not hourly.is_running(): hourly.start()

@client.event
async def on_message(m):
    # Adeel can type !scan (any channel) to run a scan straight away, or !learn to refresh his examples
    if not is_owner(m.author) or m.guild is None or m.content.strip() not in ("!scan", "!learn"): return
    if m.content.strip() == "!scan":
        await m.channel.send("Scanning…")
        n = await scan(m.guild, time.time() - 3600 * 6)
        msg = (f"Done: {n} new draft(s).\n"
               f"Channels checked: {stats['checked']} | can't read: {stats['blocked']} | "
               f"unanswered: {stats['waiting']} | no reply needed: {stats['skipped']} | model: {MODEL}")
        if stats["errors"]: msg += "\n⚠️ Errors:\n" + "\n".join(stats["errors"][:5])
        await m.channel.send(msg[:1900])
    elif m.content.strip() == "!learn":
        await learn_examples(m.guild)
        await m.channel.send(f"Learned {len(examples)} example replies.")

client.run(DISCORD_TOKEN)
