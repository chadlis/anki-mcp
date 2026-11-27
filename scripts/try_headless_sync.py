"""Feasibility test: open and sync an Anki collection without the Anki app.

Read-only toward AnkiWeb: it downloads your collection from AnkiWeb into a
throwaway folder, syncs it once more, prints a few counts, and deletes the
folder. Nothing is uploaded, your desktop collection is not touched.

    uv run --with anki python scripts/try_headless_sync.py

Asks for your AnkiWeb email and password in the terminal (never stored).
"""

from __future__ import annotations

import getpass
import tempfile
import time
from pathlib import Path

from anki.collection import Collection
from anki.sync_pb2 import SyncCollectionResponse

Required = SyncCollectionResponse.ChangesRequired


def main() -> None:
    user = input("AnkiWeb email: ").strip()
    password = getpass.getpass("AnkiWeb password: ")

    with tempfile.TemporaryDirectory() as tmp:
        col = Collection(str(Path(tmp) / "collection.anki2"))
        try:
            t0 = time.monotonic()
            auth = col.sync_login(username=user, password=password, endpoint=None)
            print(f"1. login OK ({time.monotonic() - t0:.1f}s)")

            out = col.sync_collection(auth, sync_media=False)
            if out.new_endpoint:
                auth.endpoint = out.new_endpoint
            print(f"2. first sync says: {Required.Name(out.required)}")

            if out.required in (Required.FULL_SYNC, Required.FULL_DOWNLOAD):
                t0 = time.monotonic()
                col.close_for_full_sync()
                col.full_upload_or_download(auth=auth, server_usn=None, upload=False)
                col.reopen(after_full_sync=True)
                size = (Path(tmp) / "collection.anki2").stat().st_size / 1e6
                print(f"3. full download OK ({time.monotonic() - t0:.1f}s, {size:.1f} MB)")
            elif out.required == Required.FULL_UPLOAD:
                print("3. server asks for an upload: stopping, nothing sent.")
                return

            out = col.sync_collection(auth, sync_media=False)
            print(f"4. second sync says: {Required.Name(out.required)} (NO_CHANGES expected)")

            print(f"5. notes: {col.note_count()}, cards: {col.card_count()}, "
                  f"note types: {len(col.models.all_names_and_ids())}, "
                  f"decks: {len(col.decks.all_names_and_ids())}")
            swe = col.find_notes('deck:"1. swe"')
            print(f"   notes in '1. swe': {len(swe)}")
        finally:
            col.close()


if __name__ == "__main__":
    main()
