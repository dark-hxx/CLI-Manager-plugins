# 发布工具

| 文件 | 作用 |
| --- | --- |
| `catalog.json` | 参与发布的官方插件；原生插件在 `targets` 里列出平台 |
| `revoked.json` | 撤销的官方插件版本，只能增加 |
| `official.pub`、`community.pub` | 两份目录的公钥，和主程序 `packaging/` 里的必须一致 |
| `store.py` | 打包、签名、验证目录；原生插件只能在对应系统上打包 |
| `notices.py` | 生成原生插件的依赖许可清单 |
| `publish.py` | 上传插件包，更新目录 |
| `scan.py` | 查找第三方插件，生成社区目录 |
| `page.py` | 把两份目录做成网页 |
| `github.py` | 调用 GitHub 的几个函数 |
| `validation.py` | 清单校验，与主仓库 `plugin-sdk/validation.py` 保持相同 |

## 两份目录

| | 官方 | 社区 |
| --- | --- | --- |
| 固定 Release | `plugin-store-v3` | `plugin-community-v3` |
| `dist` 分支副本 | `official/index.json` | `community/index.json` |
| 插件包 | 本仓库的 `plugins-<运行编号>-<次数>` | 作者自己的 Release |
| 签名 | 目录和插件包都由官方私钥签名 | 社区私钥签名目录，并在目录里附上每个清单的签名 |
| 发布 | 合并后等人批准 | 扫描到变化就自动更新 |

目录是一个 JSON：`payload` 是 Base64 编码的内容，`signature` 是对它的 Ed25519 签名。内容如下：

```json
{
  "schema": 3,
  "channel": "community",
  "serial": 12,
  "entries": [{
    "manifest": {}, "tag": "v1.0.0", "asset": "alice.nord-theme-1.0.0-universal.fdplug",
    "sha256": "…", "size": 7087,
    "repository": "alice/nord-theme", "owner": 1, "signature": "…"
  }],
  "revoked": [{"id": "alice.nord-theme", "version": "0.9.0"}]
}
```

`repository`、`owner`、`signature` 只出现在社区目录。`serial` 每次加一，程序会拒绝比见过的更旧的目录，也会拒绝撤销记录变少的目录。

以后可以在条目里增加字段：桌面程序会跳过看不懂的条目，其余照常显示。旧版程序使用的 `plugin-store-v2` 由原来的脚本维护，这里不写它。

## 原生插件

`windows-latest` 编译程序，`ubuntu` 合并所有包并算出摘要，审批后才签名。签名任务不编译，也不运行插件里的程序。

每次编译出的程序不完全相同，不能靠重新编译来核对。所以包里有一份 `source.sha256`，是插件目录所有文件的摘要：签名前核对它与仓库源码一致，发布后也靠它发现「改了源码却没升版本号」。程序本身只检查文件头和构建任务给出的摘要，可信程度取决于构建任务。

## 生成密钥

需要两把 Ed25519 私钥。在自己的电脑上用 Git Bash 或终端执行，不要放进仓库：

```bash
mkdir -p ~/clim-plugin-keys && cd ~/clim-plugin-keys
for name in official community; do
  openssl genpkey -algorithm ed25519 -out $name.pem
  openssl pkey -in $name.pem -outform DER | tail -c 32 | base64 > $name.key
  openssl pkey -in $name.pem -pubout -outform DER | tail -c 32 | base64 > $name.pub
done
cat official.pub community.pub
```

`.pem` 和 `.key` 是私钥，请另存一份离线备份：GitHub 的 Secret 存进去后读不出来，丢了只能换公钥并重新发布主程序。`.pub` 是公钥，可以公开。

## 首次设置

需要仓库管理员：

1. Settings → Environments 新建 `plugin-release`：设置 Required reviewers，部署分支只允许 `main`，加入 Secret `PLUGIN_STORE_PRIVATE_KEY`，内容是 `official.key`。
2. 新建 `plugin-community`：不设审批人，部署分支只允许 `main`，加入 Secret `PLUGIN_COMMUNITY_PRIVATE_KEY`，内容是 `community.key`。
3. 把两个公钥写进 `marketplace/official.pub` 和 `marketplace/community.pub`，并同步到主程序的 `packaging/market.pub` 和 `packaging/community.pub`。
4. Settings → Secrets and variables → Actions → Variables 加入 `PLUGIN_COMMUNITY=true`，开始扫描第三方插件。
5. 想要网页时，Settings → Pages 的 Source 选 GitHub Actions，再加入变量 `PLUGIN_SITE=true`。

私钥也可以用命令放进去：

```bash
gh secret set PLUGIN_STORE_PRIVATE_KEY --repo dark-hxx/CLI-Manager-plugins --env plugin-release < official.key
gh secret set PLUGIN_COMMUNITY_PRIVATE_KEY --repo dark-hxx/CLI-Manager-plugins --env plugin-community < community.key
```

## 本地验证

需要 Python 3.11+ 和 `cryptography`，不需要私钥。签名要求所有平台的包都在，所以完整流程要在 Windows x64 上跑，并装好 Rust；首次编译会下载依赖：

```bash
python -I -B marketplace/test_store.py
python -I -B marketplace/test_scan.py
python -I -B marketplace/store.py build --output target/unsigned
python -I -B marketplace/store.py build --target windows-x64 --output target/unsigned-windows
cp target/unsigned-windows/*.fdplug target/unsigned/
python -I -B marketplace/store.py sign --input target/unsigned --output target/demo --run-id 1 --attempt 1 --demo
```
