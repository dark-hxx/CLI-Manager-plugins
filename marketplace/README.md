# 市场目录与发布工具

- `catalog.json`：本仓库负责构建和发布的插件源码清单。
- `revoked.json`：撤销记录；正式更新时必须包含当前线上索引已有的全部记录。
- `store.py`：清单验证、universal 包构建、签名和索引生成。
- `validation.py`：与主仓库 `plugin-sdk/validation.py` 同步的 SDK 清单校验实现。
- `publish.py`：只发布到 `dark-hxx/CLI-Manager-plugins` 的 v2 Release。
- `test_store.py`：不联网的校验、签名和发布保护测试。

运行命令从仓库根目录执行，见 [主 README](../README.md)。

## 保留当前市场条目

签名器可接受一份已验签的当前索引，并将其内本次未重新构建的条目按原始索引内容保留：

```powershell
python -I -B marketplace/store.py sign `
  --input target/store-build `
  --output target/store-demo `
  --run-id 123 --attempt 1 --serial 9001 --demo `
  --previous-index previous-index.json `
  --previous-public-key previous-public-key.txt
```

索引和公钥应通过受信渠道取得；不要只根据未验签下载结果做正式签名。当前市场包进入新索引时保留原 Release tag、原资产名、原 SHA-256、大小和 manifest，不重新构建旧包。发布器只把当前 run 新构建的包上传到新快照 Release，最后更新固定索引。

正式工作流在签名阶段下载并验签当前固定索引，之后才生成含“旧条目 + 本次新包”的候选索引。新索引 serial 从已验签的当前索引 serial 加一，确保仓库迁移后也能继续递增；撤销记录不能减少。`bootstrap` 已在发布器中禁用；本阶段不接入其他仓库。
