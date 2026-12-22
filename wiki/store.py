"""Transactional library operations shared by the workbench, CLI and MCP."""

from __future__ import annotations

import difflib
import io
import json
import os
import sqlite3
import tempfile
import time
import uuid
import zipfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from . import discussion
from .content import IMAGE, Catalog, check, digest, image_paths, key, label, pack, render, unpack

SCHEMA = """
CREATE TABLE IF NOT EXISTS libraries(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, head INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS changes(
    lib TEXT, seq INTEGER, actor TEXT, at INTEGER, note TEXT,
    PRIMARY KEY(lib,seq));
CREATE TABLE IF NOT EXISTS revisions(
    lib TEXT, page TEXT, seq INTEGER, meta TEXT NOT NULL, blob TEXT NOT NULL,
    plain TEXT NOT NULL, PRIMARY KEY(lib,page,seq));
CREATE TABLE IF NOT EXISTS releases(
    lib TEXT, seq INTEGER, actor TEXT, at INTEGER, note TEXT,
    PRIMARY KEY(lib,seq));
CREATE TABLE IF NOT EXISTS threads(
    lib TEXT, id TEXT, page TEXT, rev INTEGER, anchor TEXT, resolved INTEGER NOT NULL,
    PRIMARY KEY(lib,id));
CREATE INDEX IF NOT EXISTS by_page ON threads(lib,page);
CREATE TABLE IF NOT EXISTS discussion(
    lib TEXT, thread TEXT, id INTEGER PRIMARY KEY, actor TEXT, at INTEGER,
    kind TEXT, body TEXT, rev INTEGER, anchor TEXT);
CREATE INDEX IF NOT EXISTS by_thread ON discussion(lib,thread,id);
CREATE TABLE IF NOT EXISTS media(
    lib TEXT, path TEXT, blob TEXT, PRIMARY KEY(lib,path));
"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def number(value):
    check(type(value) is int and 0 <= value < 2**53, "无效版本或序号")
    return value


@dataclass(frozen=True)
class Identity:
    name: str
    role: str
    libraries: tuple[str, ...]

    def require(self, *roles):
        check(self.role in roles, "当前身份不能执行此操作", 403)


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.objects = self.root / "objects"
        self.objects.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Cache only paths derived from immutable Markdown. Version selection and
        # library-specific media lookup still run on every request.
        self.image_references = lru_cache(maxsize=8)(self._image_references)
        self.database = self.root / "library.sqlite"
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self, write=False):
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    def persist(self, data, suffix=".md"):
        sha = digest(data)
        target = self.objects / (sha + suffix)
        if not target.exists():
            with tempfile.NamedTemporaryFile(dir=self.objects, delete=False) as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, target)
            if os.name == "posix":
                fd = os.open(self.objects, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        return sha

    def load(self, sha, suffix=".md"):
        data = (self.objects / (sha + suffix)).read_bytes()
        check(digest(data) == sha, "内容校验失败，请从备份恢复", 500)
        return data

    def _image_references(self, blobs):
        paths = set()
        for blob in blobs:
            data = self.load(blob)
            if b"!" in data:
                paths.update(image_paths(unpack(data)[1]))
        return frozenset(paths)

    def create(self, library, name, pages, media=None, publish=False):
        """An offline import is atomic and never replaces an existing library."""
        key(library)
        with self.connect(True) as db:
            check(
                not db.execute("SELECT 1 FROM libraries WHERE id=?", (library,)).fetchone(),
                "知识库已存在",
                409,
            )
            db.execute("INSERT INTO libraries(id,name) VALUES(?,?)", (library, label(name)))
            for path, data in (media or {}).items():
                check(IMAGE.fullmatch(path) and len(data) <= 10_000_000, "不支持的附件")
                db.execute(
                    "INSERT INTO media VALUES(?,?,?)", (library, path, self.persist(data, ".img"))
                )
            session = Session(self, db, Identity("import", "admin", (library,)), library)
            saved = session.save(0, pages, "导入 Markdown", importing=True)
            if publish:
                session.publish(saved["head"], "首次发布")
            return saved

    def libraries(self, who):
        with self.connect() as db:
            return dict(
                actor=who.name,
                role=who.role,
                libraries=[
                    dict(row)
                    for row in db.execute("""SELECT id,name,(SELECT MAX(seq) FROM releases
                  WHERE lib=libraries.id) AS published FROM libraries ORDER BY name""")
                    if row["id"] in who.libraries and (who.role != "reader" or row["published"])
                ],
            )

    @contextmanager
    def session(self, who, library, write=False):
        check(library in who.libraries, "无权访问该知识库", 403)
        with self.connect(write) as db:
            yield Session(self, db, who, key(library))


class Session:
    def __init__(self, store, db, who, library):
        self.store, self.db, self.who, self.lib = store, db, who, library
        info = self.one("SELECT * FROM libraries WHERE id=?")
        self.head = info["head"]
        self.published = self.one("SELECT coalesce(MAX(seq),0) as seq FROM releases WHERE lib=?")[
            "seq"
        ]

    def sql(self, sql, *args):
        return self.db.execute(sql, (self.lib, *args))

    def one(self, sql, *args):
        row = self.sql(sql, *args).fetchone()
        check(row is not None, "未找到指定内容", 404)
        return row

    def version(self, version):
        if version == "draft":
            self.who.require("editor", "admin")
            return self.head
        if version == "published":
            check(self.published, "尚未发布", 404)
            return self.published
        return self.one("SELECT seq FROM releases WHERE lib=? AND seq=?", number(version))["seq"]

    def _revisions(self, seq):
        return self.sql(
            """SELECT r.page,r.seq,r.meta,r.blob,c.actor,c.at FROM revisions r
            JOIN changes c ON c.lib=r.lib AND c.seq=r.seq
            JOIN (SELECT page,MAX(seq) seq FROM revisions WHERE lib=? AND seq<=? GROUP BY page) latest
            ON latest.page=r.page AND latest.seq=r.seq
            WHERE r.lib=? ORDER BY r.page""",
            seq,
            self.lib,
        )

    def _pages(self, seq):
        return {
            r["page"]: dict(json.loads(r["meta"]), revision=r["seq"], actor=r["actor"], at=r["at"])
            for r in self._revisions(seq)
        }

    def _row(self, page, revision):
        return self.one(
            "SELECT * FROM revisions WHERE lib=? AND page=? AND seq=?", key(page), number(revision)
        )

    def _body(self, row):
        return unpack(self.store.load(row["blob"]))[1]

    def _files(self, seq):
        # Backups retain every attachment, including unreferenced and draft files.
        # Only the selected revisions can make a stored image visible.
        pages = {r["page"]: r["blob"] for r in self._revisions(seq)}
        paths = self.store.image_references(tuple(pages.values()))
        media = {
            r["path"]: r["blob"]
            for r in self.sql("SELECT path,blob FROM media WHERE lib=? ORDER BY path")
            if r["path"] in paths
        }
        return pages, media

    def image(self, version, path):
        seq = self.version(version)
        check(isinstance(path, str) and IMAGE.fullmatch(path), "找不到图片", 404)
        _, media = self._files(seq)
        check(path in media, "找不到图片", 404)
        return self.store.load(media[path], ".img")

    def overview(self, version="published"):
        seq = self.version(version)
        pages = self._pages(seq)
        releases = [
            dict(row)
            for row in self.sql(
                "SELECT seq,at,actor,note FROM releases WHERE lib=? ORDER BY seq DESC"
            )
        ]
        result = dict(
            version=seq,
            published=self.published,
            releases=releases,
            pages=sorted(pages.values(), key=lambda p: (p["order"], p["title"])),
        )
        if self.who.role != "reader":
            result["head"] = self.head
            result["open"] = {
                row["page"]: row["n"]
                for row in self.sql(
                    "SELECT page,count(*) n FROM threads WHERE lib=? AND resolved=0 GROUP BY page"
                )
            }
        return result

    def read(self, page, version="published", web=False):
        seq = self.version(version)
        pages = self._pages(seq)
        check(key(page) in pages, "此版本没有该页面", 404)
        catalog = Catalog(pages)
        p = pages[page]
        row = self._row(page, p["revision"])
        body = self._body(row)
        result = dict(
            version=seq,
            page=p,
            body=body,
            backlinks=catalog.incoming(page),
            related=[i for i in dict.fromkeys(catalog.resolve(r) for r in p["refs"]) if i],
        )
        if web:
            result.update(render(body, catalog, page))
        else:
            result["plain"] = row["plain"]
        return result

    def search(self, query, version="published"):
        seq = self.version(version)
        query = label(query, 120).lower()
        hits = []
        for page, p in self._pages(seq).items():
            text = self._row(page, p["revision"])["plain"]
            pos = text.lower().find(query)
            names = [s.lower() for s in [p["title"], *p["aliases"]]]
            score = 0 if query in names else 1 if any(query in s for s in names) else 2
            if score < 2 or pos >= 0:
                start = max(0, pos - 48)
                hits.append(
                    dict(
                        id=page,
                        title=p["title"],
                        score=score,
                        snippet=text[start : start + 145].strip(),
                    )
                )
        hits.sort(key=lambda h: (h["score"], h["title"]))
        return dict(version=seq, total=len(hits), hits=hits[:80])

    def _check_base(self, base):
        check(number(base) == self.head, "草稿已更新，请刷新目录，核对新版本后再提交", 409)

    def save(self, base, pages, note, *, importing=False):
        self.who.require("admin", "editor")
        self._check_base(base)
        check(
            isinstance(pages, list) and 0 < len(pages) <= (5000 if importing else 50),
            "请指定修改的页面",
        )
        current = self._pages(self.head)
        touched = set()
        pending = []
        seq = self.head + 1
        for item in pages:
            check(
                isinstance(item, dict)
                and set(item) <= {"id", "title", "body", "parent", "aliases", "order", "revision"},
                "页面字段不正确",
            )
            page = key(item.get("id"))
            check(page not in touched, "同一页只能提交一次")
            touched.add(page)
            old = current.get(page)
            check(
                number(item.get("revision")) == (old["revision"] if old else 0),
                "页面版本已改变，请重新读取",
                409,
            )
            source = {**(old or {}), **item}
            parent = source.get("parent")
            if parent is not None:
                key(parent)
            aliases = source.get("aliases", [])
            check(isinstance(aliases, list) and len(aliases) <= 100, "别名应为列表")
            meta = dict(
                id=page,
                title=label(source.get("title")),
                parent=parent,
                aliases=list(dict.fromkeys(label(a) for a in aliases)),
                order=number(source.get("order", len(current) + 1)),
            )
            body = source.get("body")
            check(
                isinstance(body, str) and len(body.encode()) <= 512000 and "\x00" not in body,
                "请提供不超过 500 KiB 的 Markdown",
            )
            body = body.replace("\r\n", "\n").replace("\r", "\n")
            blob = pack(meta, body)
            if old and self._row(page, old["revision"])["blob"] == digest(blob):
                continue
            view = render(body)
            meta["refs"] = view["refs"]
            current[page] = meta
            pending.append(
                (self.lib, page, seq, encode(meta), self.store.persist(blob), view["plain"])
            )
        check(pending, "没有内容变化", 409)
        Catalog(current)
        self.sql(
            "INSERT INTO changes VALUES(?,?,?,?,?)",
            seq,
            self.who.name,
            int(time.time()),
            label(note, 320),
        )
        self.db.executemany("INSERT INTO revisions VALUES(?,?,?,?,?,?)", pending)
        self.db.execute("UPDATE libraries SET head=? WHERE id=?", (seq, self.lib))
        self.head = seq
        return dict(head=seq, changed=[row[1] for row in pending])

    def review(self):
        self.who.require("editor", "admin")
        pages = self._pages(self.head)
        prior = self._pages(self.published)
        catalog = Catalog(pages)
        changes = [
            dict(
                id=k,
                title=p["title"],
                revision=p["revision"],
                before=prior.get(k, {}).get("revision", 0),
            )
            for k, p in pages.items()
            if p["revision"] > self.published
        ]
        missing = [
            {"page": k, "target": ref}
            for k, p in pages.items()
            for ref in p["refs"]
            if not catalog.resolve(ref)
        ]
        return dict(head=self.head, published=self.published, changes=changes, missing=missing)

    def publish(self, base, note):
        self.who.require("admin")
        self._check_base(base)
        check(self.head > self.published, "当前版本已经发布", 409)
        self.sql(
            "INSERT INTO releases VALUES(?,?,?,?,?)",
            self.head,
            self.who.name,
            int(time.time()),
            label(note, 320),
        )
        self.published = self.head
        return dict(published=self.published)

    def history(self, page):
        self.who.require("editor", "admin")
        rows = self.sql(
            """SELECT r.seq,c.at,c.actor,c.note FROM revisions r JOIN changes c
          ON r.lib=c.lib AND r.seq=c.seq WHERE r.lib=? AND r.page=? ORDER BY r.seq DESC""",
            key(page),
        )
        return dict(items=[dict(row) for row in rows])

    def diff(self, page, before, after):
        self.who.require("editor", "admin")

        def lines(rev):
            if number(rev) == 0:
                return []
            blob = self._row(page, rev)["blob"]
            return self.store.load(blob).decode().splitlines()

        return dict(
            lines=list(
                difflib.unified_diff(
                    lines(before), lines(after), f"v{before}", f"v{after}", lineterm=""
                )
            )
        )

    def export(self, version="published"):
        pages, media = self._files(self.version(version))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for page, blob in pages.items():
                archive.writestr(page + ".md", self.store.load(blob))
            for path, blob in media.items():
                archive.writestr(path, self.store.load(blob, ".img"))
        return out.getvalue()

    def _position(self, page, revision, quote, start):
        pages = self._pages(self.head)
        check(
            key(page) in pages and pages[page]["revision"] == number(revision),
            "页面已修改，请重新选择",
            409,
        )
        return discussion.anchor(self._row(page, revision)["plain"], quote, start)

    def _event(self, thread, kind, body="", rev=None, position=None):
        check(
            isinstance(body, str) and len(body.strip()) <= 8000 and "\x00" not in body,
            "批注过长或包含无效字符",
        )
        if kind in ("comment", "reply"):
            check(body.strip(), "请填写批注或回复")
        self.sql(
            """INSERT INTO discussion(lib,thread,actor,at,kind,body,rev,anchor)
                 VALUES(?,?,?,?,?,?,?,?)""",
            thread,
            self.who.name,
            int(time.time()),
            kind,
            body.strip(),
            rev,
            encode(position) if position else None,
        )
        return dict(thread=thread, action=kind)

    def comment(self, page, revision, quote, body, start=None):
        self.who.require("admin", "editor")
        position = self._position(page, revision, quote, start)
        thread = uuid.uuid4().hex
        self.sql(
            "INSERT INTO threads VALUES(?,?,?,?,?,0)", thread, page, revision, encode(position)
        )
        return self._event(thread, "comment", body, revision, position)

    def reply(self, thread, body):
        self.who.require("admin", "editor")
        self.one("SELECT id FROM threads WHERE lib=? AND id=?", key(thread))
        return self._event(thread, "reply", body)

    def resolve(self, thread, resolved):
        self.who.require("admin")
        row = self.one("SELECT resolved FROM threads WHERE lib=? AND id=?", key(thread))
        check(type(resolved) is bool, "请指定讨论状态")
        check(row["resolved"] != resolved, "批注状态已变化，请刷新", 409)
        self.db.execute(
            "UPDATE threads SET resolved=? WHERE lib=? AND id=?", (resolved, self.lib, thread)
        )
        return self._event(thread, "resolve" if resolved else "reopen")

    def reanchor(self, thread, revision, quote, start=None):
        self.who.require("admin", "editor")
        row = self.one("SELECT * FROM threads WHERE lib=? AND id=?", key(thread))
        position = self._position(row["page"], revision, quote, start)
        self.db.execute(
            "UPDATE threads SET rev=?,anchor=? WHERE lib=? AND id=?",
            (revision, encode(position), self.lib, thread),
        )
        return self._event(thread, "reanchor", "", revision, position)

    def comments(self, page=None, open_only=False):
        self.who.require("admin", "editor")
        check(type(open_only) is bool, "无效筛选条件")
        pages = self._pages(self.head)
        if page is not None:
            check(key(page) in pages, "页面不存在", 404)
        items = []
        cache = {}
        for row in self.sql(
            """SELECT * FROM threads WHERE lib=? AND (? IS NULL OR page=?)
              AND (?=0 OR resolved=0) ORDER BY rowid DESC""",
            page,
            page,
            int(open_only),
        ):
            p = pages[row["page"]]
            if p["id"] not in cache:
                cache[p["id"]] = self._row(p["id"], p["revision"])["plain"]
            pos = json.loads(row["anchor"])
            start = (
                pos["start"]
                if row["rev"] == p["revision"]
                else discussion.locate(cache[p["id"]], pos)
            )
            events = []
            for event in self.sql(
                "SELECT actor,at,kind,body,rev,anchor FROM discussion WHERE lib=? AND thread=? ORDER BY id",
                row["id"],
            ):
                events.append(
                    dict(event, anchor=json.loads(event["anchor"]) if event["anchor"] else None)
                )
            items.append(
                dict(
                    id=row["id"],
                    page=p["id"],
                    title=p["title"],
                    revision=p["revision"],
                    anchor=pos,
                    anchor_revision=row["rev"],
                    start=start,
                    resolved=bool(row["resolved"]),
                    events=events,
                )
            )
        return dict(head=self.head, items=items)
