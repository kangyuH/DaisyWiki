# 部署与接入

## 创建私有实例

使用独立的系统身份运行。准备一个仅运行身份可访问的目录，将数据库、正文、图片和访问配置与代码分开。以下示例假设仓库根目录的虚拟环境已安装 `requirements.txt`。

```sh
umask 077
export WIKI_HOME="$HOME/wiki-instance"
mkdir -p "$WIKI_HOME"
python -m wiki import examples/notes --data "$WIKI_HOME/data" --library atlas --name '地图手册' --publish
```

同一个数据目录可重复导入不同 ID 的库。导入命令遇到同名库会中止。省略 `--publish` 可先保留草稿。

通过密码管理器为每个身份分别生成至少 32 字节随机值编码而成的令牌。执行 `python -m wiki digest`，按提示输入令牌。把输出的 SHA-256 摘要填入私有配置。不要用口令、用户名或示例文字充当令牌，也不要把令牌放进 URL、命令参数或日志。

把配置保存为 `$WIKI_HOME/access.json`，替换数据目录和摘要。`origin` 要与浏览器看到的来源完全相同，包括协议和非默认端口。

```json
{
  "data": "/absolute/private/wiki-instance/data",
  "origin": "http://127.0.0.1:8080",
  "port": 8080,
  "accounts": [
    {"name": "Reviewer", "role": "admin", "libraries": ["atlas"], "sha256": "<admin digest>"},
    {"name": "Writer", "role": "editor", "libraries": ["atlas"], "sha256": "<editor digest>"}
  ]
}
```

```sh
python -m wiki serve --config "$WIKI_HOME/access.json"
```

服务只监听本机。对外开放时，请在独立的 HTTPS 站点反向代理到上面的本机端口，同时将 `origin` 改为实际的 HTTPS 来源。保留 Authorization 和 Origin 头，关闭响应缓存及请求正文记录。`GET /health` 只报告进程是否可响应。工作台、MCP 和管理操作共享同一个数据模块。

| 身份 | 能力 |
| --- | --- |
| reader | 读取、查询和导出已授权的发布版本 |
| editor | 另可读写草稿、读取修订历史、添加批注、重新定位和回复 |
| admin | 另可解决和重开讨论、发布整套草稿 |

网页使用访问令牌换取有时限的会话。当前标签页只保存会话，退出时撤销。会话最长 12 小时，重启后失效。轮换令牌时先替换配置中的摘要，再重启进程。不同身份应使用不同令牌。

## 文档格式

导入 UTF-8 的 `.md` 文件。建议文件名与稳定 ID 相同。以下页首字段可选。

```markdown
---
id: sketch
title: 地图草绘
parent: home
aliases: [手绘图]
order: 5
---

参见[[capture|影像采集]]和[首页](home.md)。
```

- ID 由字母、数字、短横线或下划线组成，以字母或数字开头，最长 80 个字符。未提供时，优先使用合规文件名，否则根据相对路径生成。主目录由 `parent` 定义，根页使用 `null`。同级按 `order`、标题排序。
- 双链优先匹配稳定 ID，也可用标题、目录路径及别名。重名时请使用 ID。表格内可以用 `[显示名](sketch.md)`。改标题时保留原名作为别名，可以减少失效链接。
- 单页正文上限 500 KiB。图片随导入目录的 `assets/` 提供，文件名仅支持英文字母、数字、短横线和下划线，格式为 PNG、JPEG、GIF 或 WebP。单张最多 10 MB。使用 `![说明](assets/map.png)` 引用。网页取图和 ZIP 导出都只包含所选版本的页面实际引用的本地图片。普通链接、代码示例和外部图片不会授予读取本地文件的权限。
- 例如，V1 引用红色地图，编辑者在草稿里换成蓝色地图。选择 V1 仍只得到红图。选择草稿可以得到蓝图。若其他页面仍引用红图，草稿也会保留红图。发布新版本不会改变 V1 的附件范围。
- 导出所选版本可得到带页首信息的 Markdown 和图片。讨论、权限和其他版本不会进入导出包。完整备份时停止写入，用 SQLite 的备份接口复制数据库，并保存整个 `objects` 目录和独立的私有配置。恢复前在隔离目录验证页面和历史版本。

### 从备份恢复

恢复包含草稿或历史图片的库时，请使用支持按版本取图的阅读器（0.1.1 起）。0.1.0 会读取和导出整库图片。完整备份仍保留未引用的附件和旧图片，恢复时无需改表或删除文件。请在开放访问前检查发布版、历史版和草稿的 ZIP，并确认读者无法通过图片路径单独取出草稿图。

## MCP

使用 [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)。客户端连接 `/mcp`，设置 `Authorization: Bearer <独立访问令牌>`，使用支持 JSON 响应的客户端。服务无须持久连接，不提供常驻事件流。

1. 调用 `wiki_libraries`，读取授权范围。用 `wiki_overview` 读取库目录，`wiki_search` 查内容，`wiki_read` 取 Markdown、可见文本和双向关系。省略 `version` 时读取最新发布版本，传入发布序号可固定历史视图。
2. 编辑时先以 `version="draft"` 读取目录和页面。用 `wiki_comments` 核对原引文和当前上下文。`wiki_comment` 和 `wiki_reanchor` 使用当前页面的 `revision` 和可见文本 `plain` 中的 `quote`。重复引文还需提供按 Unicode 码点从 0 起算的 `start`。
3. `wiki_save` 的 `base` 使用草稿目录的 `head`。每页提交稳定 `id`、当前 `revision` 和完整 `body`。新页要给出标题，并将 `revision` 设为 0。一次最多 50 页，HTTP 请求体最多 2,500,000 字节。遇到冲突，先重读再决定如何合并。
4. 通过 `wiki_history`、`wiki_diff` 和 `wiki_review` 核对修订，用 `wiki_reply` 回复。若请求结果未知，先检查历史与批注，避免重复回复。MCP 不暴露发布及解决批注的工具。

多页保存示例使用虚构版本号。调用时请以实际读到的版本为准。

```json
{
  "library": "atlas",
  "base": 5,
  "note": "补充原图和转录之间的核对方式",
  "pages": [
    {"id": "capture", "revision": 2, "body": "核对过的原图交给[[transcript|文字转录]]。"},
    {"id": "transcript", "revision": 5, "body": "对照[[capture|原图]]记录无法辨认的文字。"}
  ]
}
```
