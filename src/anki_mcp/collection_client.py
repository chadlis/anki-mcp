"""A drop-in replacement for `AnkiConnectClient` that needs no running Anki.

It opens the collection itself with Anki's own Python library (`anki` on PyPI)
and keeps it in step with AnkiWeb through the official sync protocol, the same
code the Anki apps run. That is what lets the server be hosted remotely, on a
machine where Anki is not installed.

The tools never know which client they talk to: this class answers the same
AnkiConnect action names (`findNotes`, `addNote`, `modelStyling`, …) with the
same result shapes, by translating each into calls on `anki.collection`.

## Sync model

AnkiWeb is the source of truth. The local collection is a cache, which may live
on an ephemeral disk and be thrown away at any time:

- First use: the cache is empty, so the first sync downloads the whole
  collection (a few seconds at most; ~15 MB, ~0.5 s measured).
- Before a call: a normal sync pulls changes made elsewhere, unless the last
  sync is younger than `sync_max_age` seconds.
- After a write: a normal sync pushes it at once, so the cache holds nothing
  that AnkiWeb lacks and losing the disk loses nothing.
- This client never does a *full upload*: it would overwrite AnkiWeb with this
  cache. When AnkiWeb asks for one, the call fails and says why. Changes that
  force a full sync (deleting a note type) are therefore refused here; do them
  in the Anki app.

Several server instances may run at once (each is just one more AnkiWeb
client). Within one instance, every call runs on a single worker thread, one at
a time.
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import TracebackType
from typing import Any

from .config import Settings
from .errors import AnkiConnectError

# Actions that modify the collection: they are followed by a sync.
WRITE_ACTIONS = frozenset(
    {
        "addNote",
        "addNotes",
        "updateNoteFields",
        "createDeck",
        "addTags",
        "removeTags",
        "suspend",
        "unsuspend",
        "updateModelStyling",
        "updateModelTemplates",
        "answerCards",
        "deleteNotes",
    }
)


class CollectionClient:
    """Serve AnkiConnect actions from a local collection synced with AnkiWeb."""

    def __init__(self, settings: Settings) -> None:
        # No check of ANKIWEB_HKEY here: the server module is imported at build
        # time (entrypoint inspection), possibly without secrets. It is checked
        # on first use, where it becomes a readable tool error.
        self._settings = settings
        self._dir = Path(settings.collection_dir or tempfile.mkdtemp(prefix="anki-mcp-"))
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="anki")
        self._col: Any = None
        self._auth: Any = None
        self._last_sync = 0.0

    @property
    def url(self) -> str:
        """Where the data comes from, for display in tool output."""
        return f"AnkiWeb (local cache in {self._dir})"

    # ── public API, same as AnkiConnectClient ───────────────────────────────

    async def invoke(self, action: str, **params: Any) -> Any:
        """Run one AnkiConnect-style action against the synced collection."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, self._call, action, params)

    async def rpc(self, method: str, **params: Any) -> Any:
        """JSON-RPC methods are AnkiConnect-only; none is available here."""
        raise AnkiConnectError(
            method,
            "not available on the hosted server: it changes the collection schema, "
            "which needs a full upload. Do it in the Anki app.",
        )

    async def aclose(self) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._executor, self._close)
        self._executor.shutdown(wait=False)

    async def __aenter__(self) -> CollectionClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    # ── sync ────────────────────────────────────────────────────────────────

    def _call(self, action: str, params: dict[str, Any]) -> Any:
        handler = getattr(self, f"_a_{action}", None)
        if handler is None:
            raise AnkiConnectError(action, "unsupported action")
        self._open()
        if action != "sync" and time.monotonic() - self._last_sync > self._settings.sync_max_age:
            self._sync()
        result = handler(**params)
        if action in WRITE_ACTIONS:
            try:
                self._sync()
            except Exception:
                # The write exists only in this cache. Drop the cache so the next
                # call starts again from AnkiWeb, and report the failure.
                self._discard()
                raise
        return result

    def _open(self) -> None:
        if self._col is not None:
            return
        if not self._settings.ankiweb_hkey:
            raise AnkiConnectError(
                "config", "ANKIWEB_HKEY is not set; add it to the server's secrets"
            )
        from anki.collection import Collection
        from anki.sync_pb2 import SyncAuth

        self._dir.mkdir(parents=True, exist_ok=True)
        self._col = Collection(str(self._dir / "collection.anki2"))
        self._auth = SyncAuth(hkey=self._settings.ankiweb_hkey)
        if self._settings.ankiweb_endpoint:
            self._auth.endpoint = self._settings.ankiweb_endpoint
        self._last_sync = 0.0

    def _sync(self) -> None:
        from anki.sync_pb2 import SyncCollectionResponse

        required = SyncCollectionResponse.ChangesRequired
        out = self._col.sync_collection(self._auth, sync_media=False)
        if out.new_endpoint:
            self._auth.endpoint = out.new_endpoint
        if out.required in (required.FULL_DOWNLOAD, required.FULL_SYNC):
            # Nothing is pending locally (every write is synced at once), so
            # taking AnkiWeb's copy loses nothing.
            self._col.close_for_full_sync()
            self._col.full_upload_or_download(auth=self._auth, server_usn=None, upload=False)
            self._col.reopen(after_full_sync=True)
        elif out.required == required.FULL_UPLOAD:
            raise AnkiConnectError(
                "sync",
                "AnkiWeb asks this server for a full upload, which would overwrite "
                "AnkiWeb with its cache; refused. Sync from the Anki app.",
            )
        self._last_sync = time.monotonic()

    def _discard(self) -> None:
        self._close()
        for path in self._dir.glob("collection.anki2*"):
            path.unlink(missing_ok=True)

    def _close(self) -> None:
        if self._col is not None:
            self._col.close()
            self._col = None

    # ── helpers ─────────────────────────────────────────────────────────────

    def _model(self, name: str) -> dict[str, Any]:
        model = self._col.models.by_name(name)
        if model is None:
            raise AnkiConnectError("model", f"model was not found: {name}")
        return model

    def _note(self, note_id: int) -> Any:
        from anki.errors import NotFoundError

        try:
            return self._col.get_note(note_id)
        except NotFoundError as exc:
            raise AnkiConnectError("note", f"note was not found: {note_id}") from exc

    def _new_note(self, spec: dict[str, Any]) -> int:
        from anki.notes import NoteFieldsCheckResult

        model = self._model(spec["modelName"])
        deck_id = self._col.decks.id_for_name(spec["deckName"])
        if deck_id is None:
            raise AnkiConnectError("addNote", f"deck was not found: {spec['deckName']}")
        note = self._col.new_note(model)
        for name, value in spec.get("fields", {}).items():
            if name not in note:
                raise AnkiConnectError("addNote", f"model has no field named {name!r}")
            note[name] = value  # verbatim HTML, never escaped
        note.tags = list(spec.get("tags", []))

        state = note.fields_check()
        if state == NoteFieldsCheckResult.EMPTY:
            raise AnkiConnectError("addNote", "cannot create note because it is empty")
        options = spec.get("options", {})
        if state == NoteFieldsCheckResult.DUPLICATE and not options.get("allowDuplicate"):
            raise AnkiConnectError("addNote", "cannot create note because it is a duplicate")
        self._col.add_note(note, deck_id)
        return int(note.id)

    # ── actions (named after AnkiConnect's) ─────────────────────────────────

    def _a_version(self) -> int:
        return 6

    def _a_sync(self) -> None:
        self._sync()

    def _a_multi(self, actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        results = []
        for item in actions:
            handler = getattr(self, f"_a_{item.get('action')}", None)
            try:
                if handler is None:
                    raise AnkiConnectError(str(item.get("action")), "unsupported action")
                results.append({"result": handler(**item.get("params", {})), "error": None})
            except Exception as exc:
                results.append({"result": None, "error": str(exc)})
        return results

    def _a_deckNames(self) -> list[str]:
        return [d.name for d in self._col.decks.all_names_and_ids()]

    def _a_createDeck(self, deck: str) -> int:
        return int(self._col.decks.id(deck))

    def _a_modelNames(self) -> list[str]:
        return [m.name for m in self._col.models.all_names_and_ids()]

    def _a_modelNamesAndIds(self) -> dict[str, int]:
        return {m.name: int(m.id) for m in self._col.models.all_names_and_ids()}

    def _a_modelFieldNames(self, modelName: str) -> list[str]:  # noqa: N803
        return [field["name"] for field in self._model(modelName)["flds"]]

    def _a_modelStyling(self, modelName: str) -> dict[str, str]:  # noqa: N803
        return {"css": self._model(modelName)["css"]}

    def _a_modelTemplates(self, modelName: str) -> dict[str, dict[str, str]]:  # noqa: N803
        return {
            t["name"]: {"Front": t["qfmt"], "Back": t["afmt"]}
            for t in self._model(modelName)["tmpls"]
        }

    def _a_updateModelStyling(self, model: dict[str, Any]) -> None:
        current = self._model(model["name"])
        current["css"] = model["css"]
        self._col.models.update_dict(current)

    def _a_updateModelTemplates(self, model: dict[str, Any]) -> None:
        current = self._model(model["name"])
        by_name = {t["name"]: t for t in current["tmpls"]}
        for card, sides in model["templates"].items():
            if card not in by_name:
                raise AnkiConnectError("updateModelTemplates", f"no card type named {card!r}")
            if "Front" in sides:
                by_name[card]["qfmt"] = sides["Front"]
            if "Back" in sides:
                by_name[card]["afmt"] = sides["Back"]
        self._col.models.update_dict(current)

    def _a_findNotes(self, query: str) -> list[int]:
        return [int(i) for i in self._col.find_notes(query)]

    def _a_findCards(self, query: str) -> list[int]:
        return [int(i) for i in self._col.find_cards(query)]

    def _a_notesInfo(self, notes: list[int]) -> list[dict[str, Any]]:
        from anki.errors import NotFoundError

        infos: list[dict[str, Any]] = []
        for note_id in notes:
            try:
                note = self._col.get_note(note_id)
            except NotFoundError:
                infos.append({})  # same as AnkiConnect for an unknown id
                continue
            infos.append(
                {
                    "noteId": int(note.id),
                    "modelName": note.note_type()["name"],
                    "tags": list(note.tags),
                    "fields": {
                        name: {"value": value, "order": order}
                        for order, (name, value) in enumerate(note.items())
                    },
                    "cards": [int(c) for c in note.card_ids()],
                    "mod": int(note.mod),
                }
            )
        return infos

    def _a_addNote(self, note: dict[str, Any]) -> int:
        return self._new_note(note)

    def _a_addNotes(self, notes: list[dict[str, Any]]) -> list[int | None]:
        ids: list[int | None] = []
        for spec in notes:
            try:
                ids.append(self._new_note(spec))
            except Exception:
                ids.append(None)  # same as AnkiConnect: the batch goes on
        return ids

    def _a_updateNoteFields(self, note: dict[str, Any]) -> None:
        target = self._note(int(note["id"]))
        for name, value in note["fields"].items():
            if name not in target:
                raise AnkiConnectError("updateNoteFields", f"model has no field named {name!r}")
            target[name] = value
        self._col.update_note(target)

    def _a_addTags(self, notes: list[int], tags: str) -> None:
        self._col.tags.bulk_add(notes, tags)

    def _a_removeTags(self, notes: list[int], tags: str) -> None:
        self._col.tags.bulk_remove(notes, tags)

    def _a_suspend(self, cards: list[int]) -> bool:
        self._col.sched.suspend_cards(cards)
        return True

    def _a_unsuspend(self, cards: list[int]) -> bool:
        self._col.sched.unsuspend_cards(cards)
        return True

    def _a_cardsInfo(self, cards: list[int]) -> list[dict[str, Any]]:
        from anki.errors import NotFoundError

        today = self._col.sched.today
        infos: list[dict[str, Any]] = []
        for card_id in cards:
            try:
                card = self._col.get_card(card_id)
            except NotFoundError:
                infos.append({})
                continue
            note = card.note()
            info: dict[str, Any] = {
                "cardId": int(card.id),
                "note": int(card.nid),
                "deckName": self._col.decks.name(card.current_deck_id()),
                "modelName": note.note_type()["name"],
                "sortField": note.fields[note.note_type()["sortf"]],
                "type": card.type,
                "queue": card.queue,
                "due": card.due,
                "interval": card.ivl,
                "factor": card.factor,
                "reps": card.reps,
                "lapses": card.lapses,
                "leech": "leech" in [t.lower() for t in note.tags],
                "mod": card.mod,
            }
            if card.queue in (2, 3):  # due is a day number
                info["dueInDays"] = card.due - today
            infos.append(info)
        return infos

    def _a_answerCards(self, answers: list[dict[str, int]]) -> list[bool]:
        from anki.errors import NotFoundError
        from anki.scheduler.v3 import CardAnswer

        ratings = {1: CardAnswer.AGAIN, 2: CardAnswer.HARD, 3: CardAnswer.GOOD, 4: CardAnswer.EASY}
        results: list[bool] = []
        for answer in answers:
            try:
                card = self._col.get_card(int(answer["cardId"]))
            except NotFoundError:
                results.append(False)
                continue
            if card.queue < 0 or int(answer["ease"]) not in ratings:
                results.append(False)  # suspended or buried: Anki would not show it
                continue
            card.start_timer()
            states = self._col._backend.get_scheduling_states(card.id)
            self._col.sched.answer_card(
                self._col.sched.build_answer(
                    card=card, states=states, rating=ratings[int(answer["ease"])]
                )
            )
            results.append(True)
        return results

    def _a_deleteNotes(self, notes: list[int]) -> None:
        self._col.remove_notes(notes)
