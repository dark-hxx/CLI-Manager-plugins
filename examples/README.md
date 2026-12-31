# 示例插件

可以直接复制去改的插件。它们只作示范，不会发布到插件市场。

| 示例 | 类型 | 示范了什么 |
| --- | --- | --- |
| [theme](theme) 落日主题 | 资源 | 浅色只写三种必填颜色；深色把界面、代码高亮和终端颜色都写全 |
| [work-status](work-status) 工作状态 | 声明式 | 开关设置、状态栏文字、插件卡片按钮、命令面板、终端右键菜单、弹出提示 |

两个示例都带中文翻译，见各自的 `locales/zh-CN.json`。`payload/main.json` 是清单里 `entry` 指定的入口文件，这两种类型用不到内容，留空对象即可。

## 用示例开始

在本仓库的上一级目录执行：

```bash
git clone --depth 1 -b clim-gpui https://github.com/dark-hxx/CLI-Manager.git
cp -r CLI-Manager-plugins/examples/theme my-theme
```

然后修改 `my-theme/plugin.json`：

- `id` 改成 `<你的 GitHub 用户名>.<名称>`，全部小写。
- `name`、`description`、`version`，以及 `meta` 里的 `author`、`repository`。
- `locales/zh-CN.json` 里的名称和说明。

检查并打包：

```bash
python CLI-Manager/plugin-sdk/plugin.py check my-theme
python CLI-Manager/plugin-sdk/plugin.py pack my-theme --output output
```

接下来的试用和发布见[插件开发流程](../README.md#插件开发流程)。

## 原生插件

原生插件要附带一份 SDK，用命令生成最方便，每种模板都能直接编译：

| 命令里加上 | 得到什么 |
| --- | --- |
| （不加） | 普通命令和设置 |
| `--panel` | 点击按钮打开的面板 |
| `--host` | 读取主题、语言和授权状态，带下拉和数值设置 |
| `--terminal` | 自己的交互终端 |

```bash
python CLI-Manager/plugin-sdk/plugin.py init my-tool --kind native --id alice.my-tool --panel
```

实际项目可以参考 [Tap Code](https://github.com/dark-hxx/CLI-Manager/tree/clim-gpui/examples/plugins/tap-code) 和 [Mikan 桌宠](https://github.com/dark-hxx/CLI-Manager/tree/clim-gpui/examples/plugins/desktop-pet)。
