# CLI-Manager 插件市场

这里是插件源码仓库，也是插件市场发布仓库。GitHub Actions 从本仓库的 `plugins/` 构建已签名目录并发布 GitHub Releases，不需要单独部署后台。

## 接入

1. 在支持市场源配置的桌面版中打开「设置 → 插件」，点击右上角齿轮。
2. 选择「自定义市场」，填写 `dark-hxx/CLI-Manager-plugins`。
3. 签名来源选择「官方签名」，点击「测试连接」，通过后保存。
4. 在「插件市场」安装插件。已安装且签名一致的版本可直接检查更新。

不需要开启开发者模式。仅填写仓库名即可，不要填写单个插件包或索引的下载链接。

## 分发约定

- [在线索引](https://github.com/dark-hxx/CLI-Manager-plugins/releases/download/plugin-store-v2/index.json)：固定标签 `plugin-store-v2` 的签名目录。
- [插件快照](https://github.com/dark-hxx/CLI-Manager-plugins/releases)：按目录中的标签下载对应的 `.fdplug` 文件。插件预发布不作为桌面应用更新。
- 桌面端会核验目录签名、包签名、大小和摘要。请勿跳过校验或公开签名私钥。

## 插件源码

`plugins/<插件 ID>/` 放置插件源码，`plugin.json` 为清单，`locales/` 放翻译，`payload/` 放静态数据。`marketplace/catalog.json` 明确列出参与市场发布的插件。构建、签名及发布脚本统一放在 `marketplace/`，不与插件源码混放。当前发布器只接受 universal 的 resource/declarative 插件，不构建或执行原生程序。

| 插件 | 类型 | 说明 | 主程序要求 |
| --- | --- | --- | --- |
| [对话模式](plugins/cli-manager.conversation/plugin.json) `cli-manager.conversation` | 声明式，通用 | 用对话界面查看和操作正在运行的 Claude Code、Codex 与 Antigravity CLI 终端，可随时切回终端 | 支持 `terminal.conversation.v1` |
| [内置主题](plugins/cli-manager.themes/plugin.json) `cli-manager.themes` | 资源，通用 | Claude 浅色与深色，以及原有 24 套配色，都带有配套终端颜色 | 支持 `ui.themes.v1` |

两个插件也内置在主程序中。第三方来源与许可见 [THIRD-PARTY.txt](THIRD-PARTY.txt)。上架需要兼容相应能力的主程序；市场签名不替代兼容性验收。

## 本地离线验证

需要 Python 3.11+ 与 `cryptography`。在仓库根目录执行：

```powershell
python -I -B marketplace/test_store.py
python -I -B marketplace/store.py build --target universal --output target/store-build
python -I -B marketplace/store.py sign --input target/store-build --output target/store-demo --run-id 123 --attempt 1 --serial 1001 --demo
```

`--demo` 会生成临时密钥，只用于演练；演练包不能发布到官方市场。以上步骤不会连接 GitHub 或上传任何文件。正式工作流会在签名前下载并验签当前 `plugin-store-v2` 索引，把本轮未重建的旧条目和撤销记录保留到新索引；旧插件包不重新构建，只上传本轮新包。

## 正式发布的安全前置

Actions 目前仅支持手动触发，后续确认后再考虑启用自动触发；默认只构建、校验和临时密钥演练。实际发布前必须由维护者单独确认官方公钥及其对应私钥仍可用，并在仓库中配置 `CLI_MANAGER_PLUGIN_PUBLIC_KEY`、`PLUGIN_STORE_REPOSITORY=dark-hxx/CLI-Manager-plugins`、受保护的 `plugin-release` / `plugin-publish` Environment 和相应审批者。私钥只允许保存在受保护的 `plugin-release` Environment secret `PLUGIN_STORE_PRIVATE_KEY`。发布器只面向当前 `dark-hxx/CLI-Manager-plugins` 的现有 `plugin-store-v2` 索引：必须先读取并验签当前索引，序号由当前 serial 加一，未重新构建的旧条目与撤销记录都保留。旧插件包不重打包，只发布本次新增包。`bootstrap` 被关闭；其他仓库来源暂不兼容。
