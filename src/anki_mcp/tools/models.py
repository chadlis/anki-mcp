"""Note type ("model") tools.

Anki calls them *note types* in the UI and *models* in its API. A model defines
the named fields a note holds (`Front`/`Back`, `Text`/`Back Extra`, …), the
card templates generated from them, and one CSS stylesheet shared by those
templates. The update tools here change the design of every note of a type.
"""

from __future__ import annotations

from fastmcp import FastMCP

from ..client import AnkiConnectClient
from ..errors import handle_api_error
from ..formatting import ResponseFormat, bullet_list, heading, to_json
from ._common import DESTRUCTIVE, READ_ONLY


def register(mcp: FastMCP, client: AnkiConnectClient) -> None:
    """Register the model tools on `mcp`, closing over `client`."""

    @mcp.tool(annotations=READ_ONLY)
    async def anki_list_models(
        response_format: ResponseFormat = ResponseFormat.MARKDOWN,
    ) -> str:
        """List every note type (model) in the collection.

        Typical built-ins: `"Basic"`, `"Basic (and reversed card)"`, `"Cloze"`.
        Use `anki_get_model_fields` next to learn a model's field names before
        adding a note with it.
        """
        try:
            models = await client.invoke("modelNames")
        except Exception as exc:
            return handle_api_error(exc)

        if response_format == ResponseFormat.JSON:
            return to_json(models)

        return bullet_list("Note types", sorted(models))

    @mcp.tool(annotations=READ_ONLY)
    async def anki_get_model_fields(
        model_name: str,
        response_format: ResponseFormat = ResponseFormat.MARKDOWN,
    ) -> str:
        """List a note type's field names, in template order.

        These are the exact keys `anki_add_note` expects in its `fields` dict —
        they are case-sensitive and space-sensitive (`"Back Extra"`, not
        `"back_extra"`).

        Args:
            model_name: Note type name, e.g. `"Cloze"`.
        """
        try:
            fields = await client.invoke("modelFieldNames", modelName=model_name)
        except Exception as exc:
            return handle_api_error(exc)

        if response_format == ResponseFormat.JSON:
            return to_json({"modelName": model_name, "fields": fields})

        # Field order is meaningful (the first field is the sort field and drives
        # duplicate detection), so this list is deliberately left unsorted.
        return bullet_list(f"Fields of {model_name!r}", fields)

    @mcp.tool(annotations=READ_ONLY)
    async def anki_get_model_styling(
        model_name: str,
        response_format: ResponseFormat = ResponseFormat.MARKDOWN,
    ) -> str:
        """Return a note type's CSS (the "Styling" tab of Anki's Card Types window).

        The CSS is shared by every card template of the note type, so it styles
        every note of that type. Read it before calling `anki_update_model_styling`:
        an update replaces the whole stylesheet, so edit the current CSS rather than
        writing a new one from scratch.

        Args:
            model_name: Note type name, e.g. `"Basic (extra)"`.
        """
        try:
            styling = await client.invoke("modelStyling", modelName=model_name)
        except Exception as exc:
            return handle_api_error(exc)

        css = (styling or {}).get("css", "")
        if response_format == ResponseFormat.JSON:
            return to_json({"modelName": model_name, "css": css})

        return f"{heading(f'Styling of {model_name!r}')}\n\n```css\n{css}\n```"

    @mcp.tool(annotations=READ_ONLY)
    async def anki_get_model_templates(
        model_name: str,
        response_format: ResponseFormat = ResponseFormat.MARKDOWN,
    ) -> str:
        """Return a note type's card templates: for each card type, its Front and
        Back HTML (the "Front Template" / "Back Template" tabs in Anki).

        Templates use Anki's syntax: `{{Field}}` inserts a field, `{{FrontSide}}`
        repeats the front on the back, `{{Tags}}`, `{{Deck}}` and `{{Subdeck}}` are
        built-in fields, `{{#Field}}…{{/Field}}` renders only when the field is
        non-empty. Read the templates before calling `anki_update_model_templates`,
        and keep anything you did not mean to change (add-ons such as code
        highlighters inject their own blocks into templates).

        Args:
            model_name: Note type name, e.g. `"Basic (extra)"`.
        """
        try:
            templates = await client.invoke("modelTemplates", modelName=model_name)
        except Exception as exc:
            return handle_api_error(exc)

        if response_format == ResponseFormat.JSON:
            return to_json({"modelName": model_name, "templates": templates})

        parts = [heading(f"Templates of {model_name!r}", len(templates or {}))]
        for card_name, sides in (templates or {}).items():
            for side in ("Front", "Back"):
                parts.append(f"### {card_name} — {side}\n\n```html\n{sides.get(side, '')}\n```")
        return "\n\n".join(parts)

    @mcp.tool(annotations=DESTRUCTIVE)
    async def anki_update_model_styling(
        model_name: str,
        css: str,
    ) -> str:
        """Replace a note type's CSS. **Affects every note of that type.**

        The new stylesheet replaces the old one entirely; nothing is merged. Start
        from `anki_get_model_styling` and change only what you mean to. The
        previous CSS is returned in the result so the change can be rolled back
        with a second call.

        Close Anki's Card Types window first: a modal dialog stops AnkiConnect from
        answering and the call times out.

        Args:
            model_name: Note type name, e.g. `"Basic (extra)"`.
            css: The complete new stylesheet, sent verbatim.
        """
        try:
            previous = await client.invoke("modelStyling", modelName=model_name)
            await client.invoke("updateModelStyling", model={"name": model_name, "css": css})
        except Exception as exc:
            return handle_api_error(exc)

        old_css = (previous or {}).get("css", "")
        return (
            f"Updated the styling of {model_name!r} ({len(old_css)} → {len(css)} characters).\n\n"
            f"Previous CSS, for rollback:\n\n```css\n{old_css}\n```"
        )

    @mcp.tool(annotations=DESTRUCTIVE)
    async def anki_update_model_templates(
        model_name: str,
        templates: dict[str, dict[str, str]],
    ) -> str:
        """Replace card templates of a note type. **Affects every note of that type.**

        `templates` maps a card type name (as returned by `anki_get_model_templates`,
        e.g. `"Card 1"`) to the sides to replace: `{"Card 1": {"Front": "…",
        "Back": "…"}}`. A side left out keeps its current HTML; a card type left out
        is not touched. Card types cannot be created or renamed this way.

        Start from `anki_get_model_templates` and keep blocks you did not mean to
        change (add-on code, `{{FrontSide}}`). The previous templates are returned
        in the result for rollback. Close Anki's Card Types window first.

        Args:
            model_name: Note type name, e.g. `"Basic (extra)"`.
            templates: Card type name -> {"Front": html, "Back": html}, sent verbatim.
        """
        unknown = {
            f"{card}.{side}"
            for card, sides in templates.items()
            for side in sides
            if side not in ("Front", "Back")
        }
        if unknown:
            return f"Error: only 'Front' and 'Back' can be set; got {sorted(unknown)}."

        try:
            previous = await client.invoke("modelTemplates", modelName=model_name)
            missing = sorted(set(templates) - set(previous or {}))
            if missing:
                return (
                    f"Error: note type {model_name!r} has no card type named {missing}. "
                    f"Existing card types: {sorted(previous or {})}."
                )
            await client.invoke(
                "updateModelTemplates", model={"name": model_name, "templates": templates}
            )
        except Exception as exc:
            return handle_api_error(exc)

        changed = ", ".join(f"{card} ({'/'.join(sides)})" for card, sides in templates.items())
        return (
            f"Updated templates of {model_name!r}: {changed}.\n\n"
            f"Previous templates, for rollback:\n\n```json\n{to_json(previous)}\n```"
        )

    # ── Note type cleanup ─────────────────────────────────────────────────

    async def usage_counts() -> dict[str, int | None]:
        """Number of notes per note type (None when the count failed).

        Searches by model id (`mid:`) rather than by name: `note:` treats `_`
        and `*` as wildcards, so `note:Basic_` would also match `Basic+`. All
        searches go in one `multi` round trip.
        """
        ids = await client.invoke("modelNamesAndIds")
        names = list(ids)
        actions = [{"action": "findNotes", "params": {"query": f"mid:{ids[n]}"}} for n in names]
        results = await client.invoke("multi", actions=actions)
        counts: dict[str, int | None] = {}
        for name, item in zip(names, results or [], strict=False):
            # v6 `multi` wraps each result in its own envelope.
            if isinstance(item, dict):
                item = None if item.get("error") is not None else item.get("result")
            counts[name] = len(item) if isinstance(item, list) else None
        return counts

    @mcp.tool(annotations=READ_ONLY)
    async def anki_model_usage(
        response_format: ResponseFormat = ResponseFormat.MARKDOWN,
    ) -> str:
        """Count the notes of every note type, to spot unused types.

        Empty types can then be removed with `anki_delete_empty_models`.
        """
        try:
            counts = await usage_counts()
        except Exception as exc:
            return handle_api_error(exc)

        ordered = dict(sorted(counts.items(), key=lambda kv: (-(kv[1] or 0), kv[0].lower())))
        if response_format == ResponseFormat.JSON:
            return to_json(ordered)

        used = [f"{name} — {n}" for name, n in ordered.items() if n]
        empty = [name for name, n in ordered.items() if n == 0]
        unknown = [name for name, n in ordered.items() if n is None]
        parts = [bullet_list("Note types in use", used), bullet_list("Empty note types", empty)]
        if unknown:
            parts.append(bullet_list("Count failed", unknown))
        return "\n\n".join(parts)

    @mcp.tool(annotations=DESTRUCTIVE)
    async def anki_delete_empty_models(
        model_names: list[str],
        confirm: bool = False,
    ) -> str:
        """Delete note types that have **no notes**. Refuses any type still in use.

        Without `confirm=True` this is a dry run: it reports which types would be
        deleted and which are refused, and changes nothing. Deleting a note type
        changes the collection schema, so the **next sync is a one-way full sync**
        (sync the other devices first). Close Anki's dialogs before running.

        Uses AnkiConnect's JSON-RPC method `noteTypes.deleteUnused`, which itself
        refuses a type in use. Local mode (AnkiConnect) only: the hosted server
        refuses it, since it would need a full upload; do it in the Anki app.

        Args:
            model_names: Exact note type names, e.g. `["Basic+++", "Code fix"]`.
            confirm: Set to True to actually delete; default is a dry run.
        """
        if not model_names:
            return "Error: give at least one note type name."
        try:
            counts = await usage_counts()
        except Exception as exc:
            return handle_api_error(exc)

        unknown = [m for m in model_names if m not in counts]
        in_use = [f"{m} ({counts[m]} notes)" for m in model_names if counts.get(m)]
        uncounted = [m for m in model_names if m in counts and counts[m] is None]
        deletable = [m for m in model_names if counts.get(m) == 0]

        report = []
        if unknown:
            report.append(bullet_list("Unknown note types (skipped)", unknown))
        if in_use:
            report.append(bullet_list("Still in use (refused)", in_use))
        if uncounted:
            report.append(bullet_list("Count failed (skipped)", uncounted))

        if not confirm:
            report.insert(0, bullet_list("Would delete (dry run, nothing changed)", deletable))
            if deletable:
                report.append("Call again with `confirm=True` to delete them.")
            return "\n\n".join(report)
        if not deletable:
            report.insert(0, bullet_list("Deleted", []))
            return "\n\n".join(report)

        try:
            result = await client.rpc(
                "noteTypes.deleteUnused", noteTypes=[{"name": m} for m in deletable]
            )
        except Exception as exc:
            return handle_api_error(exc)

        deleted, failed = [], []
        for item in (result or {}).get("items", []):
            name = deletable[item["index"]]
            if "error" in item:
                failed.append(f"{name}: {item['error'].get('message', item['error'])}")
            else:
                deleted.append(name)

        report.insert(0, bullet_list("Deleted", deleted))
        if failed:
            report.append(bullet_list("Failed", failed))
        if deleted:
            report.append("The next sync will be a one-way full sync.")
        return "\n\n".join(report)
