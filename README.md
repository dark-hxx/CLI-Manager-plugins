# CLI-Manager 插件市场

这里放官方插件的源码，也是插件市场的发布仓库。没有后台服务：GitHub Actions 打包、签名，插件包放在 [Releases](https://github.com/dark-hxx/CLI-Manager-plugins/releases)。

> **想发布自己的插件？** 不用提交到这里。放在你自己的 GitHub 仓库，发一个 Release，再加上 `cli-manager-plugin` 这个 topic 就会被收录，见[投稿说明](community/README.md)。

桌面程序默认使用这个市场，在「设置 → 插件 → 插件市场」安装和更新，不用另外设置。

## 目录

```
plugins/<插件 ID>/   官方插件源码：plugin.json 清单，locales/ 翻译，payload/ 静态数据
community/          第三方插件的投稿说明、批准和屏蔽名单
marketplace/        打包、签名、发布和扫描工具
```

| 官方插件 | 类型 | 说明 | 主程序要求 |
| --- | --- | --- | --- |
| [内置主题](plugins/cli-manager.themes/plugin.json) `cli-manager.themes` | 资源，通用 | Claude 浅色与深色，以及原有 24 套配色，都带有配套终端颜色 | 支持 `ui.themes.v1` |

内置主题也随主程序附带。第三方来源与许可见 [THIRD-PARTY.txt](THIRD-PARTY.txt)。

## 发布官方插件

1. 修改 `plugins/` 下的源码，升高 `plugin.json` 的 `version`，提 PR。新插件还要加进 `marketplace/catalog.json`。
2. 自动检查通过后合并到 `main`。
3. 在 Actions 的 **Release official plugins** 里批准这次发布，随后自动签名、上传并更新目录。

已发布的版本不能改内容，忘记升版本号时发布会停下来。要撤回某个版本，把它加进 `marketplace/revoked.json`。

目前只接受不含可执行程序的官方插件（资源和声明式）。密钥、首次设置和目录格式见[发布工具](marketplace/README.md)。
