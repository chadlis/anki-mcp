"""Review tools: inspect scheduling state, record answers, delete notes.

Scheduling lives on **cards**, not notes: each card has its own interval,
lapses and due date. `anki_cards_info` therefore takes a search query and
reports per card.

`anki_answer_cards` writes into the spaced-repetition history that FSRS learns
from. Its docstring states when it should and should not be used; read it.
"""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from ..client import AnkiConnectClient
from ..errors import handle_api_error
from ..formatting import ResponseFormat, bullet_list, heading, to_json, truncate
from ._common import DESTRUCTIVE, READ_ONLY

QUEUES = {
    -3: "buried (manually)",
    -2: "buried (sibling)",
    -1: "suspended",
    0: "new",
    1: "learning",
    2: "review",
    3: "relearning",
    4: "preview",
}
EASES = {1: "Again", 2: "Hard", 3: "Good", 4: "Easy"}


def _describe(card: dict[str, Any]) -> str:
    queue = QUEUES.get(card.get("queue"), str(card.get("queue")))
    parts = [f"card {card.get('cardId')} (note {card.get('note')})", queue]
    if card.get("interval"):
        parts.append(f"interval {card['interval']} d")
    if "dueInDays" in card:
        days = card["dueInDays"]
        if days == 0:
            parts.append("due today")
        else:
            parts.append(f"due in {days} d" if days > 0 else f"{-days} d overdue")
    parts.append(f"reps {card.get('reps', 0)}, lapses {card.get('lapses', 0)}")
    if card.get("leech"):
        parts.append("LEECH")
    head = " · ".join(parts)
    deck = card.get("deckName", "")
    question = truncate(card.get("sortField") or card.get("question", ""), 90)
    return f"{head}\n  {deck} — {question}"


def register(mcp: FastMCP, client: AnkiConnectClient) -> None:
    """Register the review tools on `mcp`, closing over `client`."""

    @mcp.tool(annotations=READ_ONLY)
    async def anki_cards_info(
        query: str,
        limit: int = 100,
        response_format: ResponseFormat = ResponseFormat.MARKDOWN,
    ) -> str:
        """Scheduling state of the cards matching a search: queue (new, review,
        suspended…), interval, due date, reps, lapses, leech.

        Use it to choose what to review orally, e.g.:

            deck:"1. swe::03 deep learning" is:due      due now
            deck:"1. swe" prop:lapses>=3                 often failed
            tag:leech                                    leeches
            deck:"1. swe" rated:7:1                      failed in the last 7 days

        Args:
            query: Anki search expression (cards, not notes).
            limit: Maximum number of cards returned (default 100).
        """
        try:
            card_ids = await client.invoke("findCards", query=query)
            infos = await client.invoke("cardsInfo", cards=card_ids[:limit]) if card_ids else []
        except Exception as exc:
            return handle_api_error(exc)

        if response_format == ResponseFormat.JSON:
            return to_json({"query": query, "total": len(card_ids), "cards": infos})
        if not infos:
            return f"No cards match `{query}`."
        more = f" (showing {len(infos)} of {len(card_ids)})" if len(card_ids) > len(infos) else ""
        body = "\n".join(f"- {_describe(card)}" for card in infos)
        return f"{heading('Cards', len(card_ids))}{more}\n\nQuery: `{query}`\n\n{body}"

    @mcp.tool(annotations=DESTRUCTIVE)
    async def anki_answer_cards(answers: list[dict[str, int]]) -> str:
        """Record review answers in Anki, as if the user had pressed the button.

        **This writes into the history FSRS learns from. Use it sparingly.**
        Only record an answer the USER gave, in a setting comparable to an Anki
        review (the card's own question, no hint). After an oral review with
        reformulations or hints, record at most a clear failure ("Again", 1),
        and only once the user has confirmed it. Never record a pass the user
        did not grade themselves.

        Args:
            answers: One entry per card: `{"card_id": 123, "ease": 1}`, with
                ease 1 = Again, 2 = Hard, 3 = Good, 4 = Easy. Card ids come from
                `anki_cards_info`. Suspended or buried cards are refused.
        """
        bad = [a for a in answers if a.get("ease") not in EASES or not a.get("card_id")]
        if not answers or bad:
            return f"Error: each answer needs card_id and ease 1–4; invalid: {bad or 'empty list'}."
        payload = [{"cardId": int(a["card_id"]), "ease": int(a["ease"])} for a in answers]
        try:
            results = await client.invoke("answerCards", answers=payload)
        except Exception as exc:
            return handle_api_error(exc)

        pairs = list(zip(payload, results, strict=False))
        done = [f"card {a['cardId']}: {EASES[a['ease']]}" for a, ok in pairs if ok]
        refused = [f"card {a['cardId']}" for a, ok in pairs if not ok]
        out = bullet_list("Answers recorded", done)
        if refused:
            out += "\n\n" + bullet_list("Refused (unknown, suspended or buried)", refused)
        return out

    @mcp.tool(annotations=DESTRUCTIVE)
    async def anki_delete_notes(note_ids: list[int], confirm: bool = False) -> str:
        """Delete notes and all their cards and review history. Cannot be undone
        here (restore a backup to recover).

        Without `confirm=True` this is a dry run: it shows what would be
        deleted and changes nothing. Confirm with the user before deleting.

        Args:
            note_ids: Note ids, from `anki_find_notes`.
            confirm: Set to True to actually delete.
        """
        if not note_ids:
            return "Error: no note ids given."
        try:
            infos = await client.invoke("notesInfo", notes=note_ids)
        except Exception as exc:
            return handle_api_error(exc)

        found = [info for info in infos if info]
        missing = [nid for nid, info in zip(note_ids, infos, strict=False) if not info]
        lines = []
        for info in found:
            first = next(iter((info.get("fields") or {}).values()), {}).get("value", "")
            lines.append(f"{info['noteId']} — {info.get('modelName')} — {truncate(first, 80)}")

        if not confirm:
            out = bullet_list("Would delete (dry run, nothing changed)", lines)
            if missing:
                out += "\n\n" + bullet_list("Unknown note ids", [str(m) for m in missing])
            return out + ("\n\nCall again with `confirm=True` to delete." if found else "")

        try:
            await client.invoke("deleteNotes", notes=[info["noteId"] for info in found])
        except Exception as exc:
            return handle_api_error(exc)
        return bullet_list("Deleted", lines)

