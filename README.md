# CLI-Manager 插件市场

这里分发 CLI-Manager 桌面版的已签名插件目录与安装包，不需要单独部署后台。

## 接入

1. 在支持市场源配置的桌面版中打开「设置 → 插件」，点击右上角齿轮。
2. 选择「自定义市场」，填写 `dark-hxx/CLI-Manager-plugins`。
3. 签名来源选择「官方签名」，点击「测试连接」，通过后保存。
4. 在「插件市场」安装插件。已安装且签名一致的版本可直接检查更新。

不需要开启开发者模式。仅填写仓库名即可，不要填写单个插件包或索引的下载链接。

## 分发约定

- [在线索引](https://github.com/dark-hxx/CLI-Manager-plugins/releases/download/plugin-store-v2/index.json)：固定标签 `plugin-store-v2` 的签名目录。
- [插件快照](https://github.com/dark-hxx/CLI-Manager-plugins/releases)：按目录中的标签下载对应的 `.fdplug` 文件。用于插件分发的预发布版本不作为桌面应用更新。
- 桌面端会核验目录签名、包签名、大小和摘要。请勿跳过校验或公开签名私钥。
