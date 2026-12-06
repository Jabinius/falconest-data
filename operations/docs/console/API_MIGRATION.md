# 管理 API 迁移

控制台现在优先使用 `GET /api/v1/console/summary` 和白名单文档接口 `GET /api/v1/docs`、`GET /api/v1/docs/{document_id}`。

以下旧管理接口不再作为生产 API 暴露：

- `/api/v1/overview`
- `/api/v1/benchmarks`
- `/api/v1/evaluations`
- `/api/v1/validation`
- `/api/v1/upgrades`
- `/api/v1/settings`
- `/api/v1/rankings/top20`
- `/api/v1/frameworks`
- `/api/v1/runtime/tools`
- `/api/v1/research/*`

上传、任务、产物、profile、Worker、comparison 和 `/health` 接口保持兼容。历史 JSON、实验产物和报告文件不删除，研究脚本继续作为离线工具使用。

