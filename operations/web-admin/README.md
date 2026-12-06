# Falconest Doc Ops

Falconest 本机文档转换运维后台。页面只连接 `127.0.0.1` 上的管理 API，
不直接访问 MySQL、OSS 或框架密钥。

从项目根目录启动：

```powershell
.\start-admin.ps1 -Open
```

- Web：`http://127.0.0.1:3001/`
- API 文档：`http://127.0.0.1:8790/docs`

前端每 10 秒刷新任务，每 30 秒刷新 Worker。API 不可用时，页面保留最后一次
成功数据并显示离线告警。

## 开发

```powershell
.\scripts\admin-api.ps1
cd .\web-admin
pnpm dev -- --host 127.0.0.1 --port 3001
```

本地 API 地址可通过 `.env.local` 中的
`NEXT_PUBLIC_ADMIN_API_URL` 修改。不要把 MySQL、OSS 或管理员令牌放进前端环境变量。

## 边界

- 支持提交、取消、重试、本地运行对比和查看产物。
- 框架安装、模型删除、清理历史数据和稳定版本切换不在 Web 中执行。
- 未配置 MySQL/OSS 时保持本地模式，不生成虚假云端数据。
