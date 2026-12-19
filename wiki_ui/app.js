import { $, escape as e, icon, stamp, pickText, rangeAt, initDivider } from "./reader.js";

let token = "",
  me,
  lib,
  view,
  index,
  page,
  details,
  threads = [],
  panel = "",
  chosen,
  moving;
let epoch = 0,
  statusTimer,
  hoverTimer,
  searchEpoch = 0;
let media = [],
  folded = new Set(),
  rows = [],
  ranges = new Map(),
  focusId = "";
const narrow = () => innerWidth <= 840;
const isEditor = () => me.role !== "reader";
const current = () => view === "draft" || index.head === index.version;
const pageInfo = (id) => index.pages.find((p) => p.id === id);
const title = (id) => pageInfo(id)?.title || id;
const href = (id, section = "") =>
  "#" + lib + "/" + view + "/" + id + (section ? "/" + encodeURIComponent(section) : "");
const link = (id) => `<a href="${href(id)}" data-page="${id}">${e(title(id))}</a>`;
const info = (message) => `<p class="meta">${e(message)}</p>`;
const option = (value, label, selected) =>
  `<option value="${e(value)}" ${value === selected ? "selected" : ""}>${e(label)}</option>`;
const button = (label, what, sub = "", extra = "") =>
  `<button class="menu" data-do="${e(what)}"><span>${e(label)}${sub ? `<small>${e(sub)}</small>` : ""}</span>${extra}</button>`;
const jump = (id) =>
  `<button class="menu" data-go="${id}">${e(title(id))}${icon("right")}</button>`;
const act =
  (fn) =>
  async (...args) => {
    try {
      await fn(...args);
    } catch (err) {
      if (err.name !== "AbortError") notify(err.message, true);
    }
  };
const dialog = $("sheet");
function notify(msg, error = false) {
  if (error && dialog.open) {
    $("sheet-error").textContent = msg;
    return;
  }
  if (error && !$("login").hidden) {
    $("login-error").textContent = msg;
    return;
  }
  clearTimeout(statusTimer);
  $("toast").textContent = msg;
  $("toast").hidden = false;
  statusTimer = setTimeout(() => ($("toast").hidden = true), error ? 5800 : 2400);
}
function modal(name, content, wide = false) {
  $("preview").hidden = $("annotate").hidden = true;
  $("sheet-title").textContent = name;
  $("sheet-error").textContent = "";
  $("sheet-content").innerHTML = content;
  $("sheet-content").scrollTop = 0;
  dialog.classList.toggle("wide", wide);
  if (!dialog.open) dialog.showModal();
  dialog.oncancel = null;
  $("sheet-content").onclick = null;
  return $("sheet-content");
}
function closeSheet() {
  const editing = $("edit-form");
  if (editing?.dataset.changed && !confirm("放弃尚未保存的修改？")) return false;
  dialog.close();
  return true;
}
$("cancel").onclick = closeSheet;
dialog.onclose = () => {
  if (!dialog.open) $("sheet-content").replaceChildren();
};
dialog.onclick = (ev) => {
  if (ev.target !== dialog) return;
  const r = dialog.getBoundingClientRect();
  if (ev.clientX < r.left || ev.clientX > r.right || ev.clientY < r.top || ev.clientY > r.bottom)
    closeSheet();
};
function clearMedia() {
  media.forEach((url) => URL.revokeObjectURL(url));
  media = [];
}
async function logout(revoke = true) {
  if (revoke && token) {
    await fetch("/api/logout", {
      method: "POST",
      headers: { Authorization: "Session " + token, "Content-Type": "application/json" },
      body: "{}",
    }).catch(() => {});
  }
  token = "";
  epoch++;
  me = lib = index = details = page = view = chosen = moving = null;
  threads = [];
  ranges.clear();
  sessionStorage.removeItem("dw-session");
  location.replace(location.pathname);
}
async function api(name, args = {}, binary = false) {
  const key = token;
  const response = await fetch("/api/" + name, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      Authorization: (name === "login" ? "Bearer " : "Session ") + key,
    },
    body: JSON.stringify(["libraries", "login"].includes(name) ? {} : { library: lib, ...args }),
  });
  if (token !== key) throw new DOMException("", "AbortError");
  if (!response.ok) {
    if (response.status === 401) sessionStorage.removeItem("dw-session");
    if (response.status === 401 && me) logout(false);
    const err = await response.json().catch(() => ({}));
    throw new Error(err.error || "连接失败，请检查服务");
  }
  return binary ? response.blob() : response.json();
}
const route = () => location.hash.slice(1).split("/");
function mode(raw, l) {
  if (raw === "draft" && isEditor()) return "draft";
  if (/^[1-9]\d*$/.test(raw)) return Number(raw);
  return l.published ? "published" : "draft";
}
async function connect(value, restore = false) {
  token = value.trim();
  $("login-error").textContent = "";
  const who = await api(restore ? "libraries" : "login");
  if (!restore) {
    token = who.session;
    delete who.session;
  }
  if (!who.libraries.length) throw new Error("当前身份没有可用知识库");
  me = who;
  $("token").value = "";
  sessionStorage.setItem("dw-session", token);
  $("login").hidden = true;
  $("shell").hidden = false;
  const [library, version, id, section] = route();
  const found = me.libraries.find((l) => l.id === library);
  const initial = found || me.libraries[0];
  await load(initial.id, mode(found ? version : "", initial), found ? id : null, true, section);
}
$("signin").onsubmit = act(async (ev) => {
  ev.preventDefault();
  const submit = $("signin").querySelector("button");
  submit.disabled = true;
  try {
    await connect($("token").value);
  } finally {
    submit.disabled = false;
  }
});

async function load(library, version, id, replace = false, section = "") {
  const ticket = ++epoch;
  let snapshot = await api("overview", { library, version }).catch(async (err) => {
    if (typeof version !== "number") throw err;
    notify("找不到指定版本，已返回已发布版本", true);
    version = "published";
    return api("overview", { library, version });
  });
  if (epoch !== ticket) return;
  const changed = lib !== library;
  if (changed) {
    folded = new Set(snapshot.pages.filter((p) => p.parent).map((p) => p.id));
    panel = "";
  }
  lib = library;
  view = version;
  index = snapshot;
  $("project").textContent = me.libraries.find((l) => l.id === lib).name;
  $("versions").innerHTML =
    `${view === "draft" ? "草稿" : "已发布"} V${index.version} ${icon("down")}`;
  $("versions").title = view === "draft" ? "正在查看当前草稿" : "切换版本";
  for (const k of ["create", "pending", "edit", "threads"]) $(k).hidden = !isEditor();
  const selected = index.pages.some((p) => p.id === id)
    ? id
    : index.pages.find((p) => !p.parent).id;
  if (changed || !page) $("outline").scrollTop = 0;
  await go(selected, replace, section ? decodeURIComponent(section) : "");
}
function syncUrl(id, section, replace) {
  const next = href(id, section);
  if (next === location.hash) return;
  history[replace ? "replaceState" : "pushState"](null, "", next);
}
window.onpopstate = act(async () => {
  if (!me) return;
  if (dialog.open && !closeSheet()) {
    syncUrl(page, "", false);
    return;
  }
  const [library, version, id, section] = route();
  const target = me.libraries.find((l) => l.id === library);
  if (target) await load(target.id, mode(version, target), id, true, section);
});
function setNav(show) {
  $("board").classList.toggle("closed", !show);
  if (narrow() && show) {
    panel = "";
    paintPanel();
  }
  shade();
}
function shade() {
  $("shade").hidden = !(
    (narrow() && !$("board").classList.contains("closed")) ||
    (panel && innerWidth <= 1160)
  );
}
function visibleRows() {
  const children = new Map();
  for (const p of index.pages) {
    if (!children.has(p.parent)) children.set(p.parent, []);
    children.get(p.parent).push(p);
  }
  rows = [];
  function visit(parent, depth) {
    for (const p of children.get(parent) || []) {
      rows.push({ p, depth, branch: children.has(p.id) });
      if (!folded.has(p.id)) visit(p.id, depth + 1);
    }
  }
  visit(null, 0);
}
function tree(reveal = false) {
  if (reveal) {
    let here = pageInfo(page);
    while (here?.parent) {
      folded.delete(here.parent);
      here = pageInfo(here.parent);
    }
  }
  visibleRows();
  $("total").textContent = index.pages.length;
  const open = index.open || {};
  $("pending-count").textContent = Object.values(open).reduce((a, b) => a + b, 0);
  const collapsed = rows.length < index.pages.length;
  $("fold").title = collapsed ? "展开全部" : "折叠全部";
  $("fold").setAttribute("aria-label", $("fold").title);
  $("fold").innerHTML = icon(collapsed ? "fold" : "shrink");
  $("outline").innerHTML = rows
    .map(
      ({ p, branch }) => `<div class="tree ${page === p.id ? "active" : ""}">
    ${branch ? `<button class="icon" data-toggle="${p.id}" aria-label="展开或收起 ${e(p.title)}" aria-expanded="${!folded.has(p.id)}">${icon(folded.has(p.id) ? "right" : "down")}</button>` : `<span class="leaf">${icon("page")}</span>`}
    <button class="name" data-go="${p.id}" ${page === p.id ? 'aria-current="page"' : ""}>${e(p.title)}</button>
    ${open[p.id] ? `<span class="count" title="待处理批注">${open[p.id]}</span>` : ""}
    </div>`,
    )
    .join("");
  [...$("outline").children].forEach((el, i) =>
    el.style.setProperty("--depth", Math.min(rows[i].depth, 6)),
  );
  if (reveal) $("outline").querySelector(".active")?.scrollIntoView({ block: "nearest" });
}
$("outline").onclick = (ev) => {
  const id = ev.target.closest("[data-toggle]")?.dataset.toggle;
  if (id) {
    if (folded.has(id)) folded.delete(id);
    else folded.add(id);
    tree();
  }
};
$("fold").onclick = () => {
  folded = rows.length < index.pages.length ? new Set() : new Set(index.pages.map((p) => p.id));
  tree();
};
$("toggle").onclick = () => setNav($("board").classList.contains("closed"));
$("close-nav").onclick = () => setNav(false);
$("shade").onclick = () => {
  if (narrow()) setNav(false);
  showPanel("");
};
let priorWidth = innerWidth;
window.addEventListener("resize", () => {
  if (priorWidth > 1160 && innerWidth <= 1160) showPanel("");
  if (priorWidth <= 840 !== narrow()) setNav(!narrow());
  priorWidth = innerWidth;
  shade();
});
function selectHeading(section) {
  const match = details.headings.find((h) => h.title === section || h.anchor === section);
  if (match) $(match.anchor)?.scrollIntoView({ block: "start" });
  else {
    $("reader").scrollTop = 0;
    if (section) notify("未找到该小节，已打开页面");
  }
}

async function go(id, replace = false, section = "", thread = "") {
  if (!pageInfo(id)) throw new Error("此版本没有该页");
  if (dialog.open && !closeSheet()) return;
  const ticket = ++epoch;
  $("annotate").hidden = $("preview").hidden = true;
  clearTimeout(hoverTimer);
  moving = null;
  chosen = null;
  focusId = "";
  if (narrow()) setNav(false);
  const version = view === "draft" ? view : index.version;
  const [doc, comments] = await Promise.all([
    api("read", { page: id, version }),
    isEditor() && current() ? api("comments", { page: id }) : null,
  ]);
  if (epoch !== ticket) return;
  if (doc.version !== index.version || (comments && comments.head !== index.head)) {
    notify("知识库有新修订，正在刷新目录");
    return load(lib, view, id, true, encodeURIComponent(section));
  }
  page = id;
  details = doc;
  threads = comments?.items || [];
  if (index.open) index.open[id] = threads.filter((t) => !t.resolved).length;
  if (thread) panel = "threads";
  else if (innerWidth <= 1160) panel = "";
  tree(true);
  syncUrl(page, section, replace);
  clearMedia();
  const p = doc.page;
  const crumbs = [];
  let parent = p.parent;
  while (parent) {
    crumbs.unshift(parent);
    parent = pageInfo(parent)?.parent;
  }
  $("crumbs").innerHTML = crumbs.length
    ? crumbs
        .map((i) => `<button class="text truncate" data-go="${i}">${e(title(i))}</button>`)
        .join("<span>/</span>")
    : "<span>知识库首页</span>";
  $("title").textContent = p.title;
  $("byline").innerHTML =
    `<span>${e(stamp(p.at))} 更新</span>${p.aliases.length ? `<span>${e(p.aliases.join(" · "))}</span>` : ""}
    ${isEditor() ? '<button class="text" id="past">修订记录</button>' : ""}`;
  if ($("past")) $("past").onclick = act(historyDialog);
  $("thread-count").textContent = threads.filter((t) => !t.resolved).length || "";
  $("body").innerHTML = doc.html;
  for (const table of $("body").querySelectorAll("table")) {
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";
    table.replaceWith(wrap);
    wrap.append(table);
  }
  for (const a of $("body").querySelectorAll("a[data-page]"))
    a.href = href(a.dataset.page, a.dataset.section);
  for (const img of $("body").querySelectorAll("img[data-src]")) {
    api("image", { version, path: img.dataset.src }, true)
      .then((blob) => {
        if (epoch !== ticket) return;
        img.src = URL.createObjectURL(blob);
        media.push(img.src);
      })
      .catch(() => {
        img.alt = "图片不可用";
      });
  }
  const linear = [];
  function list(parent) {
    for (const p of index.pages.filter((p) => p.parent === parent)) {
      linear.push(p.id);
      list(p.id);
    }
  }
  list(null);
  const i = linear.indexOf(page);
  $("related").innerHTML = `<h3>反向链接 <span class="count">${doc.backlinks.length}</span></h3>
    <div class="links">${doc.backlinks.map(link).join("") || info("还没有页面引用这里")}</div>
    <nav class="next">${[linear[i - 1], linear[i + 1]].map((id, i) => (id ? `<button data-go="${id}"><small>${i ? "下一页 →" : "← 上一页"}</small>${e(title(id))}</button>` : "<span></span>")).join("")}</nav>`;
  document.title = p.title + " · DaisyWiki";
  selectHeading(section);
  paintPanel();
  highlight();
  if (thread) focusThread(thread);
}
document.addEventListener(
  "click",
  act(async (ev) => {
    const el = ev.target.closest("[data-go],[data-page]");
    if (!el || ev.metaKey || ev.ctrlKey || ev.button !== 0) return;
    ev.preventDefault();
    const { go: id, page: target, section, thread } = el.dataset;
    if (thread && view !== "draft" && !current()) {
      await load(lib, "draft", id);
      showPanel("threads");
      focusThread(thread);
    } else await go(id || target, false, section || "", thread);
  }),
);
function previewLink(ev) {
  const el = ev.target.closest("a[data-page]");
  if (!el || el.contains(ev.relatedTarget)) return;
  clearTimeout(hoverTimer);
  const ticket = epoch;
  hoverTimer = setTimeout(async () => {
    try {
      const doc = await api("read", {
        page: el.dataset.page,
        version: view === "draft" ? view : index.version,
      });
      if (ticket !== epoch || !el.matches(":hover")) return;
      const pop = $("preview"),
        r = el.getBoundingClientRect();
      pop.innerHTML = `<h3>${e(doc.page.title)}</h3><p>${e(doc.plain.trim().slice(0, 145))}${doc.plain.length > 145 ? "…" : ""}</p>`;
      pop.hidden = false;
      pop.style.left = Math.max(10, Math.min(innerWidth - pop.offsetWidth - 12, r.left)) + "px";
      pop.style.top =
        (r.bottom + pop.offsetHeight + 15 < innerHeight
          ? r.bottom + 9
          : Math.max(8, r.top - pop.offsetHeight - 9)) + "px";
    } catch {
      /* Click still opens the page and reports any errors. */
    }
  }, 370);
}
$("paper").onmouseover = previewLink;
$("paper").onmouseout = () => {
  clearTimeout(hoverTimer);
  $("preview").hidden = true;
};
$("reader").onscroll = () => {
  $("preview").hidden = $("annotate").hidden = true;
  clearTimeout(hoverTimer);
};

function showPanel(next) {
  panel = next;
  if (narrow()) setNav(false);
  paintPanel();
}
function highlight() {
  ranges.clear();
  for (const t of threads) {
    const r = rangeAt($("body"), t.start, t.anchor.quote);
    if (r) ranges.set(t.id, r);
  }
  if (CSS.highlights) {
    const shown = threads
      .filter((t) => !t.resolved)
      .map((t) => ranges.get(t.id))
      .filter(Boolean);
    CSS.highlights.set("comments", new Highlight(...shown));
    CSS.highlights.delete("current");
    if (ranges.has(focusId)) CSS.highlights.set("current", new Highlight(ranges.get(focusId)));
  }
}
function focusThread(id) {
  if (!id) return;
  focusId = id;
  highlight();
  for (const el of $("panel").querySelectorAll(".thread"))
    el.classList.toggle("focus", el.id === "t-" + id);
  $("t-" + id)?.scrollIntoView({ block: "nearest" });
  const rect = ranges.get(id)?.getBoundingClientRect();
  if (rect)
    $("reader").scrollTop +=
      rect.top - $("reader").getBoundingClientRect().top - $("reader").clientHeight * 0.32;
}
function paintPanel() {
  $("side").hidden = !panel;
  for (const name of ["threads", "contents"]) $(name).classList.toggle("on", name === panel);
  shade();
  const box = $("panel");
  if (!panel) {
    box.replaceChildren();
    focusId = "";
    CSS.highlights?.delete("current");
    return;
  }
  if (panel === "contents") {
    $("aside-title").textContent = "本文目录";
    box.innerHTML =
      details.headings
        .map((h) => `<button class="toc" data-heading="${h.anchor}">${e(h.title)}</button>`)
        .join("") || info("本页没有小标题");

    box.innerHTML += `<h3>本页引用</h3>${details.related.map(jump).join("") || info("没有其他引用")}
       <h3>反向链接</h3>${details.backlinks.map(jump).join("") || info("暂无反向链接")}`;
    if (details.missing.length)
      box.innerHTML += `<h3>待核对的链接</h3>${details.missing.map(info).join("")}`;
    [...box.querySelectorAll(".toc")].forEach((el, i) =>
      el.style.setProperty("--depth", Math.max(0, (details.headings[i]?.level || 1) - 1)),
    );
  } else {
    $("aside-title").textContent = "批注";
    if (!current()) {
      box.innerHTML =
        info("此处是已发布的历史内容。请在当前草稿标注和查看讨论。") + button("打开草稿", "draft");
    } else {
      box.innerHTML =
        info("在正文中选中文字，添加批注。") +
        `<button class="text" data-do="agent">复制给 Agent ${icon("arrow")}</button>` +
        threads
          .map(
            (t) => `<section id="t-${t.id}" class="thread">
          <button class="quote" data-focus="${t.id}">${e(t.anchor.quote)}</button>
          ${t.start === null ? '<span class="warn">原句已变化，待重新定位</span>' : ""}
          ${t.events
            .map(
              (
                ev,
              ) => `<div class="row"><strong>${e(ev.actor)}</strong><time>${stamp(ev.at)}</time></div><p>${e(ev.body || { resolve: "已解决", reopen: "已重新打开", reanchor: "重新关联了原文" }[ev.kind])}</p>
            ${ev.anchor && ev.anchor.quote !== t.anchor.quote ? info("原引文 · " + ev.anchor.quote) : ""}`,
            )
            .join("")}
          <div class="row">
          ${t.resolved ? info("已解决") : '<button class="text" data-reply="' + t.id + '">回复</button><button class="text" data-move="' + t.id + '">重新定位</button>'}
          ${me.role === "admin" ? `<button class="text" data-resolve="${t.id}">${t.resolved ? "重新打开" : "解决"}</button>` : ""}
          </div></section>`,
          )
          .join("");
    }
  }
  box.scrollTop = 0;
}
$("threads").onclick = () => showPanel(panel === "threads" ? "" : "threads");
$("contents").onclick = () => showPanel(panel === "contents" ? "" : "contents");
$("dismiss").onclick = () => showPanel("");
$("body").addEventListener("click", (ev) => {
  if (ev.target.closest("a") || !getSelection().isCollapsed) return;
  for (const [id, range] of ranges) {
    if (
      [...range.getClientRects()].some(
        (r) =>
          ev.clientX >= r.left &&
          ev.clientX <= r.right &&
          ev.clientY >= r.top &&
          ev.clientY <= r.bottom,
      )
    ) {
      showPanel("threads");
      focusThread(id);
      break;
    }
  }
});
async function refreshThreads(id) {
  const ticket = epoch;
  const result = await api("comments", { page });
  if (epoch !== ticket) return;
  if (result.head !== index.head) {
    await load(lib, "draft", page);
    return;
  }
  threads = result.items;
  $("thread-count").textContent = threads.filter((t) => !t.resolved).length || "";
  index.open[page] = threads.filter((t) => !t.resolved).length;
  tree();
  showPanel("threads");
  highlight();
  focusThread(id);
}
async function copyString(value) {
  try {
    await navigator.clipboard.writeText(value);
    notify("已复制");
  } catch {
    modal("复制内容", `<textarea id="copy-text" rows="6" readonly>${e(value)}</textarea>`);
    $("copy-text").select();
  }
}
$("panel").onclick = act(async (ev) => {
  const btn = ev.target.closest("button");
  if (!btn) return;
  const d = btn.dataset;
  if (d.heading) {
    if (innerWidth <= 1160) showPanel("");
    selectHeading(d.heading);
  }
  if (d.focus) {
    focusThread(d.focus);
    if (innerWidth <= 1160) showPanel("");
  }
  if (d.do === "agent")
    await copyString(
      `请通过 DaisyWiki MCP 在知识库 ${lib} 读取草稿目录和页面 ${page} 的当前正文与未解决批注，结合上下文核对依据。仅在批注涉及的范围内改稿，保存前核对版本，逐条回复处理结果和仍待判断的问题。不要解决批注或发布。`,
    );
  if (d.do === "draft") await load(lib, "draft", page);
  if (d.reply) {
    const card = $("t-" + d.reply);
    if (!card.querySelector("form")) {
      card.insertAdjacentHTML(
        "beforeend",
        '<form><textarea rows="3" required aria-label="回复内容"></textarea><div class="actions"><button class="primary">发送回复</button></div></form>',
      );
      const form = card.querySelector("form");
      form.onsubmit = act(async (ev) => {
        ev.preventDefault();
        const submit = form.querySelector("button");
        submit.disabled = true;
        try {
          await api("reply", { thread: d.reply, body: form.querySelector("textarea").value });
          await refreshThreads(d.reply);
        } finally {
          submit.disabled = false;
        }
      });
    }
    card.querySelector("textarea").focus();
  }
  if (d.move) {
    moving = d.move;
    showPanel("");
    notify("请在正文中选取新的引文，按 Esc 可取消");
  }
  if (d.resolve) {
    const t = threads.find((t) => t.id === d.resolve);
    await api("resolve", { thread: t.id, resolved: !t.resolved });
    await refreshThreads(t.id);
  }
});
document.addEventListener("selectionchange", () => {
  if (!me || !details || !isEditor() || dialog.open) return;
  const selection = pickText($("body"));
  const tag = $("annotate");
  tag.hidden = !selection;
  if (!selection) return;
  chosen = selection;
  tag.querySelector("span:last-child").textContent = moving ? "重新定位" : "批注";
  const r = chosen.rect;
  tag.style.left =
    Math.max(
      10,
      Math.min(innerWidth - tag.offsetWidth - 10, r.left + r.width / 2 - tag.offsetWidth / 2),
    ) + "px";
  tag.style.top = (r.top > 55 ? r.top - 48 : r.bottom + 8) + "px";
});
$("annotate").onmousedown = (ev) => ev.preventDefault();
$("annotate").onclick = act(async () => {
  if (!chosen) return;
  const { start, quote } = chosen;
  $("annotate").hidden = true;
  if (!current()) {
    modal(
      "在草稿中批注",
      info("当前页面有其他修订。请先切换到草稿，核对原句后再添加批注。") +
        button("查看草稿", "draft"),
    ).onclick = act(async (ev) => {
      if (ev.target.closest("[data-do]")) await load(lib, "draft", page);
    });
    return;
  }
  const revision = details.page.revision;
  if (moving) {
    const id = moving;
    await api("reanchor", { thread: id, revision, quote, start });
    moving = null;
    getSelection().removeAllRanges();
    await refreshThreads(id);
    return;
  }
  const box = modal(
    "添加批注",
    `<form class="form"><blockquote>${e(quote)}</blockquote>
    <textarea id="remark" rows="4" placeholder="写下问题或修改意见…" required aria-label="批注内容"></textarea>
    <div class="actions"><button class="primary">提交批注</button></div></form>`,
  );
  $("remark").focus();
  box.querySelector("form").onsubmit = act(async (ev) => {
    ev.preventDefault();
    const submit = ev.target.querySelector("button");
    submit.disabled = true;
    try {
      const result = await api("comment", {
        page,
        revision,
        quote,
        start,
        body: $("remark").value,
      });
      dialog.close();
      getSelection().removeAllRanges();
      await refreshThreads(result.thread);
    } finally {
      submit.disabled = false;
    }
  });
});
$("pending").onclick = act(async () => {
  const data = await api("comments", { open_only: true });
  modal(
    "待处理批注",
    data.items
      .map(
        (t) =>
          `<button class="menu" data-go="${t.page}" data-thread="${t.id}"><span>${e(t.title)}<small>${e(t.anchor.quote.slice(0, 90))}</small>${e(t.events[0].body.slice(0, 120))}</span>${icon("right")}</button>`,
      )
      .join("") || info("没有待处理批注。"),
  );
});

function menu(name, html, handler, wide = false) {
  const box = modal(name, html, wide);
  box.onclick = act(async (ev) => {
    const item = ev.target.closest("[data-do]");
    if (item) await handler(item.dataset.do);
  });
  return box;
}
$("switch").onclick = () =>
  menu(
    "切换知识库",
    me.libraries
      .map((l) =>
        button(
          l.name,
          l.id,
          l.published ? "已发布 V" + l.published : "草稿",
          l.id === lib ? icon("check") : "",
        ),
      )
      .join(""),
    async (id) => {
      const l = me.libraries.find((l) => l.id === id);
      await load(id, l.published ? "published" : "draft");
    },
  );
$("versions").onclick = () => {
  const releases = index.releases
    .map((r) =>
      button(
        "已发布 V" + r.seq,
        String(r.seq),
        r.note + " · " + stamp(r.at),
        view !== "draft" && index.version === r.seq ? icon("check") : "",
      ),
    )
    .join("");
  menu(
    "切换版本",
    (isEditor()
      ? button(
          "当前草稿 V" + index.head,
          "draft",
          index.head === index.published ? "与最新发布内容相同" : "含未发布的修改",
          view === "draft" ? icon("check") : "",
        ) + button("检查待发布修改", "review", "核对整库变更与链接", icon("right"))
      : "") + releases,
    async (k) => {
      if (k === "review") await review();
      else await load(lib, k === "draft" ? k : Number(k), page);
    },
  );
};
$("copy").onclick = act(() =>
  copyString(
    location.origin +
      location.pathname +
      "#" +
      lib +
      "/" +
      (view === "draft" ? view : index.version) +
      "/" +
      page,
  ),
);
function preferences() {
  const theme = localStorage.getItem("wiki-theme") || "auto";
  document.documentElement.dataset.theme =
    theme === "auto"
      ? matchMedia("(prefers-color-scheme:dark)").matches
        ? "dark"
        : "light"
      : theme;
  document.documentElement.style.setProperty(
    "--base",
    (Number(localStorage.getItem("wiki-size")) || 16) + "px",
  );
}
function more() {
  const options = (key, labels, current) =>
    `<div class="options">${Object.entries(labels)
      .map(
        ([value, name]) =>
          `<button class="flat ${current === value ? "on" : ""}" data-do="${key}-${value}">${name}</button>`,
      )
      .join("")}</div>`;
  menu(
    "工作台",
    `<div class="row group">${e(me.actor)} · ${{ reader: "阅读", editor: "编辑", admin: "管理" }[me.role]}</div>
    ${button("刷新当前版本", "refresh")}
    ${isEditor() ? button("检查待发布修改", "review", "", icon("right")) : ""}
    ${button("导出当前版本", "export", "Markdown 与图片，不含讨论和访问配置")}
    <span class="group">外观</span>${options("theme", { auto: "跟随系统", light: "浅色", dark: "深色" }, localStorage.getItem("wiki-theme") || "auto")}
    <span class="group">正文字号</span>${options("size", { 15: "小", 16: "标准", 18: "大", 20: "特大" }, localStorage.getItem("wiki-size") || "16")}
    <div class="group"></div>${button("退出登录", "logout")}`,
    async (k) => {
      if (k === "logout") {
        await logout();
        return;
      }
      if (k === "refresh") {
        await load(lib, view, page, true);
        notify("已刷新");
        return;
      }
      if (k === "review") {
        await review();
        return;
      }
      if (k === "export") {
        const body = await api(
          "export",
          { version: view === "draft" ? view : index.version },
          true,
        );
        const a = document.createElement("a");
        a.download = lib + "-v" + index.version + ".zip";
        a.href = URL.createObjectURL(body);
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 4000);
        dialog.close();
        return;
      }
      const [key, value] = k.split("-");
      localStorage.setItem("wiki-" + key, value);
      preferences();
      more();
    },
  );
}
$("more").onclick = more;
$("find").onclick = () => {
  if (dialog.open) return;
  const box = modal(
    "搜索知识库",
    `<input id="query" type="search" autocomplete="off" aria-label="搜索知识库" placeholder="输入标题、别名或正文…"><div id="results"></div>`,
  );
  box.onclick = null;
  const query = $("query"),
    results = $("results");
  let delay;
  function browse() {
    results.innerHTML =
      `<div class="group">按目录浏览</div>` + index.pages.map((p) => jump(p.id)).join("");
  }
  browse();
  query.focus();
  query.oninput = () => {
    clearTimeout(delay);
    const term = query.value.trim(),
      seq = ++searchEpoch;
    if (!term) {
      browse();
      return;
    }
    results.innerHTML = info("正在搜索…");
    delay = setTimeout(
      act(async () => {
        if (!dialog.open || !results.isConnected) return;
        const result = await api("search", {
          query: term,
          version: view === "draft" ? view : index.version,
        });
        if (seq !== searchEpoch) return;
        results.innerHTML =
          `<span class="group">${result.total} 个结果${result.total > 80 ? " · 显示前 80 条" : ""}</span>` +
          result.hits
            .map(
              (h) =>
                `<button class="menu" data-go="${h.id}"><span><strong>${e(h.title)}</strong><small>${e(h.snippet)}</small></span></button>`,
            )
            .join("");
      }),
      180,
    );
  };
  query.onkeydown = (ev) => {
    if (ev.key === "Enter") results.querySelector("button")?.click();
    if (ev.key === "ArrowDown") results.querySelector("button")?.focus();
  };
};
function diffMarkup(lines) {
  return (
    '<div class="diff">' +
    lines
      .map(
        (s) =>
          `<div class="${s.startsWith("+") ? "add" : s.startsWith("-") ? "remove" : ""}">${e(s)}</div>`,
      )
      .join("") +
    "</div>"
  );
}
async function historyDialog() {
  const { items } = await api("history", { page });
  menu(
    "修订记录",
    items
      .map((r, i) =>
        button(
          "V" + r.seq + "　" + r.note,
          String(i),
          r.actor + " · " + stamp(r.at),
          icon("right"),
        ),
      )
      .join(""),
    async (key) => {
      const i = Number(key),
        before = items[i + 1]?.seq || 0,
        after = items[i].seq;
      const diff = await api("diff", { page, before, after });
      menu(
        "修订 V" + before + " → V" + after,
        button("返回修订记录", "back") + diffMarkup(diff.lines),
        historyDialog,
        true,
      );
    },
  );
}
async function review() {
  const result = await api("review");
  const changes = result.changes;
  const warnings = result.missing
    .map((ref) => `<p class="warn">${e(ref.page)} · 未找到唯一页面 ${e(ref.target)}</p>`)
    .join("");
  const actions =
    me.role === "admin" && changes.length
      ? `<form class="form" id="publish">
    <label>发布说明<input id="release-note" placeholder="说明这次关键改动" required maxlength="320"></label>
    <div class="actions"><button class="primary">确认并发布整库 V${result.head}</button></div>
    </form>`
      : "";
  const box = menu(
    "待发布修改",
    info(`已发布 V${result.published} → 草稿 V${result.head}　·　${changes.length} 页有修改`) +
      changes
        .map((p, i) =>
          button(
            p.title,
            String(i),
            p.before ? "V" + p.before + " → V" + p.revision : "新页面",
            icon("right"),
          ),
        )
        .join("") +
      warnings +
      actions,
    async (key) => {
      const change = changes[Number(key)];
      const diff = await api("diff", {
        page: change.id,
        before: change.before,
        after: change.revision,
      });
      menu(change.title, button("返回全部修改", "back") + diffMarkup(diff.lines), review, true);
    },
  );
  if (actions)
    box.querySelector("form").onsubmit = act(async (ev) => {
      ev.preventDefault();
      if (
        !confirm(
          `确认已审阅整套草稿 V${result.head}，向这个知识库的全部读者发布 ${changes.length} 页修改？`,
        )
      )
        return;
      await api("publish", { base: result.head, note: $("release-note").value });
      me.libraries.find((l) => l.id === lib).published = result.head;
      await load(lib, "published", page);
      notify("已发布 V" + result.head);
    });
}
async function editor(create = false) {
  const snapshot = await api("overview", { version: "draft" });
  const draft = create ? null : await api("read", { page, version: "draft" });
  if (draft && draft.version !== snapshot.head) throw new Error("草稿已变化，请重新打开");
  const existing = draft?.page;
  const parent = create ? page : existing.parent;
  const id = create ? "p-" + crypto.randomUUID().replaceAll("-", "") : page;
  const box = modal(
    create ? "新建页面" : "编辑草稿 · V" + snapshot.head,
    `<form class="form" id="edit-form">
    ${!create && existing.revision !== details.page.revision ? info("草稿与刚才阅读的版本不同。以下为最新草稿，请核对后再保存。") : ""}
    <label>标题<input id="new-title" value="${e(existing?.title)}" maxlength="180" required></label>
    <div class="row"><label>上级页面<select id="parent">${option("", "顶层", parent || "")}${snapshot.pages
      .filter((p) => p.id !== id)
      .map((p) => option(p.id, p.title, parent))
      .join("")}</select></label>
    <label>别名，用逗号分隔<input id="aliases" value="${e(existing?.aliases.join(", "))}"></label></div>
    <label>正文 · Markdown<textarea id="markdown" spellcheck="false" placeholder="用 [[页面标题]] 或 [[页面 ID|显示名称]] 引用其他页面">${e(draft?.body)}</textarea></label>
    <div class="row"><input aria-label="修改说明" id="note" placeholder="修改说明" maxlength="320" required>
    <button class="primary">保存草稿</button></div></form>`,
    true,
  );
  box.onclick = null;
  const form = $("edit-form");
  form.oninput = () => (form.dataset.changed = "yes");
  dialog.oncancel = (ev) => {
    ev.preventDefault();
    closeSheet();
  };
  if (draft) $("markdown").value = draft.body;
  $(create ? "new-title" : "markdown").focus();
  form.onsubmit = act(async (ev) => {
    ev.preventDefault();
    const submit = form.querySelector("button");
    submit.disabled = true;
    const body = $("markdown").value;
    const edited = {
      id,
      title: $("new-title").value,
      parent: $("parent").value || null,
      body,
      aliases: $("aliases")
        .value.split(/[，,]/)
        .map((s) => s.trim())
        .filter(Boolean),
      revision: existing?.revision || 0,
    };
    try {
      await api("save", { base: snapshot.head, pages: [edited], note: $("note").value });
      delete form.dataset.changed;
      await load(lib, "draft", id);
      notify("已保存草稿，尚未发布");
    } finally {
      submit.disabled = false;
    }
  });
}
$("create").onclick = act(() => editor(true));
$("edit").onclick = act(() => editor());
document.onkeydown = (ev) => {
  if (!me || !index || dialog.open) return;
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
    ev.preventDefault();
    $("find").click();
  }
  if (ev.key === "Escape") {
    if (moving) {
      moving = null;
      notify("已取消重新定位");
    } else if (panel) showPanel("");
    else if (narrow()) setNav(false);
  }
};
window.addEventListener("beforeunload", (ev) => {
  if ($("edit-form")?.dataset.changed) {
    ev.preventDefault();
    ev.returnValue = true;
  }
});
document.querySelectorAll("[data-icon]").forEach((el) => (el.innerHTML = icon(el.dataset.icon)));
preferences();
matchMedia("(prefers-color-scheme:dark)").addEventListener("change", preferences);
if (navigator.platform.includes("Mac")) document.querySelector("kbd").textContent = "⌘ K";
initDivider();
setNav(!narrow());
const cached = sessionStorage.getItem("dw-session");
if (cached) act(connect)(cached, true);
