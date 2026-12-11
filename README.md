# Falconest 本地文档算力节点

本项目把 PDF/图片识别拆成可替换的本地框架、统一文档格式、质量验证和 OSS Worker。生产识别不调用外部 OCR/VLM API。

## 当前框架

| 框架 | 固定版本 | 运行方式 | 默认模式 |
|---|---:|---|---|
| MinerU | 3.4.4 | Windows CUDA 虚拟环境 | `hybrid-high` |
| Docling | 2.114.0 | Windows CUDA 虚拟环境 | `standard-accurate` |
| PaddleOCR-VL | 3.4.0 / VL-1.5 | 官方 NVIDIA 离线容器 | `paddle-vl` |

框架版本和当前指针由 `frameworks/registry.json` 管理。模型必须已下载到本地或包含在离线镜像中。

> 官方 `paddleocr3.4-nvidia-gpu-offline` 镜像实际包含 PaddleOCR 3.4.0 和
> PaddleOCR-VL-1.5；并不存在对应的 3.4.1 离线标签。本项目按镜像内真实版本登记，
> 不把它伪装成 3.4.1/1.6。

PaddleOCR 3.7.0 / VL-1.6 已作为隔离候选通过 vLLM 完成 14 页开发集测试，
但质量为 134/191（70.16%），低于 Infinity-Parser2-Flash 基础结果的
169/191（88.48%）和当前 Falconest 保守公式修复流水线的
173/191（90.58%）。在此基础上增加不读取 Gold、且不改变可见文字的保守
表格语义修复后，当前开发集最佳达到 176/191（92.15%），表格 31/31；
因此 PaddleOCR-VL 候选尚未提升为 `frameworks/registry.json` 的稳定版本。
完整同条件指标见本地运维后台“工具评测”页。

剩余 15 个官方失败项已逐项对照 300 DPI 源页审计：8 项为 Gold 错标、
2 项为“基准要求删除页眉、项目目标要求保留全部可见内容”的目标冲突、
1 项同时包含 Gold 与模型错误，4 项为纯模型错误；其中 1 项另有判分阈值
边界异常。人工审计不改写官方 176/191 分数，也不触碰冻结 holdout。

GLM-OCR 0.9B 固定 revision 的 11 个本地文件已逐一通过 SHA-256；直接
Transformers 整页模式在 300 DPI 下完成 14/14 页，耗时 543.43 秒、峰值
显存 8.59 GB、非法 UTF-8 为 0。该模式主要输出平面文本，不等同于官方
PP-DocLayout-V3 两阶段流水线。其事实评估有 48 个数学判分器错误，因此
失败闭合的 103/191 不可横比，已从排名和 oracle 排除。进一步对古籍页
26 个公式框运行 `Formula Recognition:`，得到 2 个保守 `&c` 修复候选；
但复评仍被 24 个 Playwright/Node 沙箱错误阻断，故未提升为当前最佳。

OmniDocBench v1.7 固定开发集已完成 MinerU 3.4.4 `hybrid-high`
70/70 页预测。主运行的 4 个 Windows 长路径失败被完整保留，随后以字节哈希
不变的短输入名和短工作根恢复 4/4；预测工件缺失 0、非法 UTF-8 0。官方
评测镜像已锁定并通过 48/48 个自检，但当前沙箱无 Docker API 权限，因此
官方文本、公式、表格和阅读顺序分数尚未生成。70/70 是运行完整性，不是
准确率。审计见
`benchmarks/reports/omnidocbench-dev-mineru-baseline-analysis-20260730.md`。

## 安装与数据恢复

新机器按锁文件恢复环境，不必保留本机虚拟环境：

```powershell
pwsh -ExecutionPolicy Bypass -File .\recovery\restore.ps1 -Component core
pwsh -ExecutionPolicy Bypass -File .\recovery\restore.ps1 -Component mineru-3.4.4
```

Docling、OpenDataLoader 和评测器分别按 `recovery/RECOVERY.md` 里的组件名恢复。Python 依赖版本在 `pyproject.toml` 和 `recovery/locks/`；前端依赖由 `operations/web-admin/package.json` 与 `pnpm-lock.yaml` 固定。

实验结果与模型权重不在源码克隆内。连接存档盘后，用 `recovery/restore-data.ps1 -ArchiveRoot <归档根目录>` 恢复模型、评测数据和运行结果。模型版本与 SHA-256 清单见各框架的 `manifest.json` / `model-integrity.json`。私有 `.env`、Worker 配置和管理凭据不会上传到 GitHub。
## 转换

```powershell
.\scripts\convert.ps1 `
  -Framework mineru `
  -Mode hybrid-high `
  -Input .\data\input\local\sample.pdf
```

每次转换生成独立运行目录：

```text
data/runs/<run-id>/
├── run.json
├── document.json
├── document.md
├── document.txt
├── document.html
├── assets/
├── raw/
├── logs/
└── validation/
    ├── report.json
    ├── report.md
    └── report.html
```

HTML 使用随结果复制的本地 KaTeX，不访问 CDN。`document.json` 是事实层；
`blocks[].natural_language` 是不覆盖事实的自然语言层；`document.md` 保留公式、
表格和图片资源，`document.txt` 输出适合复制与 LLM 输入的自然语言转录。
无法保守描述的公式或图片会保留原始事实并标记 `requires_review=true`。
`raw/` 保留框架原始结果。

当前开发集实验还提供独立的逐页“PDF 原貌”层：先核对源 PDF SHA-256，再用
本地 PDFium 固定 DPI 渲染页面并记录每页 PNG SHA-256；HTML 将原貌图与下方
可编辑、可分段复制的语义转录明确分开。原貌层只用于视觉核对，不计入语义
事实分，不能用整页截图掩盖 OCR、公式、表格或可编辑版式错误。

当前适配器会保留各框架的富结构：

- MinerU 优先读取 `content_list_v2`，保留行内公式、图片/图表描述、题注和脚注；
- Docling 使用正文树的阅读顺序，并区分图片题注、图片内文字和模型描述；
- PaddleOCR-VL 合并全部页面的 `parsing_res_list`，保留块内容、bbox、顺序和布局置信度。

同一份验证结果还会发布到
`validation/reports/<run-id>/<pdf-id>/`，并包含原始 PDF 页面与规范化文本的并排证据图。

## 对比

同一输入运行多个模式或框架后：

```powershell
.\scripts\compare.ps1 `
  -Runs .\data\runs\<run-1>,.\data\runs\<run-2>,.\data\runs\<run-3> `
  -Gold .\benchmarks\cases\<case>\gold.json
```

只有测试案例存在人工校正文本时才计算 CER/WER、公式精确率、表格单元格准确率
和图片事实指标。框架之间的一致性不能冒充准确率。

生成可重复的原生、扫描和退化混合内容样本：

```powershell
& <bundled-python> .\benchmarks\tools\build_synthetic_corpus.py `
  --project-root .
```

同一套 Gold 可并排比较同一框架的多个模式：

```powershell
.\scripts\benchmark.ps1 `
  -Profile mineru=hybrid-high,mineru=vlm-engine,docling=standard-accurate `
  -OutputRoot .\benchmarks\runs\mode-matrix `
  -Execute
```

样本分层、真实语料覆盖矩阵和升级门槛见 `benchmarks/CORPUS.md`；
当前实测结论见 `benchmarks/CAPABILITY_ASSESSMENT.md`；
金标准格式见 `benchmarks/gold.schema.json`；19 个样本能力轴的量化缺口见
`benchmarks/reports/pdf-sample-coverage-gap-20260730.json`。

## 版本监控

项目 Skill 位于 `.agents/skills/monitor-framework-upgrades/`。它只发现和评估候选版本，
不会自动切换 `frameworks/registry.json` 的当前版本。直接检查稳定版本：

```powershell
.\.venv\Scripts\python.exe `
  .\.agents\skills\monitor-framework-upgrades\scripts\check_versions.py `
  --project-root . `
  --output .\benchmarks\reports\framework-version-check.json
```

## OSS Worker

网站和数据库使用 Compute Protocol 2.0。Worker 启动前会验证
`execution_profiles`、`jobs.profile_id` 和 `job_attempts.profile_id`，
并且只领取本机健康、配置文件允许、数据库已启用且
`output_protocol_version = 3.0.1` 的执行配置。当前 Worker 版本为
0.4.0。

如果 `falconest_worker` 账号创建于 2.0 升级之前，先由数据库管理员执行：

```text
worker/migrations/003_worker_protocol_v2_grants.sql
```

复制单文件配置模板并填写 MySQL、SSL、OSS 和节点信息：

```powershell
Copy-Item `
  .\config\worker.local.example.yaml `
  .\config\worker.local.yaml
```

检查配置、数据库 2.0 结构和本地 profile：

```powershell
.\scripts\start-worker.ps1 Check
```

后台启动、查看状态、重启和停止：

```powershell
.\scripts\start-worker.ps1 Start
.\scripts\start-worker.ps1 Status
.\scripts\start-worker.ps1 Restart
.\scripts\start-worker.ps1 Stop
```

Windows 长期后台监听推荐使用计划任务模式；它会以当前用户运行、登录后自动恢复，
并避免终端关闭时终止 Worker：

```powershell
.\scripts\start-worker.ps1 TaskStart
.\scripts\start-worker.ps1 TaskStatus
.\scripts\start-worker.ps1 TaskStop
.\scripts\start-worker.ps1 TaskUninstall
```

输出协议升级、发布和远端结果验证：

```powershell
.\scripts\migrate-output-protocol.ps1
.\scripts\publish-output-protocol.ps1
.\.venv\Scripts\python.exe -m worker.verify_remote_job --config .\config\worker.local.yaml --job-id <job-id>
```

协议 3.0.1 的不可变发布包位于
`protocols/document-processing/3.0.1/`。每个成功 attempt 在 OSS 固定产生
`document.json`、`document.md`、`document.txt`、`document.html`、
`validation.html`、根目录 `debug.zip`，以及最后上传的
`result-manifest.json`。Manifest 的 `artifacts` 只列前六项，不自引用。

运维后台对 3.0.1 执行严格 Schema 校验；历史 3.0 结果只读兼容展示，
不会被标记成严格 3.0.1。

网站侧协议、状态机和 SQL 示例见根目录 `WEBSITE_COMPUTE_PROTOCOL.md`。

## 安全约束

- 禁止在生产配置中加入外部模型 API。
- Worker 在客户端以 UTC+8 对齐任务可执行时间和租约判断，并在数据库更新中校验
  当前 `lease_token`。
- 所有状态更新必须携带当前 `lease_token`。
- `result-manifest.json` 必须最后上传。
- 不把真实凭据、模型、运行结果或虚拟环境提交到版本库。
