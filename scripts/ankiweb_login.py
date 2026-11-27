"""Get the AnkiWeb session key (hkey) for the hosted backend.

    uv run python scripts/ankiweb_login.py

Asks for your AnkiWeb email and password (never stored) and prints the hkey.
Put it in the host's secrets as ANKIWEB_HKEY. It stays valid until you change
your AnkiWeb password; it grants full access to your collection, so treat it
like a password.
"""

from __future__ import annotations

import getpass
import tempfile
from pathlib import Path

from anki.collection import Collection


def main() -> None:
    user = input("AnkiWeb email: ").strip()
    password = getpass.getpass("AnkiWeb password: ")
    with tempfile.TemporaryDirectory() as tmp:
        col = Collection(str(Path(tmp) / "c.anki2"))
        try:
            auth = col.sync_login(username=user, password=password, endpoint=None)
        finally:
            col.close()
    print(f"ANKIWEB_HKEY={auth.hkey}")
    if auth.endpoint:
        print(f"ANKIWEB_ENDPOINT={auth.endpoint}")


if __name__ == "__main__":
    main()
