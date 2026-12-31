# 发布你自己的插件

**不用向这个仓库提 PR。** 插件放在你自己的 GitHub 仓库里，由你发布，桌面程序的「插件市场」会以你的名义列在「社区」里。

## 四步上架

1. 用主仓库的 [plugin-sdk](https://github.com/dark-hxx/CLI-Manager/tree/clim-gpui/plugin-sdk) 创建插件，在本地试好，做法见[开发流程](../README.md#插件开发流程)。
2. 把发布工作流放到你仓库的 `.github/workflows/publish.yml`：
   - 主题包、声明式插件用 [publish-data.yml](template/publish-data.yml)
   - 原生插件用 [publish-native.yml](template/publish-native.yml)
3. 推送与版本号一致的标签，例如 `v1.0.0`，等工作流建好 Release。
4. 给仓库加上 **`cli-manager-plugin`** 这个 topic（仓库首页 About 旁的齿轮）。

我们定时查找带这个 topic 的仓库，通常几小时内收录。以后只要发新的 Release，就会自动更新。

## 一个仓库放多个插件

不需要每个插件单独建仓库，topic 也只加一次。每个插件放一个目录，发布时在标签前面写上目录名，工作流就只发布这一个：

```
my-plugins/
├─ .github/workflows/publish.yml
└─ plugins/
   ├─ nord-theme/plugin.json     推送标签 nord-theme-v1.0.0
   └─ quick-notes/plugin.json    推送标签 quick-notes-v0.3.0
```

- 目录不叫 `plugins` 时，改工作流里的 `MANY`。插件和别的项目放在同一个仓库也可以用这种方式。
- 每个插件按自己的 ID 单独收录，取版本最高的一个。其他插件或项目发布新版本，不影响已经收录的插件。
- 原生插件和其他类型放在同一个仓库时，两个模板各放一份，并在各自的 `tags` 里只写自己的目录名，例如 `nord-theme-v*`，免得互相触发。

## 收录条件

| 项目 | 要求 |
| --- | --- |
| 仓库 | 公开，不是 fork，没有归档 |
| Release | 正式发布，不是草稿或 Pre-release；标签只用字母、数字和 `. _ -` |
| 插件 ID | 以你的 GitHub 用户名开头，全部小写，例如 `alice.nord-theme` |
| 插件包 | SDK 打出的 `.fdplug`，文件名不要改，不要签名，不超过 32 MiB |
| 版本 | 已发布的版本不能替换内容，有改动就升版本号 |

**原生插件**能以用户的权限运行，所以多两个条件：

- 必须带 GitHub 构建证明，用上面的模板就会自动生成。
- 第一次发布后会自动开一个 Issue，等维护者看过源码再收录。批准以后的更新不用再等。

## 没有被收录？

打开 [Scan community plugins](https://github.com/dark-hxx/CLI-Manager-plugins/actions/workflows/scan.yml) 最近一次运行，摘要里会写明每个仓库没有收录的原因。

## 下架

去掉 topic、删除 Release 或归档仓库，下次扫描就会移出目录。发现恶意或侵权的插件，请在本仓库提 Issue。

---

## 维护者

- [approved.json](approved.json)：批准的原生插件仓库。`id` 是仓库的数字编号，防止仓库改名后被别人冒用；`plugins` 列出不以用户名开头的插件 ID，只在有必要时填写。
- [blocked.json](blocked.json)：`repositories` 里的仓库不再收录；`revoked` 里的版本会在用户刷新目录后停用。撤销记录只能增加，不能删除。
- 修改这两个文件并合并到 `main` 后，会立即重新扫描。
