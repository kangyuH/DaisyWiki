# DaisyWiki

DaisyWiki 是一款可自托管的 Markdown 知识库。人在阅读时圈选原句、留下批注，Agent 通过 MCP 阅读讨论、修订草稿并回复。人可以对照原文检查修改，决定何时向读者发布。

它沿用 [DaisyBell](https://github.com/kangyuH/DaisyBell) 的工作台交互，可以独立运行。一个知识库可以在建立任何任务之前就开始使用。

## 用三页旧地图笔记走一遍

在仓库根目录使用 Python 3.11 或更高版本。演示只监听本机，退出后临时库随之清理。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m acceptance.demo
```

1. 打开终端显示的本机地址，用临时的 `admin` 令牌登录。按 Ctrl K 或 ⌘ K 搜索「翻拍」。从「影像采集」跳到「文字转录」，再沿反向链接回到首页。
2. 选中「折起来的街区地图」，批注「能否说明有几道折痕？」。打开批注侧栏，点击「复制给 Agent」。也可以直接点击铅笔编辑草稿。
3. 将支持 Streamable HTTP 的客户端连接到同一地址的 `/mcp`，使用临时 `editor` 令牌作为 Bearer。让它先读批注，再根据已核对的依据改稿。刷新工作台，在版本菜单中选择「当前草稿」。
4. 打开「检查待发布修改」，对比差异。确认整库内容后再发布。切回旧版仍能读到原句。另开一个浏览器会话，用 `reader` 查看读者视角。

## 第一版提供什么

- 按库授权，支持多层目录、快捷搜索、别名、`[[页面|显示名称]]`、小节跳转、悬停预览和反向链接。
- 选区批注保留原始引文。原句失去可靠位置时可以手工重新关联，讨论和回复仍在。
- 多页草稿一起保存，冲突时拒绝覆盖。每次发布固定一整套页面，阅读、引用和检索都能选择历史版本。
- 支持 Markdown 目录导入、ZIP 导出及本地图片。取图和导出只使用所选版本引用的图片。网页不执行正文 HTML，也不会自动请求外部图片。
- 工具按角色列出，Agent 可读写草稿、回复讨论。关闭讨论和发布由管理者在网页操作。

第一版适合小型团队使用。检索按当前版本扫描标题、别名和正文。没有自动唤醒、实时协同编辑或任务分发。关键词、知识树和成套 Wiki 的分阶段审核暂由编辑流程组织。

见[部署与接入](docs/guide.md)、[设计和验收](docs/first-release.md)与[领域用语](GLOSSARY.md)。文档、实例配置和访问凭据请存放在代码仓库之外。

## 开发验证

```sh
python -m unittest discover -q
# 可选的浏览器与 MCP 联合验收
python -m pip install playwright==1.66.1 mcp==2.4.0
python -m playwright install chromium --only-shell
python -m acceptance.workbench
```

联合验收使用临时端口和示例库。它让浏览器与 MCP 客户端接力处理同一条批注，核对新旧版本、移动端目录和退出行为。

## License

MIT. The workbench follows the visual language of DaisyBell and retains its license notice.
