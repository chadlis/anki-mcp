"""anki-mcp extras: extra AnkiConnect actions, installed as a separate add-on.

AnkiConnect has no action to delete a note type. Rather than editing
AnkiConnect's own files (lost on every AnkiConnect update), this small add-on
adds actions to AnkiConnect's class at startup. An AnkiConnect update does not
touch it.

How it hooks in: AnkiConnect dispatches a request by scanning the methods of its
`AnkiConnect` instance for those flagged `api = True` and matching the action
name. Adding a flagged method to the class is therefore enough; the running
instance picks it up on the next request.

Actions added:
  - `modelUseCounts` -> {model name: number of notes}, for every note type
  - `deleteEmptyModel(modelName)` -> deletes a note type that has **zero** notes;
    refuses otherwise. Deleting a note type changes the collection schema, so
    the next sync is a one-way full sync.
"""

from __future__ import annotations

import sys

from aqt import gui_hooks, mw

ANKICONNECT_IDS = ("2055492159", "AnkiConnect", "anki-connect", "ankiconnect")


def _api(func):
    # Same flags as AnkiConnect's `util.api()` decorator, set by hand so this
    # add-on does not depend on AnkiConnect's internal module layout.
    func.api = True
    func.versions = ()
    return func


@_api
def modelUseCounts(self):
    models = mw.col.models
    return {nt["name"]: models.use_count(nt) for nt in models.all()}


@_api
def deleteEmptyModel(self, modelName):
    models = mw.col.models
    nt = models.by_name(modelName)
    if nt is None:
        raise Exception(f"note type was not found: {modelName}")
    count = models.use_count(nt)
    if count:
        raise Exception(f"note type {modelName!r} still has {count} notes; refusing to delete")
    models.remove(nt["id"])
    return True


ACTIONS = {"modelUseCounts": modelUseCounts, "deleteEmptyModel": deleteEmptyModel}


def _find_ankiconnect_class():
    for name in ANKICONNECT_IDS:
        module = sys.modules.get(name)
        if module is not None and hasattr(module, "AnkiConnect"):
            return module.AnkiConnect
    # Fallback: any loaded add-on module exposing an AnkiConnect class.
    for module in list(sys.modules.values()):
        cls = getattr(module, "AnkiConnect", None)
        if isinstance(cls, type) and hasattr(cls, "handler"):
            return cls
    return None


def _install():
    cls = _find_ankiconnect_class()
    if cls is None:
        print("anki-mcp extras: AnkiConnect not found, extra actions not installed")
        return
    for name, func in ACTIONS.items():
        if not hasattr(cls, name):  # never shadow a native AnkiConnect action
            setattr(cls, name, func)
    print(f"anki-mcp extras: added {sorted(ACTIONS)} to AnkiConnect")


# Run once every add-on is loaded, so AnkiConnect is importable whatever the
# add-on load order.
gui_hooks.main_window_did_init.append(_install)
