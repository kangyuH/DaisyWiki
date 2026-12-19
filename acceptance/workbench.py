"""A disposable two-client exercise. Never reads an existing instance."""

import asyncio
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from playwright.sync_api import expect, sync_playwright
from waitress import create_server

from wiki.__main__ import read_folder
from wiki.server import App
from wiki.store import Store, digest


async def edit(origin, token):
    async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + token}) as client:
        async with streamable_http_client(origin + "/mcp", http_client=client) as transport:
            async with ClientSession(transport[0], transport[1]) as session:
                await session.initialize()
                tools = {t.name for t in (await session.list_tools()).tools}
                assert "wiki_save" in tools and "wiki_publish" not in tools

                async def call(name, **args):
                    response = await session.call_tool("wiki_" + name, {"library": "atlas", **args})
                    assert not response.is_error, response.content
                    return response.structured_content

                idx = await call("overview", version="draft")
                doc = await call("read", page="home", version="draft")
                comment = (await call("comments", page="home"))["items"][0]
                assert comment["anchor"]["quote"] == "折起来的街区地图"
                saved = await call(
                    "save",
                    base=idx["head"],
                    pages=[
                        {
                            "id": "home",
                            "revision": doc["page"]["revision"],
                            "body": doc["body"].replace("折起来的街区地图", "有三道折痕的街区地图"),
                        }
                    ],
                    note="补充折痕细节",
                )
                assert saved["head"] == 2
                await call("reply", thread=comment["id"], body="已写明折痕数量。")
                assert (await call("read", page="home"))["body"] == doc["body"]


def select(page, part):
    page.locator("#body").evaluate(
        """(body, part) => {
      const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
      let node;
      while ((node=walker.nextNode())) {
        const i=node.data.indexOf(part);
        if(i<0) continue;
        const r=document.createRange();
        r.setStart(node,i);r.setEnd(node,i+part.length);
        const s=getSelection();s.removeAllRanges();s.addRange(r);return;
      }
      throw Error("Missing selection");
    }""",
        part,
    )


def exercise(app, tokens):
    errors = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = b.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        p.set_default_timeout(5000)
        p.on("pageerror", lambda err: errors.append(str(err)))
        p.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        p.on("dialog", lambda d: d.accept())
        p.goto(app.origin)

        def click(selector):
            p.locator(selector).first.click()

        def shows(selector, text):
            expect(p.locator(selector)).to_contain_text(text)

        p.locator("#token").fill(tokens["admin"])
        click("#signin button")
        shows("#title", "从一张旧地图开始")
        click("#body a[data-page=capture]")
        shows("#title", "影像采集")
        click("#contents")
        shows("#panel", "检查")
        click("#dismiss")
        p.keyboard.press("Control+k")
        p.locator("#query").fill("OCR")
        shows("#results", "1 个结果")
        click("#results [data-go=transcript]")
        shows("#title", "文字转录")
        click("#body a[data-page=home]")
        shows("#title", "从一张旧地图开始")
        select(p, "折起来的街区地图")
        click("#annotate")
        p.locator("#remark").fill("能否说明有几道折痕？")
        click("#sheet form button")
        shows("#panel", "几道折痕")
        expect(p.locator(".thread")).to_have_count(1)
        # Playwright owns an event loop on the main thread.
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(1) as pool:
            pool.submit(asyncio.run, edit(app.origin, tokens["editor"])).result(timeout=20)
        click("#versions")
        click("[data-do=draft]")
        shows("#body", "有三道折痕")
        shows("#panel", "已写明")
        shows("#panel", "待重新定位")
        click("[data-move]")
        select(p, "有三道折痕的街区地图")
        click("#annotate")
        shows("#panel .quote", "有三道折痕的街区地图")
        click("[data-resolve]")
        shows("#panel", "已解决")
        click("#versions")
        click("[data-do=review]")
        click("[data-do='0']")
        shows(".diff", "有三道折痕")
        click("[data-do=back]")
        p.locator("#release-note").fill("复核地图")
        click("#publish button")
        shows("#versions", "已发布 V2")
        click("#versions")
        click("[data-do='1']")
        shows("#body", "折起来的街区地图")
        click("#create")
        p.locator("#new-title").fill("附录")
        p.locator("#markdown").fill("参见[[home|首页]]。")
        p.locator("#note").fill("增加附录")
        click("#edit-form button")
        shows("#title", "附录")
        click("#edit")
        p.locator("#markdown").fill("已修订 [[home|首页]]。")
        p.locator("#note").fill("修改附录")
        click("#edit-form button")
        shows("#body", "已修订")
        p.set_viewport_size({"width": 390, "height": 844})
        click("#toggle")
        click("#outline [data-go=home]")
        shows("#title", "旧地图")
        assert p.evaluate("document.body.scrollWidth <= window.innerWidth")
        click("#more")
        click("[data-do=theme-dark]")
        click("#cancel")
        expect(p.locator("html")).to_have_attribute("data-theme", "dark")
        click("#more")
        click("[data-do=logout]")
        expect(p.locator("#signin")).to_be_visible()
        assert not p.evaluate("sessionStorage.getItem('dw-session')")
        assert not errors, errors
        b.close()


def main():
    with TemporaryDirectory() as temp:
        store = Store(temp)
        store.create("atlas", "旧地图整理手册", *read_folder(Path("examples/notes")), publish=True)
        tokens = {role: secrets.token_urlsafe() for role in ("admin", "editor")}
        accounts = [
            dict(name=role, role=role, libraries=["atlas"], sha256=digest(value.encode()))
            for role, value in tokens.items()
        ]
        app = App(store, accounts, "http://127.0.0.1")
        server = create_server(app, host="127.0.0.1", port=0)
        app.origin = "http://127.0.0.1:" + str(server.effective_port)
        Thread(target=server.run, daemon=True).start()
        try:
            exercise(app, tokens)
            print("Browser + MCP acceptance passed")
        finally:
            server.close()


if __name__ == "__main__":
    main()
