"""Bounded, server-owned conversation context that survives browser reconnects and server restarts.

A conversation is a 32-hex ID that the dashboard keeps and sends with each turn (a hands-free wake
session uses its own session ID). The server records each agent turn; the router receives only the
last few (agent.CONTEXT_TURNS). A turn interrupted by barge-in keeps the user's question but drops the
reply, as in ME3's history. Old turns and idle conversations expire.
"""

from datetime import UTC, datetime, timedelta
import re
import sqlite3
from threading import Lock
from time import time

KEEP_TURNS = 12  # per conversation; the router sees fewer
MAX_CONVERSATIONS = 500
TTL_S = 24 * 3600
SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_turns (
  conversation_id TEXT NOT NULL, request_id TEXT NOT NULL, at REAL NOT NULL, question TEXT NOT NULL,
  answer TEXT NOT NULL, status TEXT NOT NULL, route TEXT, PRIMARY KEY (conversation_id, request_id));
CREATE INDEX IF NOT EXISTS conversation_turns_by_time ON conversation_turns (conversation_id, at);
CREATE TABLE IF NOT EXISTS provider_spend (
  day TEXT PRIMARY KEY, turns INTEGER NOT NULL, cost_usd REAL NOT NULL, search_credits REAL NOT NULL);
"""
SPEND_DAYS = 60


def valid(conversation_id):
    return isinstance(conversation_id, str) and re.fullmatch(r"[0-9a-f]{32}", conversation_id) is not None


class Conversations:
    """SQLite-backed when given a path (the jobs database on the Pi), otherwise process memory."""

    def __init__(self, path=None):
        self.db = sqlite3.connect(path or ":memory:", timeout=5, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = Lock()
        with self.lock, self.db:
            if path:
                self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def history(self, conversation_id, limit=KEEP_TURNS):
        if not valid(conversation_id):
            return []
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM (SELECT * FROM conversation_turns WHERE conversation_id=? AND at>? "
                "ORDER BY at DESC LIMIT ?) ORDER BY at", (conversation_id, time() - TTL_S, limit)).fetchall()
        return [{"user": row["question"], "swift": row["answer"], "status": row["status"], "route": row["route"],
                 "request_id": row["request_id"], "at": row["at"]} for row in rows]

    def record(self, conversation_id, request_id, question, result):
        if not (valid(conversation_id) and question.strip()):
            return
        answer = (result.get("answer") or "") if result.get("status") == "answered" else ""
        self.write(conversation_id, request_id, question.strip(), answer, result.get("status") or "error",
                   result.get("route"))
        self.spent(result.get("cost_usd"), result.get("search_credits"))

    def spent(self, cost_usd, search_credits):
        """Add one turn's provider spend to today's UTC total (daily totals kept SPEND_DAYS days)."""
        cost = float(cost_usd) if isinstance(cost_usd, (int, float)) else 0.0
        credits = float(search_credits) if isinstance(search_credits, (int, float)) else 0.0
        today = datetime.now(UTC).date()
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO provider_spend VALUES (?,1,?,?) ON CONFLICT (day) DO UPDATE SET turns=turns+1, "
                "cost_usd=cost_usd+excluded.cost_usd, search_credits=search_credits+excluded.search_credits",
                (today.isoformat(), cost, credits))
            self.db.execute("DELETE FROM provider_spend WHERE day<?",
                            ((today - timedelta(days=SPEND_DAYS)).isoformat(),))

    def spend(self, days=7):
        """Turns, OpenRouter dollars and Tavily credits today and over the last `days` UTC days."""
        today = datetime.now(UTC).date()
        with self.lock:
            rows = self.db.execute("SELECT * FROM provider_spend WHERE day>=?",
                                   ((today - timedelta(days=days - 1)).isoformat(),)).fetchall()

        def total(selected):
            return {"turns": sum(r["turns"] for r in selected),
                    "cost_usd": round(sum(r["cost_usd"] for r in selected), 4),
                    "search_credits": sum(r["search_credits"] for r in selected)}
        return {"today": total([r for r in rows if r["day"] == today.isoformat()]), f"last_{days}_days": total(rows)}

    def interrupted(self, conversation_id, request_id, question):
        """Barge-in: the question stays follow-up context and the unheard reply is dropped."""
        if valid(conversation_id) and question and question.strip():
            self.write(conversation_id, request_id, question.strip(), "", "interrupted", None, keep_route=True)

    def write(self, conversation_id, request_id, question, answer, status, route, keep_route=False):
        now = time()
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO conversation_turns VALUES (?,?,?,?,?,?,?) ON CONFLICT (conversation_id, request_id) "
                "DO UPDATE SET question=excluded.question, answer=excluded.answer, status=excluded.status, route="
                + ("conversation_turns.route" if keep_route else "excluded.route"),
                (conversation_id, request_id, now, question, answer, status, route))
            self.db.execute(
                "DELETE FROM conversation_turns WHERE conversation_id=? AND request_id NOT IN (SELECT request_id "
                "FROM conversation_turns WHERE conversation_id=? ORDER BY at DESC LIMIT ?)",
                (conversation_id, conversation_id, KEEP_TURNS))
            self.db.execute("DELETE FROM conversation_turns WHERE at<?", (now - TTL_S,))
            self.db.execute(
                "DELETE FROM conversation_turns WHERE conversation_id NOT IN (SELECT conversation_id FROM "
                "conversation_turns GROUP BY conversation_id ORDER BY max(at) DESC LIMIT ?)", (MAX_CONVERSATIONS,))

    def clear(self, conversation_id):
        if valid(conversation_id):
            with self.lock, self.db:
                self.db.execute("DELETE FROM conversation_turns WHERE conversation_id=?", (conversation_id,))

    def stats(self):
        with self.lock:
            row = self.db.execute("SELECT count(DISTINCT conversation_id) AS c, count(*) AS t FROM conversation_turns "
                                  "WHERE at>?", (time() - TTL_S,)).fetchone()
        return {"conversations": row["c"], "turns": row["t"], "keep_turns": KEEP_TURNS, "ttl_s": TTL_S}
