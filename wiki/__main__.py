"""Local administration. The server accepts no client-provided filesystem paths."""

import argparse
import json
import os
from getpass import getpass
from pathlib import Path

from .content import IMAGE, KEY, Problem, check, digest, unpack
from .server import MAX_REQUEST, App
from .store import Store


def read_folder(folder):
    pages, media = [], {}
    for file in sorted(folder.rglob("*")):
        relative = file.relative_to(folder)
        if any(part.startswith(".") for part in relative.parts):
            continue
        check(not file.is_symlink(), "导入目录不能包含符号链接")
        if not file.is_file():
            continue
        path = relative.as_posix()
        if IMAGE.fullmatch(path):
            media[path] = file.read_bytes()
        elif file.suffix == ".md":
            meta, body = unpack(file.read_bytes())
            default_id = (
                file.stem if KEY.fullmatch(file.stem) else "p-" + digest(path.encode())[:16]
            )
            pages.append(
                dict(
                    id=meta.get("id", default_id),
                    title=meta.get("title", file.stem),
                    parent=meta.get("parent"),
                    aliases=meta.get("aliases", []),
                    order=meta.get("order", len(pages) + 1),
                    revision=0,
                    body=body,
                )
            )
    check(pages, "没有找到 Markdown 文件")
    return pages, media


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="python -m wiki")
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser(
        "digest", help="Read a high-entropy token privately and print its SHA-256 digest"
    )
    load = sub.add_parser("import")
    load.add_argument("folder", type=Path)
    load.add_argument("--data", type=Path, required=True)
    load.add_argument("--library", required=True)
    load.add_argument("--name", required=True)
    load.add_argument("--publish", action="store_true")
    run = sub.add_parser("serve")
    run.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    if args.operation == "digest":
        token = getpass("Token: ")
        check(len(token) >= 32 and token.isascii() and token.isprintable(), "请使用随机访问令牌")
        print(digest(token.encode()))
        return
    if args.operation == "import":
        pages, media = read_folder(args.folder)
        result = Store(args.data).create(args.library, args.name, pages, media, args.publish)
        print("Imported", len(result["changed"]), "pages;", len(media), "images.")
        return
    from waitress import serve

    config = json.loads(args.config.read_text("utf-8"))
    data = Path(config["data"])
    check(
        data.is_absolute() and (data / "library.sqlite").is_file(),
        "请配置已初始化的数据目录绝对路径",
    )
    app = App(Store(data), config["accounts"], config["origin"])
    serve(
        app,
        host="127.0.0.1",
        port=int(config.get("port", 8080)),
        threads=4,
        max_request_body_size=MAX_REQUEST,
        max_request_header_size=16384,
        connection_limit=64,
        channel_timeout=45,
        ident="DaisyWiki",
    )


if __name__ == "__main__":
    try:
        main()
    except Problem as exc:
        raise SystemExit(str(exc)) from None
