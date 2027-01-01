# CLI-Manager 插件市场

这里放官方插件的源码，也是插件市场的发布仓库。没有后台服务：GitHub Actions 打包、签名，插件包放在 [Releases](https://github.com/dark-hxx/CLI-Manager-plugins/releases)。

> **想发布自己的插件？** 不用提交到这里。放在你自己的 GitHub 仓库，发一个 Release，再加上 `cli-manager-plugin` 这个 topic 就会被收录，见[开发流程](#插件开发流程)和[投稿说明](community/README.md)。

桌面程序默认使用这个市场，在「设置 → 插件 → 插件市场」安装和更新，不用另外设置。

## 目录

```
plugins/<插件 ID>/   官方插件源码：plugin.json 清单，locales/ 翻译，payload/ 静态数据；原生插件另有 Rust 源码
examples/           示例插件，可以复制去改，不会发布到市场
community/          第三方插件的投稿说明、批准和屏蔽名单
marketplace/        打包、签名、发布和扫描工具
```

| 官方插件 | 类型 | 说明 | 主程序要求 |
| --- | --- | --- | --- |
| [内置主题](plugins/cli-manager.themes/plugin.json) `cli-manager.themes` | 资源，通用 | Claude 浅色与深色，以及原有 24 套配色，都带有配套终端颜色 | 支持 `ui.themes.v1` |
| [局域网远程](plugins/fardock.clim-remote/plugin.json) `fardock.clim-remote` | 原生，Windows x64 | 在局域网内连接另一台电脑，使用它的项目、终端和对话 | 支持 `remote.workspace.v1` |

内置主题也随主程序附带。第三方来源与许可见 [THIRD-PARTY.txt](THIRD-PARTY.txt)；原生插件的依赖许可放在各自的 `payload/THIRD-PARTY.txt`，随插件包分发。

## 插件开发流程

官方插件和第三方插件的开发方法相同，只在第 6 步发布时不同。

### 1. 选择类型

| 类型 | 能做什么 | 需要准备 |
| --- | --- | --- |
| `resource` 资源 | 主题配色 | Python 3.11+ |
| `declarative` 声明式 | 命令、菜单、状态栏、开关设置，点击后显示提示或切换开关 | Python 3.11+ |
| `native` 原生 | 运行自己的程序，可以做面板、终端、后台服务 | Python 3.11+ 和 Rust |

能用前两种实现就不要用原生：它们不含可执行程序，一个包通用所有平台，上架也不用等批准。

### 2. 创建工程

```bash
git clone --depth 1 -b clim-gpui https://github.com/dark-hxx/CLI-Manager.git
python CLI-Manager/plugin-sdk/plugin.py init nord-theme --kind resource --id alice.nord-theme
```

`--id` 是插件的唯一标识，全部小写，发布后不要再改。第三方插件必须以自己的 GitHub 用户名开头，例如 `alice.nord-theme`；`cli-manager.` 开头的留给官方。

也可以不用 `init`，直接复制一份[示例插件](examples)来改。生成的工程：

```
nord-theme/
├─ plugin.json   清单：名称、版本、类型、提供的功能
├─ payload/      随插件附带的静态文件（原生插件按需添加）
├─ locales/      翻译，可选：zh-CN.json、en-US.json
└─ src/ sdk/     只有原生插件才有
```

### 3. 编写

主要是修改 `plugin.json`。下面是一个完整的主题插件，只写三种必填颜色，其余由程序推算：

```json
{
  "id": "alice.nord-theme",
  "name": "Nord 极光",
  "version": "0.1.0",
  "type": "resource",
  "apiVersion": 1,
  "entry": "main.json",
  "description": "冷色调的深色主题。",
  "permissions": [],
  "requires": ["ui.themes.v1"],
  "meta": {
    "author": "Alice",
    "category": "appearance",
    "icon": "palette",
    "license": "MIT",
    "repository": "https://github.com/alice/nord-theme",
    "changelog": "首次发布。"
  },
  "contributes": {
    "themes": [{
      "id": "nord-dark",
      "title": "Nord 极光",
      "appearance": "dark",
      "colors": {"background": "#2e3440", "text": "#eceff4", "primary": "#5e81ac"}
    }]
  }
}
```

全部字段见[本地插件说明](https://github.com/dark-hxx/CLI-Manager/blob/clim-gpui/docs/本地插件.md)，原生插件的接口见 [SDK 说明](https://github.com/dark-hxx/CLI-Manager/blob/clim-gpui/plugin-sdk/README.md)。可以运行的例子见[示例插件](examples)：一个主题，一个带状态栏和菜单的声明式插件。

### 4. 检查和打包

```bash
python CLI-Manager/plugin-sdk/plugin.py check nord-theme
python CLI-Manager/plugin-sdk/plugin.py pack nord-theme --output output
```

`check` 会指出清单里的错误，例如字段写错、文字和背景对比度太低。`pack` 生成 `output/alice.nord-theme-0.1.0-universal.fdplug`。原生插件只能在对应的系统上打包，另外可以用 `smoke` 命令试运行。

### 5. 在本机试用

1. 打开桌面程序「设置 → 插件 → 本地安装 → 安装插件包…」，选择刚才的 `.fdplug`。
2. 确认安装，然后启用。主题会出现在「设置 → 主题商店」。
3. 要改了再试，先升高 `version` 再打包安装；想用同一个版本号，要先卸载旧的。

原生插件没有签名，需要先在「本地安装 → 开发者与信任…」打开开发者模式。

### 6. 发布

| | 第三方插件 | 官方插件 |
| --- | --- | --- |
| 源码放哪里 | 自己的 GitHub 仓库 | 本仓库 `plugins/<插件 ID>/` |
| 怎么发布 | 放入[发布工作流](community/template)，推送 `v0.1.0` 这样的标签，再给仓库加上 `cli-manager-plugin` topic | 提 PR，见下面的[发布官方插件](#发布官方插件) |
| 谁打包 | 自己仓库的 GitHub Actions | 本仓库的 GitHub Actions |
| 多久能看到 | 通常几小时内；原生插件第一次要等维护者批准 | 合并并批准后几分钟 |

第三方插件的详细步骤和收录条件见[投稿说明](community/README.md)。

### 7. 发布新版本

修改内容，升高 `plugin.json` 的 `version`，在 `meta.changelog` 写明改了什么，然后按第 6 步再发布一次。原生插件的 `Cargo.toml` 版本号要一起改。用户在「插件 → 已安装」检查更新时就能看到。

**已发布的版本不能替换内容**，哪怕只改一个字也要升版本号，否则新内容不会上架。

## 发布官方插件

1. 修改 `plugins/` 下的源码，升高 `plugin.json` 的 `version`，提 PR。新插件还要加进 `marketplace/catalog.json`。
2. 自动检查通过后合并到 `main`。
3. 在 Actions 的 **Release official plugins** 里批准这次发布，随后自动签名、上传并更新目录。

已发布的版本不能改内容，忘记升版本号时发布会停下来。要撤回某个版本，把它加进 `marketplace/revoked.json`。

原生官方插件还要注意：

- 在 `catalog.json` 里写明平台，例如 `{"targets": ["windows-x64"]}`。目前工作流只构建 `windows-x64`。
- `Cargo.toml`、`Cargo.lock` 和 `plugin.json` 的版本号一起改。
- `sdk/` 是主仓库 `plugin-sdk` 的副本，接口变化时同步过来。
- 依赖有变化时运行 `python marketplace/notices.py plugins/<插件 ID>` 更新许可清单，否则打包会停下来。
- 插件目录里的任何文件改了都算新内容，必须升版本号。

密钥、首次设置和目录格式见[发布工具](marketplace/README.md)。
