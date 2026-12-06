# Falconest Doc Ops 运维后台

## 启动

```powershell
.\start-admin.ps1 -Open
```

默认地址：

- Web：`http://127.0.0.1:3001/`
- OpenAPI：`http://127.0.0.1:8790/docs`

脚本只终止它自己启动的 Web 和 API 进程。运行日志写入
`web-admin/.runtime/`。

## 本地模式

未配置 MySQL 或 OSS 时，后台仍然可以：

- 汇总 `data/runs/` 和 `validation/reports/`；
- 展示框架 manifest、GPU、磁盘、升级检查报告；
- 上传 PDF 或图片并调用本地统一转换 CLI；
- 取消、重试本地任务；
- 对 2–8 个同源运行结果生成对比报告；
- 安全查看 JSON、Markdown、HTML 和验证产物。

本地任务状态保存在 `data/admin/admin.sqlite3`。识别任务按单并发执行，
管理服务异常重启时不会把旧的 `RUNNING` 任务伪装成成功。

## 分布式模式

参考 `config/admin.env.example` 注入 RDS 和 OSS 环境变量后，新建任务时可以
选择“OSS + MySQL 分布式任务”。提交顺序固定为：

1. API 接收并校验文件；
2. 上传到 `documents/{tenant_id}/{job_id}/input/`；
3. OSS `HEAD` 验证对象大小；
4. 使用幂等键写入 MySQL `jobs`；
5. Worker 按现有租约协议抢单。

Web 页面不持有 AccessKey、数据库密码或模型凭据。云端连接失败时，页面保留
本地数据，并明确显示连接未配置或离线。

## 管理操作边界

后台允许提交、取消、重试、查看结果和生成对比报告。以下操作故意不提供：

- 删除模型或历史数据；
- 安装新框架；
- 修改 `frameworks.<name>.current`；
- 自动推广候选版本；
- 在识别时调用外部 OCR/VLM API。

版本页面仅读取 `monitor-framework-upgrades` Skill 生成的版本检查和基准报告。

## 安全

- API 固定监听 `127.0.0.1`。
- 浏览器写操作只允许来自 `127.0.0.1:3001` 或 `localhost:3001`。
- 产物下载必须位于目标运行目录内，拒绝 `..` 路径穿越。
- 可选设置 `FALCONEST_ADMIN_TOKEN`，为管理 API 写操作增加 Bearer Token。
- RDS 使用 SSL，OSS 优先使用最小权限 STS。

## 刷新频率

- 任务：10 秒；
- Worker：30 秒；
- Worker 离线判断仍以数据库十分钟心跳规则为准；
- 页面请求失败时保留最后一次成功数据，不显示假成功。
