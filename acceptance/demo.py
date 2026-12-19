"""Local, disposable walkthrough. Keep this process on loopback."""

import argparse
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

from waitress import serve

from wiki.__main__ import read_folder
from wiki.server import App
from wiki.store import Store, digest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    port = parser.parse_args().port
    origin = f"http://127.0.0.1:{port}"
    with TemporaryDirectory() as directory:
        store = Store(directory)
        store.create("atlas", "旧地图整理手册", *read_folder(Path("examples/notes")), publish=True)
        accounts = []
        print("Local demo only", origin, flush=True)
        for role in ("admin", "editor", "reader"):
            token = secrets.token_urlsafe()
            accounts.append(
                dict(name=role, role=role, libraries=["atlas"], sha256=digest(token.encode()))
            )
            print(role, token, flush=True)
        serve(App(store, accounts, origin), host="127.0.0.1", port=port, ident="DaisyWiki")


if __name__ == "__main__":
    main()
