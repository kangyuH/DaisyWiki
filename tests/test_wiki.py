import io
import json
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from wiki.__main__ import read_folder
from wiki.content import Problem, digest, render
from wiki.discussion import anchor, locate
from wiki.protocol import invoke
from wiki.server import App
from wiki.store import Identity, Store


def doc(page, text, revision=0, **kwargs):
    return {"id": page, "revision": revision, "body": text, **kwargs}


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.admin = Identity("Reviewer", "admin", ("atlas",))
        self.editor = Identity("Editor", "editor", ("atlas",))
        self.reader = Identity("Reader", "reader", ("atlas",))
        self.store.create(
            "atlas",
            "Maps",
            [
                doc("home", "A [[Drawing|map]] and [notes](notes.md).", title="Start"),
                doc(
                    "notes",
                    "## 示例\n\n🌍 旧地图的图例",
                    title="Sample",
                    parent="home",
                    aliases=["Drawing"],
                ),
            ],
            publish=True,
        )
        self.store.create("other", "Other", [doc("home", "Elsewhere", title="Start")], publish=True)

    def call(self, op, who=None, web=True, **args):
        return invoke(self.store, who or self.admin, op, {"library": "atlas", **args}, web=web)

    def save(self, *pages, base=1):
        return self.call("save", self.editor, base=base, pages=list(pages), note="test edit")

    def test_versioned_catalog(self):
        self.assertEqual(self.call("read", page="home")["related"], ["notes"])
        self.assertEqual(self.call("read", page="notes")["backlinks"], ["home"])
        self.assertEqual(self.call("search", query="drawing")["hits"][0]["id"], "notes")
        self.assertEqual(self.call("search", query="图例")["total"], 1)
        self.save(
            doc("home", "New term", 1), doc("extra", "new leaf", title="Leaf", parent="notes")
        )
        self.assertEqual(self.call("search", self.reader, query="New term")["total"], 0)
        self.assertEqual(
            self.call("search", self.editor, version="draft", query="New term")["total"], 1
        )
        self.assertEqual(self.call("review")["head"], 2)
        self.assertNotIn("head", self.call("overview", self.reader))
        with self.assertRaises(Problem):
            self.call("read", self.reader, page="extra", version=2)
        self.call("publish", base=2, note="second")
        self.assertEqual(self.call("read", self.reader, page="home")["body"], "New term")
        self.assertEqual(self.call("read", page="notes", version=1)["backlinks"], ["home"])
        self.assertEqual(self.call("read", page="notes", version=2)["backlinks"], [])
        self.assertTrue(
            any("New term" in s for s in self.call("diff", page="home", before=1, after=2)["lines"])
        )
        self.assertEqual([i["seq"] for i in self.call("history", page="home")["items"]], [2, 1])

    def test_rename_does_not_change_identity(self):
        self.save(
            doc(
                "notes", "Updated", 1, title="New title", aliases=["Drawing", "Sample"], parent=None
            )
        )
        self.assertEqual(self.call("read", page="notes", version="draft")["backlinks"], ["home"])
        self.assertEqual(self.call("read", page="notes", version=1)["page"]["title"], "Sample")

    def test_malformed_edit_rolls_back_whole_batch(self):
        for broken in (
            doc("notes", "x", 0),
            doc("notes", "x", 1, parent="notes"),
            doc("home", "duplicate", 1),
            doc("notes", "x", 1, parent="missing"),
        ):
            with self.assertRaises(Problem):
                self.save(doc("home", "edited", 1), broken)
            self.assertEqual(self.call("read", page="home", version="draft")["page"]["revision"], 1)
        with self.assertRaises(Problem):
            self.save(doc("home", "cycle", 1, parent="notes"))
        with self.assertRaises(Problem):
            self.store.create("atlas", "overwrite", [], publish=True)

    def test_concurrent_saves_do_not_overwrite(self):
        def submit(text):
            try:
                self.save(doc("notes", text, 1))
                return 200
            except Problem as exc:
                return exc.status

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(submit, ["one", "two"])), [200, 409])
        with self.assertRaises(Problem):
            self.call("publish", base=1, note="stale")
        self.assertEqual(self.call("overview")["published"], 1)
        self.assertEqual(self.call("overview")["head"], 2)

    def test_thread_context_moves_and_recovers(self):
        quote = "旧地图"
        thread = self.call("comment", page="notes", revision=1, quote=quote, body="Check")["thread"]
        self.save(doc("notes", "Look at the 旧地图!", 1))
        self.assertEqual(self.call("comments")["items"][0]["start"], 12)
        self.save(doc("notes", "Look at the atlas!", 2), base=2)
        self.assertIsNone(self.call("comments")["items"][0]["start"])
        with self.assertRaises(Problem):
            self.call("reanchor", thread=thread, revision=2, quote="atlas")
        self.call("reanchor", self.editor, thread=thread, revision=3, quote="atlas")
        self.call("reply", self.editor, thread=thread, body="Updated")
        comment = self.call("comments", page="notes")["items"][0]
        self.assertEqual(comment["events"][0]["anchor"]["quote"], quote)
        self.assertFalse(comment["resolved"])
        self.call("resolve", thread=thread, resolved=True)
        self.assertEqual(self.call("comments", open_only=True)["items"], [])
        self.call("resolve", thread=thread, resolved=False)
        self.assertEqual(len(self.call("comments", open_only=True)["items"]), 1)
        self.assertEqual(self.call("overview")["published"], 1)

    def test_repeated_text_and_unicode_offsets(self):
        pos = anchor("🌍 here and here", "here", 11)
        self.assertEqual(locate("extra 🌍 here and here", pos), 17)
        self.assertIsNone(locate("🌍 here and gone", pos))
        self.assertIsNone(locate("here, here", anchor("here", "here", 0)))
        with self.assertRaises(Problem):
            anchor("here and here", "here", None)
        with self.assertRaises(Problem):
            anchor("🌍 here", "here", 3)

    def test_access_checks_at_each_entry(self):
        self.assertEqual(len(self.store.libraries(self.reader)["libraries"]), 1)
        for name, args in [
            ("read", dict(library="other", page="home")),
            ("overview", dict(version="draft")),
            ("save", dict(base=1, pages=[], note="no")),
            ("comments", {}),
            ("review", {}),
            ("history", dict(page="notes")),
            ("export", dict(version="draft")),
            ("image", dict(path="../library.sqlite", version="published")),
            ("_pages", dict(seq=1)),
        ]:
            with self.assertRaises(Problem):
                self.call(name, self.reader, **args)
        for name, args in [
            ("publish", dict(base=1, note="no")),
            ("resolve", dict(thread="none", resolved=True)),
        ]:
            with self.assertRaises(Problem):
                self.call(name, self.editor, **args)
            with self.assertRaises(Problem):
                self.call(name, web=False, **args)
        with self.assertRaises(Problem):
            self.call("save", self.editor, base=1, note="x", pages=[], importing=True)

    def test_cross_library_thread(self):
        thread = self.call("comment", page="notes", revision=1, quote="图例", body="question")[
            "thread"
        ]
        with self.store.session(Identity("Other", "admin", ("other",)), "other", True) as other:
            with self.assertRaises(Problem):
                other.reply(thread, "should fail")
            self.assertEqual(other.comments()["items"], [])

    def test_export_import_round_trip(self):
        self.call("comment", page="notes", revision=1, quote="图例", body="private discussion")
        self.save(doc("home", "draft only", 1))
        archive = self.call("export", self.reader)
        with tempfile.TemporaryDirectory() as folder:
            with zipfile.ZipFile(io.BytesIO(archive)) as f:
                self.assertEqual(sorted(f.namelist()), ["home.md", "notes.md"])
                for filename in f.namelist():
                    self.assertNotIn(b"private discussion", f.read(filename))
                    self.assertNotIn(b"draft only", f.read(filename))
                f.extractall(folder)
            self.store.create("copy", "Copy", *read_folder(Path(folder)), publish=True)
        with self.store.session(Identity("someone", "reader", ("copy",)), "copy") as other:
            self.assertEqual(other.read("notes")["backlinks"], ["home"])
            self.assertEqual(other.read("notes")["page"]["parent"], "home")

    def test_html_disabled_and_links_constrained(self):
        source = "<script>alert(1)</script>\n\n[bad](javascript:bad) ![x](https://example.org/p.png) [[missing]] [file](file:///etc/example)"
        html = render(source)["html"]
        for bad in ("<script", 'javascript:bad"', "<img", 'href="file:'):
            self.assertNotIn(bad, html)
        self.assertIn("unresolved", html)
        html = render("[[missing|<b>]] [ok](https://example.org/) `[[code]]`")["html"]
        self.assertNotIn("<b>", html)
        self.assertIn("noreferrer", html)
        self.assertIn("<code>[[code]]</code>", html)
        self.assertEqual(render("![a](assets/p.png)")["plain"], "\n")

    def test_ambiguous_links_stay_visible(self):
        self.save(doc("new", "x", title="Drawing"))
        doc_view = self.call("read", page="home", version="draft")
        self.assertIn("Drawing", doc_view["missing"])
        self.assertIn('data-page="notes"', doc_view["html"])


class EditionImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.admin = Identity("Reviewer", "admin", ("atlas",))
        self.reader = Identity("Reader", "reader", ("atlas",))
        self.media = {
            "assets/first.png": b"original",
            "assets/second.jpg": b"replacement",
            "assets/shared.webp": b"shared",
            "assets/unused.gif": b"unused",
        }
        self.store.create(
            "atlas",
            "Maps",
            [
                doc("map", "![original](assets/first.png) ![key](assets/shared.webp)", title="Map"),
                doc("key", "![key](assets/shared.webp)", title="Key"),
            ],
            media=self.media,
            publish=True,
        )

    def assert_images(self, session, version, *paths):
        with zipfile.ZipFile(io.BytesIO(session.export(version))) as archive:
            self.assertCountEqual(archive.namelist(), ["map.md", "key.md", *paths])
            for path, data in self.media.items():
                if path in paths:
                    self.assertEqual(archive.read(path), data)
                    self.assertEqual(session.image(version, path), data)
                else:
                    with self.assertRaises(Problem) as error:
                        session.image(version, path)
                    self.assertEqual(error.exception.status, 404)

    def test_replacement_and_removal_follow_the_requested_page_revisions(self):
        with self.store.session(self.admin, "atlas", True) as s:
            self.assert_images(s, 1, "assets/first.png", "assets/shared.webp")
            s.save(1, [doc("map", "![new](assets/second.jpg)", 1)], "Replace")
            self.assert_images(s, "published", "assets/first.png", "assets/shared.webp")
            self.assert_images(s, "draft", "assets/second.jpg", "assets/shared.webp")
            s.publish(2, "Second")
            s.save(2, [doc("map", "Text", 2), doc("key", "Legend", 1)], "Remove")
            self.assert_images(s, "draft")
        # A restored database has no new index or per-page attachment field.
        with Store(self.store.root).session(self.reader, "atlas") as s:
            self.assert_images(s, 1, "assets/first.png", "assets/shared.webp")
            self.assert_images(s, 2, "assets/second.jpg", "assets/shared.webp")
            self.assert_images(s, "published", "assets/second.jpg", "assets/shared.webp")
            for method, args in ((s.export, ()), (s.image, ("assets/second.jpg",))):
                for version, status in (("draft", 403), (3, 404)):
                    with self.assertRaises(Problem) as error:
                        method(version, *args)
                    self.assertEqual(error.exception.status, status)

    def test_publication_does_not_change_an_open_read_transaction(self):
        with self.store.session(self.reader, "atlas") as previous:
            with self.store.session(self.admin, "atlas", True) as writer:
                writer.save(1, [doc("map", "![new](assets/second.jpg)", 1)], "Replace")
                writer.publish(2, "Updated")
            self.assert_images(previous, "published", "assets/first.png", "assets/shared.webp")
        with self.store.session(self.reader, "atlas") as current:
            self.assert_images(current, "published", "assets/second.jpg", "assets/shared.webp")
            self.assert_images(current, 1, "assets/first.png", "assets/shared.webp")

    def test_only_rendered_local_images_count(self):
        body = (
            "![map][ref]\n\n[ref]: assets/%66irst.png\n\n"
            "`![sample](assets/unused.gif)`\n\n"
            "~~~\n![example](assets/unused.gif)\n~~~\n\n"
            "[ordinary](assets/unused.gif) ![remote](https://example.org/assets/unused.gif)\n"
            "![absent](assets/missing.png)"
        )
        with self.store.session(self.admin, "atlas", True) as s:
            s.save(1, [doc("map", body, 1)], "Use a reference link")
            self.assertIn('data-src="assets/first.png"', s.read("map", "draft", web=True)["html"])
            self.assert_images(s, "draft", "assets/first.png", "assets/shared.webp")

    def test_identical_page_bytes_do_not_share_attachment_grants_or_files(self):
        self.store.create(
            "other",
            "Other",
            [doc("key", "![key](assets/shared.webp)", title="Key", order=2)],
            media={"assets/shared.webp": b"other library", "assets/first.png": b"orphan"},
            publish=True,
        )
        with self.store.session(self.reader, "atlas") as s:
            self.assertEqual(s.image(1, "assets/shared.webp"), b"shared")
            key_blob = s._row("key", 1)["blob"]
        with self.store.session(Identity("Guest", "reader", ("other",)), "other") as s:
            self.assertEqual(s._row("key", 1)["blob"], key_blob)
            self.assertEqual(s.image(1, "assets/shared.webp"), b"other library")
            with self.assertRaises(Problem) as error:
                s.image(1, "assets/first.png")
            self.assertEqual(error.exception.status, 404)


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        s = Store(self.tmp.name)
        s.create(
            "test",
            "Test",
            [doc("page", "BODY", title="Demo")],
            media={"assets/proof.png": b"draft-only"},
            publish=True,
        )
        self.token = "unittest-only-" + self.id()
        self.app = App(
            s,
            [
                dict(
                    role="reader",
                    name="Guest",
                    libraries=["test"],
                    sha256=digest(self.token.encode()),
                )
            ],
            "http://example.test",
        )

    def request(self, path, body=None, method="POST", auth=True, **extra):
        data = json.dumps(body or {}).encode()
        env = dict(
            REQUEST_METHOD=method,
            PATH_INFO=path,
            CONTENT_TYPE="application/json",
            CONTENT_LENGTH=str(len(data)),
            HTTP_ORIGIN="http://example.test",
            **{"wsgi.input": io.BytesIO(data)},
        )
        if auth:
            env["HTTP_AUTHORIZATION"] = "Bearer " + self.token
        status = []

        def start(s, h):
            status.append(int(s[:3]))

        out = b"".join(self.app({**env, **extra}, start))
        return status[0], out

    def test_reader_cannot_download_a_later_draft_image(self):
        with self.app.store.session(Identity("Writer", "editor", ("test",)), "test", True) as s:
            s.save(1, [doc("page", "![draft](assets/proof.png)", 1)], "Draft only")
        for version in ("published", 1):
            args = dict(library="test", version=version)
            status, data = self.request("/api/export", args)
            self.assertEqual(status, 200)
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                self.assertEqual(archive.namelist(), ["page.md"])
            status, data = self.request("/api/image", dict(args, path="assets/proof.png"))
            self.assertEqual(status, 404)
            self.assertNotIn(b"draft-only", data)

    def test_no_anonymous_data(self):
        for path in ["/api/read", "/api/libraries", "/api/export", "/mcp"]:
            self.assertEqual(self.request(path, auth=False)[0], 401)
        self.assertEqual(
            self.request("/api/libraries", HTTP_ORIGIN="https://example.invalid")[0], 403
        )
        self.assertEqual(self.request("/mcp", method="GET")[0], 405)
        self.assertEqual(self.request("/api/read", dict(page="page", library="test"))[0], 200)
        self.assertNotIn(b"BODY", self.request("/", method="GET", auth=False)[1])
        self.assertEqual(self.request("/../library.sqlite", method="GET")[0], 404)
        self.assertEqual(self.request("/api/review")[0], 403)

    def test_session_never_stores_bearer_or_authenticates_mcp(self):
        result = json.loads(self.request("/api/login")[1])
        self.assertNotIn(self.token, str(result))
        header = {"HTTP_AUTHORIZATION": "Session " + result["session"]}
        self.assertEqual(self.request("/api/libraries", **header)[0], 200)
        self.assertEqual(self.request("/mcp", **header)[0], 401)
        self.assertEqual(self.request("/api/login", **header)[0], 401)
        self.assertEqual(self.request("/api/logout", **header)[0], 200)
        self.assertEqual(self.request("/api/libraries", **header)[0], 401)

    def test_mcp_reader(self):
        def rpc(method, params=None):
            return json.loads(
                self.request("/mcp", dict(jsonrpc="2.0", method=method, id=1, params=params or {}))[
                    1
                ]
            )

        self.assertEqual(rpc("initialize")["result"]["serverInfo"]["name"], "DaisyWiki")
        self.assertEqual(
            self.request("/mcp", dict(jsonrpc="2.0", method="notifications/initialized"))[0], 202
        )
        self.assertNotIn("wiki_save", [t["name"] for t in rpc("tools/list")["result"]["tools"]])
        self.assertIn("error", rpc("tools/call", dict(name="wiki_save", arguments={})))
        result = rpc(
            "tools/call", dict(name="wiki_read", arguments={"page": "page", "library": "test"})
        )
        self.assertEqual(result["result"]["structuredContent"]["body"], "BODY")
        self.assertEqual(self.request("/mcp", HTTP_MCP_PROTOCOL_VERSION="other")[0], 400)
