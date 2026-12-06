# 文档解析能力与 Worker 3.0.1 对齐说明

这份说明是网页上传链路的能力边界。它不把“已登记”“本机可运行”和“生产可选”混为一谈。

## 单一能力来源

`pipeline/frameworks/registry.json` 与每个版本的 `manifest.json` 是唯一事实来源。解析配置的稳定 ID 为：

```text
{framework}-{framework_version}-{mode}
```

例如 `mineru-3.4.4-hybrid-high`。`pipeline/capabilities.py` 将同一份 manifest 投影成：输入/输出类型、公式/表格/图片/布局能力、资源摘要、模型完整性摘要、状态和 3.0.1 输出协议版本。Worker heartbeat 的 `capabilities.profiles` 与网页目录都使用这个投影。

## 当前生产候选层级

| 层级 | 当前版本 | 可选模式 | 说明 |
|---|---|---|---|
| stable | MinerU 3.4.4 | `hybrid-high`, `vlm-engine`, `pipeline-ocr` | 混合图文、公式和表格的主力 GPU 路径 |
| stable | Docling 2.114.0 | `standard-accurate`, `standard-fast`, 以及 CPU/CUDA 变体 | 结构化文档和较低资源预算的补充路径 |
| stable | PaddleOCR-VL 3.4.0 | `paddle-vl` | 视觉 OCR/VLM 补充路径；离线容器 |
| candidate | Docling 2.115.0 | 与 2.114.0 相同 | 需隔离评测后再提升 |
| candidate | PaddleOCR-VL 3.7.0 | `paddle-vl`, `paddle-vl-vllm`, `paddle-vl-vllm-cpu-layout` | 已登记但不自动进入生产选择 |
| experimental/development | OpenDataLoader、原生 PDF、RapidOCR、组合路由等 | 见 manifest | 用于实验、回退和诊断，不冒充稳定质量 |

`published=true` 只对 manifest 的 `status=stable` 成立；网页默认只应展示 `published=true` 且 `availability=AVAILABLE` 的 profile。候选和实验 profile 可通过能力 API 查看，但必须显式选择并保留证据。

## Worker 对齐规则

- Worker 配置采用协议 2.0，输出固定为 `3.0.1`。
- Worker 仅领取配置中列出的 profile，并在本地 doctor 与模型完整性检查均通过时宣告 `ready=true`。
- 网站数据库通过 `worker/migrations/005_execution_profile_catalog_3_0_1.sql` 发布 stable profile；Worker heartbeat 之外还要满足数据库 profile enabled 且输出版本为 3.0.1。
- `profile_id` 必须与 `framework + framework_version + mode` 的规范拼接完全一致；不一致的任务在下载前拒绝。
- `execution_options` 当前必须是空对象，网页不能提交自由命令行或远端服务参数。
- 成功发布仍是 6 个固定对象：`document.json`、`document.md`、`document.txt`、`document.html`、`validation.json`、`debug.zip`，最后上传 `result-manifest.json` 作为提交标记。
- local profile 禁止联网；online profile 不进入默认 Worker 和官方排名。

## 网页接口

能力查询：

```http
GET /api/document-processing/profiles?input_type=pdf
```

该接口默认只返回 `published=true` 的 stable profile；运维排查候选和实验版本时显式增加 `include_candidates=true`。

兼容入口仍保留 `/api/v1/frameworks`、`/api/v1/runtime/tools` 和 `/api/v1/jobs`。网页上传提交可以继续使用 multipart 表单，同时附带 `profile_id`；服务端会重新按 registry 校验并覆盖不可信的框架/版本/模式字段。

协议语义的状态、取消、重试、产物查询也提供 `/api/document-processing/jobs/...` 兼容路径。浏览器不接触 MySQL、OSS 或 Worker 凭据；分布式结果必须以 3.0.1 `result-manifest.json` 为准。

## 选择建议

网页端不要把所有已登记工具都当作“同等可用”。先按输入类型过滤，再按 `published`、`availability`、`ready` 过滤；默认选择 stable 中标记 `recommended=true` 的 profile。复杂公式/图文 PDF 优先 MinerU `hybrid-high`，资源受限或结构补充可选 Docling，视觉残差再使用 PaddleOCR-VL。任何 `NEEDS_REVIEW` 都必须保留原始证据，不得在网页层改写为成功。
