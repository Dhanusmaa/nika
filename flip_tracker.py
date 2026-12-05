"""
flip_tracker.py — standalone Maze flip-result tracker and statistical checker.

IMPORTANT:
- This is NOT imported by bot.py and does not start with the NIKA bot.
- It uses a separate Telethon user session (default: flip_session).
- Run it manually with backfill, listen, or report commands.
- It stores results in the existing MongoDB database (default: mazepot),
  in a separate collection named "flips"; it does not modify POT/GUESS data.

Setup:
    pip install -r requirements.txt

Environment:
    API_ID, API_HASH, MONGO_URI (or MONGODB_URI), CHAT
    Optional: SESSION (default flip_session), DB_NAME (default mazepot)

Usage:
    python flip_tracker.py backfill 5000
    python flip_tracker.py listen
    python flip_tracker.py report
"""
import asyncio
import math
import os
import re
import sys

# ----------------------------------------------------------------- parsing
RESULT_RE = re.compile(r"(HEADS|TAILS)\s*[-\u2013\u2014]\s*you called\s*(heads|tails)", re.I)
PAYOUT_RE = re.compile(r"([+\-\u2212]\d+(?:\.\d+)?)\s*[\u00b7\u2022]\s*([\d.]+)\s*[x\u00d7]", re.I)
BAL_RE = re.compile(r"New balance:\s*([\d,]+)", re.I)
PLAYER_RE = re.compile(r"@(\w+)")


def parse_flip(text):
    """Dealer reply -> dict, or None if it is not a flip result."""
    if not text:
        return None
    m = RESULT_RE.search(text)
    if not m:
        return None
    result, call = m.group(1)[0].upper(), m.group(2)[0].upper()
    p = PAYOUT_RE.search(text)
    b = BAL_RE.search(text)
    pl = PLAYER_RE.search(text)
    delta = int(float(p.group(1).replace("\u2212", "-"))) if p else None
    return {
        "player": pl.group(1) if pl else None,
        "result": result,          # actual coin result: H / T
        "call": call,              # player's call: H / T
        "win": result == call,
        "delta": delta,
        "mult": float(p.group(2)) if p else None,
        "balance": int(b.group(1).replace(",", "")) if b else None,
    }


# ----------------------------------------------------------------- storage
def get_col():
    from pymongo import MongoClient

    mongo_uri = os.getenv("MONGO_URI") or os.getenv("MONGODB_URI")
    if not mongo_uri:
        raise RuntimeError("Set MONGO_URI or MONGODB_URI before running flip_tracker.py")
    col = MongoClient(mongo_uri)[os.getenv("DB_NAME", "mazepot")]["flips"]
    col.create_index([("source", 1), ("date", 1)])
    return col


def save_flip(col, doc):
    col.update_one({"_id": doc["_id"]}, {"$setOnInsert": doc}, upsert=True)


async def handle(col, msg):
    sender = await msg.get_sender()
    if not getattr(sender, "bot", False):  # ignore humans typing fake results
        return False
    f = parse_flip(msg.raw_text or msg.text)
    if not f:
        return False
    f.update({
        "_id": f"{msg.chat_id}:{msg.id}",
        "chat_id": msg.chat_id,
        "msg_id": msg.id,
        "date": msg.date,
        "source": getattr(sender, "username", None) or getattr(sender, "first_name", "dealer"),
    })
    await asyncio.to_thread(save_flip, col, f)
    return True


# ---------------------------------------------------------------- analysis
def _p_norm(z):
    return math.erfc(abs(z) / math.sqrt(2))


def test_bias(seq):
    n, h = len(seq), seq.count("H")
    if n == 0:
        return 0, 1.0
    z = (abs(h - n / 2) - 0.5) / (math.sqrt(n) / 2)
    return h, _p_norm(max(z, 0))


def test_runs(seq):
    n1, n2 = seq.count("H"), seq.count("T")
    n = n1 + n2
    if n1 == 0 or n2 == 0 or n < 20:
        return None
    runs = 1 + sum(a != b for a, b in zip(seq, seq[1:]))
    mu = 2 * n1 * n2 / n + 1
    var = (mu - 1) * (mu - 2) / (n - 1)
    return runs, mu, _p_norm((runs - mu) / math.sqrt(var))


def test_lag1(seq):
    a = b = c = d = 0
    for x, y in zip(seq, seq[1:]):
        if x == "H":
            a, b = (a + 1, b) if y == "H" else (a, b + 1)
        else:
            c, d = (c + 1, d) if y == "H" else (c, d + 1)
    n = a + b + c + d
    den = (a + b) * (c + d) * (a + c) * (b + d)
    if den == 0:
        return None
    chi = n * (a * d - b * c) ** 2 / den
    return (a / (a + b), c / (c + d)), math.erfc(math.sqrt(chi / 2))


STRATS = {
    "follow last": lambda h: h[-1],
    "fade last": lambda h: "T" if h[-1] == "H" else "H",
    "majority last10": lambda h: max("HT", key=lambda s: (h[-10:].count(s), s == h[-1])),
    "fade majority last10": lambda h: min("HT", key=lambda s: (h[-10:].count(s), s != h[-1])),
    "overall majority": lambda h: max("HT", key=lambda s: (h.count(s), s == h[-1])),
}


def walk_forward(seq, payout=1.90):
    """Choose a rule on the first 70%, evaluate only on the unseen last 30%."""
    n = len(seq)
    if n < 300:
        return None
    cut = int(n * 0.7)

    def acc(name, lo, hi):
        f, hit = STRATS[name], 0
        start = max(lo, 10)
        if hi <= start:
            return 0.0
        for t in range(start, hi):
            hit += f(seq[:t]) == seq[t]
        return hit / (hi - start)

    best = max(STRATS, key=lambda s: acc(s, 0, cut))
    a = acc(best, cut, n)
    m = n - max(cut, 10)
    lower = a - 1.645 * math.sqrt(0.25 / m) if m > 0 else 0.0
    return best, a, lower, 1 / payout


def analyse(seq, payout=1.90):
    n = len(seq)
    out = [f"Rounds analysed: {n}"]
    if n < 30:
        out.append("Need at least 300 rounds for the walk-forward test; keep logging.")
        return "\n".join(out), None
    h, p_bias = test_bias(seq)
    out.append(f"Heads {h}/{n} ({h/n:.1%}) - bias p={p_bias:.3f}")
    r = test_runs(seq)
    if r:
        out.append(f"Runs {r[0]} (expected {r[1]:.0f}) - streak p={r[2]:.3f}")
    l = test_lag1(seq)
    if l:
        out.append(f"P(H after H)={l[0][0]:.1%}, P(H after T)={l[0][1]:.1%} - p={l[1]:.3f}")
    wf = walk_forward(seq, payout)
    pick = None
    if wf:
        name, a, lower, be = wf
        out.append(f"Best rule on training data: '{name}' -> unseen accuracy {a:.1%} "
                   f"(95% lower bound {lower:.1%}, break-even {be:.2%})")
        if lower > be:
            pick = STRATS[name](seq)
            out.append(f"EDGE FOUND. Next pick: {'HEADS' if pick == 'H' else 'TAILS'} (small flat stakes only)")
    if pick is None:
        out.append(f"NO EXPLOITABLE PATTERN. Fair coin at {payout}x pays "
                   f"{(0.5 * payout - 1):+.1%} per bet on average. "
                   "No reliable prediction was demonstrated.")
    return "\n".join(out), pick


def report():
    col = get_col()
    for src in col.distinct("source"):
        docs = col.find({"source": src}, {"result": 1}).sort([("date", 1), ("msg_id", 1)])
        seq = [d["result"] for d in docs]
        print(f"\n=== source: {src} ===")
        print(analyse(seq)[0])


# --------------------------------------------------------------------- run
async def run(mode, limit=2000):
    from telethon import TelegramClient, events

    api_id = os.getenv("API_ID")
    api_hash = os.getenv("API_HASH")
    chat = os.getenv("CHAT")
    if not api_id or not api_hash or not chat:
        raise RuntimeError("Set API_ID, API_HASH, and CHAT before backfill/listen")

    # Deliberately use a separate session name to avoid sharing the NIKA bot's
    # active Telethon session with this standalone tracker.
    client = TelegramClient(os.getenv("SESSION", "flip_session"), int(api_id), api_hash)
    col = get_col()
    chat = int(chat) if chat.lstrip("-").isdigit() else chat
    await client.start()
    if mode == "backfill":
        n = 0
        async for msg in client.iter_messages(chat, limit=limit):
            n += await handle(col, msg)
        print(f"Imported {n} flip results")
        await client.disconnect()
    else:
        @client.on(events.NewMessage(chats=chat))
        async def _(ev):
            if await handle(col, ev.message):
                print("logged flip", ev.message.id)

        print("Listening for flip results...")
        await client.run_until_disconnected()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "report":
        report()
    elif cmd == "backfill":
        asyncio.run(run("backfill", int(sys.argv[2]) if len(sys.argv) > 2 else 2000))
    elif cmd == "listen":
        asyncio.run(run("listen"))
    else:
        print(__doc__)
