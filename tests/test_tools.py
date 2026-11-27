"""Tests driving each tool the way an MCP client would."""

from __future__ import annotations

import json

import httpx
from fastmcp import FastMCP

from conftest import call_tool

# A field value exercising everything real cards use: cloze, inline markup, and
# a highlight.js-styled code block with quotes and angle brackets.
RICH_HTML = (
    'The GIL is released during <b>I/O</b>, so {{c1::threads}} still help.'
    '<pre><code><span class="hljs-keyword">async def</span> '
    '<span class="hljs-title">main</span>() -&gt; <i>None</i>: ...</code></pre>'
)


async def test_check_connection_reports_version(mcp: FastMCP, anki) -> None:
    anki.reply(6)

    output = await call_tool(mcp, "anki_check_connection")

    assert "API version 6" in output
    assert anki.sent_body()["action"] == "version"


async def test_check_connection_explains_closed_anki(mcp: FastMCP, anki) -> None:
    """A transport failure must come back as friendly text, not an exception."""
    anki.raises(httpx.ConnectError("Connection refused"))

    output = await call_tool(mcp, "anki_check_connection")

    assert output.startswith("Error:")
    assert "Anki is probably not running" in output


async def test_list_decks_markdown(mcp: FastMCP, anki) -> None:
    anki.reply(["Python::Asyncio", "Default"])

    output = await call_tool(mcp, "anki_list_decks")

    assert "## Decks (2)" in output
    assert "- Default" in output


async def test_list_decks_json(mcp: FastMCP, anki) -> None:
    anki.reply(["Default"])

    output = await call_tool(mcp, "anki_list_decks", response_format="json")

    assert json.loads(output) == ["Default"]


async def test_create_deck_sends_deck_param(mcp: FastMCP, anki) -> None:
    anki.reply(1600000000000)

    output = await call_tool(mcp, "anki_create_deck", deck="Python::Asyncio")

    assert anki.sent_body() == {
        "action": "createDeck",
        "version": 6,
        "params": {"deck": "Python::Asyncio"},
    }
    assert "1600000000000" in output


async def test_get_model_fields_preserves_order(mcp: FastMCP, anki) -> None:
    """Field order is meaningful — the first field drives duplicate detection."""
    anki.reply(["Text", "Back Extra"])

    output = await call_tool(mcp, "anki_get_model_fields", model_name="Cloze")

    assert anki.sent_body()["params"] == {"modelName": "Cloze"}
    assert output.index("Text") < output.index("Back Extra")


async def test_add_note_sends_html_unescaped(mcp: FastMCP, anki) -> None:
    """The whole point of this server: field HTML reaches Anki byte for byte."""
    anki.reply(1700000000000)

    await call_tool(
        mcp,
        "anki_add_note",
        deck_name="Python",
        model_name="Cloze",
        fields={"Text": RICH_HTML},
        tags=["python::asyncio"],
    )

    note = anki.sent_body()["params"]["note"]
    assert note["fields"]["Text"] == RICH_HTML
    assert note["deckName"] == "Python"
    assert note["modelName"] == "Cloze"
    assert note["tags"] == ["python::asyncio"]
    assert note["options"]["allowDuplicate"] is False


async def test_add_note_duplicate_error_is_friendly(mcp: FastMCP, anki) -> None:
    anki.fail("cannot create note because it is a duplicate")

    output = await call_tool(
        mcp,
        "anki_add_note",
        deck_name="Python",
        model_name="Basic",
        fields={"Front": "x", "Back": "y"},
    )

    assert output.startswith("Error:")
    assert "duplicate" in output


async def test_add_note_allow_duplicate_flag(mcp: FastMCP, anki) -> None:
    anki.reply(1700000000001)

    await call_tool(
        mcp,
        "anki_add_note",
        deck_name="Python",
        model_name="Basic",
        fields={"Front": "x"},
        allow_duplicate=True,
    )

    assert anki.sent_body()["params"]["note"]["options"]["allowDuplicate"] is True


async def test_add_notes_counts_null_ids_as_skipped(mcp: FastMCP, anki) -> None:
    """A null id means Anki refused that one note; the batch still succeeds."""
    anki.reply([1, None, 3])

    output = await call_tool(
        mcp,
        "anki_add_notes",
        deck_name="Python",
        model_name="Basic",
        notes=[
            {"fields": {"Front": "a"}},
            {"fields": {"Front": "b"}},
            {"fields": {"Front": "c"}},
        ],
    )

    assert "Added 2 of 3 notes" in output
    assert "index 1" in output
    assert "duplicates" in output


async def test_add_notes_applies_default_and_per_note_tags(mcp: FastMCP, anki) -> None:
    anki.reply([1, 2])

    await call_tool(
        mcp,
        "anki_add_notes",
        deck_name="Python",
        model_name="Basic",
        notes=[
            {"fields": {"Front": "a"}},
            {"fields": {"Front": "b"}, "tags": ["own"]},
        ],
        tags=["shared"],
    )

    sent = anki.sent_body()["params"]["notes"]
    assert sent[0]["tags"] == ["shared"]
    assert sent[1]["tags"] == ["own"]


async def test_find_notes_passes_query_through(mcp: FastMCP, anki) -> None:
    anki.reply([1700000000000, 1700000000001])

    output = await call_tool(mcp, "anki_find_notes", query="deck:Python tag:asyncio")

    assert anki.sent_body()["params"] == {"query": "deck:Python tag:asyncio"}
    assert "## Matching notes (2)" in output


async def test_find_notes_empty_result(mcp: FastMCP, anki) -> None:
    anki.reply([])

    output = await call_tool(mcp, "anki_find_notes", query="deck:Nope")

    assert "No notes match" in output


async def test_get_notes_info_truncates_markdown_but_not_json(mcp: FastMCP, anki) -> None:
    info = [
        {
            "noteId": 1700000000000,
            "modelName": "Cloze",
            "tags": ["python"],
            "cards": [1, 2],
            "fields": {"Text": {"value": RICH_HTML, "order": 0}},
        }
    ]
    anki.reply(info)

    markdown = await call_tool(mcp, "anki_get_notes_info", notes=[1700000000000])
    assert "Note 1700000000000" in markdown
    assert "**Model**: Cloze" in markdown
    assert markdown.rstrip().endswith("…")  # long HTML is clipped for display

    anki.reply(info)
    as_json = await call_tool(
        mcp, "anki_get_notes_info", notes=[1700000000000], response_format="json"
    )
    # JSON output must carry the untouched HTML, so it can be round-tripped.
    assert json.loads(as_json)[0]["fields"]["Text"]["value"] == RICH_HTML


async def test_get_notes_info_handles_missing_note(mcp: FastMCP, anki) -> None:
    """AnkiConnect returns an empty entry for an id that no longer exists."""
    anki.reply([{}])

    output = await call_tool(mcp, "anki_get_notes_info", notes=[42])

    assert "missing note" in output


async def test_update_note_fields_wraps_note_envelope(mcp: FastMCP, anki) -> None:
    """AnkiConnect wants {"note": {"id", "fields"}}, not flat arguments."""
    anki.reply(None)

    output = await call_tool(
        mcp,
        "anki_update_note_fields",
        note_id=1700000000000,
        fields={"Text": RICH_HTML},
    )

    assert anki.sent_body() == {
        "action": "updateNoteFields",
        "version": 6,
        "params": {"note": {"id": 1700000000000, "fields": {"Text": RICH_HTML}}},
    }
    # The silent-failure caveat has to reach the caller, since Anki reports none.
    assert "Browse window" in output


async def test_sync_reports_success(mcp: FastMCP, anki) -> None:
    anki.reply(None)

    output = await call_tool(mcp, "anki_sync")

    assert anki.sent_body()["action"] == "sync"
    assert "triggered successfully" in output


async def test_all_expected_tools_are_registered(mcp: FastMCP) -> None:
    tools = await mcp.list_tools()

    assert {tool.name for tool in tools} == {
        "anki_check_connection",
        "anki_sync",
        "anki_list_decks",
        "anki_create_deck",
        "anki_list_models",
        "anki_get_model_fields",
        "anki_get_model_styling",
        "anki_get_model_templates",
        "anki_update_model_styling",
        "anki_update_model_templates",
        "anki_model_usage",
        "anki_delete_empty_models",
        "anki_add_note",
        "anki_add_notes",
        "anki_find_notes",
        "anki_get_notes_info",
        "anki_update_note_fields",
        "anki_add_tags",
        "anki_remove_tags",
        "anki_suspend",
        "anki_cards_info",
        "anki_answer_cards",
        "anki_delete_notes",
    }


# ── note type design: styling and templates ─────────────────────────────

TEMPLATES = {
    "Card 1": {
        "Front": "<!-- highlighter BEGIN -->x<!-- END -->{{Front}}",
        "Back": "{{FrontSide}}<hr id=answer>{{Back}}<div>{{Extra}}</div>",
    }
}


async def test_get_model_styling_returns_css(mcp: FastMCP, anki) -> None:
    anki.reply({"css": ".card { background: #fff; }"})

    output = await call_tool(mcp, "anki_get_model_styling", model_name="Basic (extra)")

    assert anki.sent_body() == {
        "action": "modelStyling",
        "version": 6,
        "params": {"modelName": "Basic (extra)"},
    }
    assert ".card { background: #fff; }" in output


async def test_get_model_templates_lists_both_sides(mcp: FastMCP, anki) -> None:
    anki.reply(TEMPLATES)

    output = await call_tool(mcp, "anki_get_model_templates", model_name="Basic (extra)")

    assert anki.sent_body()["action"] == "modelTemplates"
    assert "Card 1 — Front" in output and "Card 1 — Back" in output
    assert "{{FrontSide}}" in output


async def test_update_model_styling_sends_css_verbatim_and_returns_previous(
    mcp: FastMCP, anki
) -> None:
    anki.reply({"css": ".card { background: #000; }"})
    new_css = '.card { background: #fff; }\n.tags::before { content: "#"; }'

    output = await call_tool(
        mcp, "anki_update_model_styling", model_name="Basic (extra)", css=new_css
    )

    actions = [json.loads(call.request.content)["action"] for call in anki.route.calls]
    assert actions == ["modelStyling", "updateModelStyling"]
    assert anki.sent_body()["params"] == {"model": {"name": "Basic (extra)", "css": new_css}}
    assert ".card { background: #000; }" in output  # previous CSS kept for rollback


async def test_update_model_templates_sends_only_given_sides(mcp: FastMCP, anki) -> None:
    anki.reply(TEMPLATES)
    new_back = "{{FrontSide}}<hr id=answer>{{Back}}<div class=tags>{{Tags}}</div>"

    output = await call_tool(
        mcp,
        "anki_update_model_templates",
        model_name="Basic (extra)",
        templates={"Card 1": {"Back": new_back}},
    )

    assert anki.sent_body() == {
        "action": "updateModelTemplates",
        "version": 6,
        "params": {
            "model": {"name": "Basic (extra)", "templates": {"Card 1": {"Back": new_back}}}
        },
    }
    assert "highlighter BEGIN" in output  # previous templates kept for rollback


async def test_update_model_templates_rejects_unknown_card(mcp: FastMCP, anki) -> None:
    anki.reply(TEMPLATES)

    output = await call_tool(
        mcp,
        "anki_update_model_templates",
        model_name="Basic (extra)",
        templates={"Card 2": {"Front": "x"}},
    )

    assert output.startswith("Error:")
    assert "Card 2" in output
    assert anki.sent_body()["action"] == "modelTemplates"  # nothing was written


async def test_update_model_templates_rejects_unknown_side(mcp: FastMCP, anki) -> None:
    anki.reply(TEMPLATES)

    output = await call_tool(
        mcp,
        "anki_update_model_templates",
        model_name="Basic (extra)",
        templates={"Card 1": {"Styling": "x"}},
    )

    assert output.startswith("Error:")
    assert not anki.route.called  # rejected before any request


# ── note type cleanup ───────────────────────────────────────────────────

IDS = {"Basic (extra)": 1, "Cloze": 2, "Basic+++": 3}
MULTI = [
    {"result": [10, 11, 12], "error": None},
    {"result": [20], "error": None},
    {"result": [], "error": None},
]


def reply_by_action(anki, rpc_result=None) -> None:
    """Answer legacy calls by action name and JSON-RPC calls with `rpc_result`."""

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "jsonrpc" in body:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": rpc_result})
        result = {"modelNamesAndIds": IDS, "multi": MULTI}[body["action"]]
        return httpx.Response(200, json={"result": result, "error": None})

    anki.route.mock(side_effect=respond)


def sent(anki) -> list[dict]:
    return [json.loads(call.request.content) for call in anki.route.calls]


async def test_model_usage_counts_by_model_id(mcp: FastMCP, anki) -> None:
    reply_by_action(anki)

    output = await call_tool(mcp, "anki_model_usage")

    multi = next(b for b in sent(anki) if b.get("action") == "multi")
    queries = [a["params"]["query"] for a in multi["params"]["actions"]]
    assert queries == ["mid:1", "mid:2", "mid:3"]  # never note:<name> (wildcards)
    assert output.index("Basic (extra) — 3") < output.index("Cloze — 1")
    assert "## Empty note types (1)" in output and "- Basic+++" in output


async def test_delete_empty_models_dry_run_changes_nothing(mcp: FastMCP, anki) -> None:
    reply_by_action(anki)

    output = await call_tool(
        mcp, "anki_delete_empty_models", model_names=["Basic+++", "Cloze", "Nope"]
    )

    assert not any("jsonrpc" in b for b in sent(anki))
    assert "Would delete" in output and "- Basic+++" in output
    assert "Cloze (1 notes)" in output and "- Nope" in output


async def test_delete_empty_models_confirm_uses_json_rpc(mcp: FastMCP, anki) -> None:
    reply_by_action(anki, rpc_result={"items": [{"index": 0, "result": {"changed": True}}]})

    output = await call_tool(
        mcp, "anki_delete_empty_models", model_names=["Basic+++", "Cloze"], confirm=True
    )

    call = anki.route.calls.last.request
    assert call.url.path == "/api/v1"
    assert json.loads(call.content)["method"] == "noteTypes.deleteUnused"
    assert json.loads(call.content)["params"] == {"noteTypes": [{"name": "Basic+++"}]}
    assert "## Deleted (1)" in output and "full sync" in output


async def test_delete_empty_models_reports_rpc_item_error(mcp: FastMCP, anki) -> None:
    rpc = {"items": [{"index": 0, "error": {"code": -1, "message": "Note type is in use."}}]}
    reply_by_action(anki, rpc_result=rpc)

    output = await call_tool(
        mcp, "anki_delete_empty_models", model_names=["Basic+++"], confirm=True
    )

    assert "## Deleted (0)" in output and "Basic+++: Note type is in use." in output


# ── review tools ────────────────────────────────────────────────────────


async def test_answer_cards_validates_before_calling_anki(mcp: FastMCP, anki) -> None:
    anki.reply([True])

    output = await call_tool(mcp, "anki_answer_cards", answers=[{"card_id": 1, "ease": 5}])

    assert output.startswith("Error") and not anki.route.called


async def test_answer_cards_sends_camelcase_answers(mcp: FastMCP, anki) -> None:
    anki.reply([True, False])

    output = await call_tool(
        mcp, "anki_answer_cards", answers=[{"card_id": 1, "ease": 1}, {"card_id": 2, "ease": 3}]
    )

    assert anki.sent_body()["params"]["answers"] == [
        {"cardId": 1, "ease": 1},
        {"cardId": 2, "ease": 3},
    ]
    assert "card 1: Again" in output and "Refused" in output and "card 2" in output


async def test_delete_notes_is_a_dry_run_by_default(mcp: FastMCP, anki) -> None:
    anki.reply([{"noteId": 7, "modelName": "Basic", "fields": {"Front": {"value": "q"}}}, {}])

    output = await call_tool(mcp, "anki_delete_notes", note_ids=[7, 8])

    assert len(anki.route.calls) == 1  # notesInfo only
    assert "Would delete" in output and "7 — Basic — q" in output and "- 8" in output
