"""CollectionClient against a real, local Anki collection. No network: the
AnkiWeb sync is replaced by a counter."""

from __future__ import annotations

from pathlib import Path

import pytest

from anki_mcp.collection_client import CollectionClient
from anki_mcp.config import Settings
from anki_mcp.errors import AnkiConnectError

HTML = '{{c1::threads}} <b>I/O</b> <span class="hljs-keyword">def</span> &lt;x&gt;'


@pytest.fixture
def client(tmp_path: Path, monkeypatch):
    settings = Settings(backend="collection", ankiweb_hkey="test", collection_dir=str(tmp_path))
    c = CollectionClient(settings)
    c.syncs = 0

    def fake_sync() -> None:
        c.syncs += 1
        c._last_sync = 1e18  # never stale: only post-write syncs are counted

    monkeypatch.setattr(c, "_sync", fake_sync)
    yield c
    c._close()


def basic(front: str, deck: str = "Default", **options) -> dict:
    return {
        "deckName": deck,
        "modelName": "Basic",
        "fields": {"Front": front, "Back": "a"},
        "tags": ["t::x"],
        "options": options,
    }


async def test_first_call_pulls_then_writes_push(client) -> None:
    await client.invoke("deckNames")
    assert client.syncs == 1  # empty cache: pull from AnkiWeb first


async def test_add_note_keeps_html_verbatim_and_syncs(client) -> None:
    await client.invoke("deckNames")
    before = client.syncs
    note_id = await client.invoke("addNote", note=basic(HTML))

    [info] = await client.invoke("notesInfo", notes=[note_id])
    assert info["fields"]["Front"]["value"] == HTML
    assert info["modelName"] == "Basic" and info["tags"] == ["t::x"]
    assert client.syncs == before + 1  # the write, pushed at once; the read did not sync


async def test_duplicates_refused_unless_allowed(client) -> None:
    await client.invoke("addNote", note=basic("q"))
    with pytest.raises(AnkiConnectError, match="duplicate"):
        await client.invoke("addNote", note=basic("q"))
    assert await client.invoke("addNote", note=basic("q", allowDuplicate=True))


async def test_add_notes_returns_none_for_rejected(client) -> None:
    ids = await client.invoke("addNotes", notes=[basic("a"), basic("a"), basic("b", deck="Nope")])
    assert ids[0] and ids[1] is None and ids[2] is None


async def test_unknown_note_and_model(client) -> None:
    assert await client.invoke("notesInfo", notes=[1]) == [{}]
    with pytest.raises(AnkiConnectError, match="model was not found"):
        await client.invoke("modelStyling", modelName="Nope")


async def test_search_tags_suspend_update(client) -> None:
    await client.invoke("createDeck", deck="A::B")
    note_id = await client.invoke("addNote", note=basic("q", deck="A::B"))
    assert await client.invoke("findNotes", query='deck:"A::B"') == [note_id]

    await client.invoke("addTags", notes=[note_id], tags="new other")
    await client.invoke("removeTags", notes=[note_id], tags="other")
    await client.invoke("updateNoteFields", note={"id": note_id, "fields": {"Back": "<i>b</i>"}})
    [info] = await client.invoke("notesInfo", notes=[note_id])
    assert sorted(info["tags"]) == ["new", "t::x"] and info["fields"]["Back"]["value"] == "<i>b</i>"

    cards = await client.invoke("findCards", query=f"nid:{note_id}")
    await client.invoke("suspend", cards=cards)
    assert await client.invoke("findCards", query="is:suspended") == cards


async def test_model_design_roundtrip(client) -> None:
    await client.invoke("updateModelStyling", model={"name": "Basic", "css": ".card{}"})
    assert (await client.invoke("modelStyling", modelName="Basic"))["css"] == ".card{}"
    await client.invoke(
        "updateModelTemplates", model={"name": "Basic", "templates": {"Card 1": {"Back": "B"}}}
    )
    tmpl = (await client.invoke("modelTemplates", modelName="Basic"))["Card 1"]
    assert tmpl["Back"] == "B" and "{{Front}}" in tmpl["Front"]


async def test_multi_and_counts_by_model_id(client) -> None:
    await client.invoke("addNote", note=basic("q"))
    ids = await client.invoke("modelNamesAndIds")
    res = await client.invoke(
        "multi", actions=[{"action": "findNotes", "params": {"query": f"mid:{ids['Basic']}"}}]
    )
    assert len(res[0]["result"]) == 1 and res[0]["error"] is None


async def test_failed_post_write_sync_drops_the_cache(client, monkeypatch) -> None:
    def broken() -> None:
        raise AnkiConnectError("sync", "network down")

    client._open()
    client._last_sync = 1e18
    monkeypatch.setattr(client, "_sync", broken)
    with pytest.raises(AnkiConnectError, match="network down"):
        await client.invoke("addNote", note=basic("q"))
    assert client._col is None
    assert not list(Path(client._dir).glob("collection.anki2"))


async def test_schema_changes_are_refused(client) -> None:
    with pytest.raises(AnkiConnectError, match="full upload"):
        await client.rpc("noteTypes.deleteUnused", noteTypes=[{"name": "X"}])


async def test_missing_key_is_a_call_error_not_an_import_error(tmp_path) -> None:
    c = CollectionClient(Settings(backend="collection", collection_dir=str(tmp_path)))
    with pytest.raises(AnkiConnectError, match="ANKIWEB_HKEY"):
        await c.invoke("deckNames")


async def test_cards_info_answer_and_delete(client) -> None:
    note_id = await client.invoke("addNote", note=basic("q"))
    [card_id] = await client.invoke("findCards", query=f"nid:{note_id}")

    [info] = await client.invoke("cardsInfo", cards=[card_id])
    assert info["queue"] == 0 and info["reps"] == 0 and info["sortField"] == "q"

    before = client.syncs
    assert await client.invoke("answerCards", answers=[{"cardId": card_id, "ease": 1}]) == [True]
    assert client.syncs == before + 1  # an answer is a write: pushed at once
    [info] = await client.invoke("cardsInfo", cards=[card_id])
    assert info["reps"] == 1 and info["queue"] in (1, 3)

    await client.invoke("suspend", cards=[card_id])
    assert await client.invoke("answerCards", answers=[{"cardId": card_id, "ease": 3}]) == [False]

    await client.invoke("deleteNotes", notes=[note_id])
    assert await client.invoke("notesInfo", notes=[note_id]) == [{}]
