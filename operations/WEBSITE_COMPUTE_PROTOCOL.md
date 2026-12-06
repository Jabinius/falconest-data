# Falconest 网站与文档算力节点对接协议

任务队列协议版本：2.0  
输出协议版本：3.0.1  
文档状态：可实施基线  
适用范围：网站后端、网站前端、MySQL 任务队列、OSS、离线文档识别 Worker  
更新时间：2026-07-28

---

## 1. 文档目标

本文定义网站与文档算力节点之间完整、可独立实施的对接方式。阅读本文不需要依赖 Falconest 项目的其他说明文件。

本文解决以下问题：

1. 网站如何列出 MinerU、Docling、PaddleOCR-VL 等框架及其全部可用执行模式。
2. 用户如何在网站上选择框架、版本和执行模式。
3. 网站如何验证选择、上传输入文件并创建幂等任务。
4. Worker 如何只抢取自己具备运行能力的任务。
5. 多个 Worker 如何通过 MySQL 租约避免重复执行。
6. 网站如何显示接单状态、识别进度、心跳、失败和最终结果。
7. OSS、MySQL、网站和 Worker 各自保存哪些数据。
8. 框架升级或模式变化时，历史任务如何保持可追溯和可复现。

本文不定义网站的用户、计费、支付、权限套餐和页面视觉设计，但定义这些功能需要依赖的数据契约。

---

## 2. 核心决策

以下规则是本协议的强制约束：

1. **浏览器不能直接连接 MySQL、OSS 管理凭据或 Worker。**浏览器只调用网站后端。
2. **MySQL 是任务状态、抢锁、租约、进度和心跳的唯一事实来源。**
3. **OSS 只保存输入文件和转换产物，不用于抢锁，不用于判断任务是否完成。**
4. **生产识别完全离线。**框架安装和模型准备阶段可以联网；实际任务运行时禁止调用外部 OCR/VLM API。
5. **网站不得硬编码模式列表。**网站必须从“执行配置目录”读取当前可选项。
6. **每个任务必须固定框架版本和模式。**不得在任务运行过程中把 `latest`、`current` 等浮动版本解析成另一个版本。
7. **任务必须保存配置快照。**即使以后配置目录发生变化，历史任务仍可解释和复现。
8. **Worker 只能领取自身支持的执行配置。**
9. **结果清单 `result-manifest.json` 最后上传。**只有数据库状态为 `SUCCEEDED` 且清单已通过 OSS `HEAD` 校验，网站才显示任务成功。
10. **旧 Worker 失去租约后不能继续提交进度或成功状态。**
11. **成功 attempt 采用统一发布格式。**固定为五个网页消费入口、一个调试归档和最后上传的结果清单；网站不得枚举框架原始文件作为最终结果。
12. **任务、执行配置与 Worker 必须协商输出版本。**三者的 `output_protocol_version` 必须相同；Worker 0.4.0 只领取 `3.0.1`。

---

## 3. 术语

| 术语 | 定义 |
|---|---|
| 框架 `framework` | 文档识别框架，例如 `mineru`、`docling`、`paddleocr-vl` |
| 框架版本 `framework_version` | 固定、不可变的本地运行环境版本，例如 `3.4.4` |
| 模式 `mode` | 同一框架内不同识别路径，例如 `hybrid-high`、`pipeline-ocr` |
| 执行配置 `execution profile` | 框架、固定版本、模式、参数约束和能力描述组成的网站可选项 |
| 配置 ID `profile_id` | 执行配置的稳定唯一标识，例如 `mineru-3.4.4-hybrid-high` |
| 配置快照 `profile_snapshot` | 创建任务时保存的执行配置完整副本 |
| 任务 `job` | 用户提交的一次文档转换请求 |
| 尝试 `attempt` | 某个 Worker 对任务的一次实际执行；重试会创建新的 attempt |
| Worker | 运行离线模型、下载输入、上传结果的算力节点 |
| Worker 实例 `instance_id` | Worker 每次启动生成的新 UUID，用于区分节点重启 |
| 租约 `lease` | Worker 在限定时间内执行某任务的排他权 |
| 租约令牌 `lease_token` | 每次 attempt 唯一的随机 UUID |
| 心跳 `heartbeat` | 数据库中成功影响一行的续租或节点在线更新 |
| 统一文档 `Document JSON` | 跨框架归一化后的机器可读文档事实层 |
| 统一发布结果 | 与底层框架无关的 JSON、Markdown、纯文本、自包含 HTML 和质量报告 |
| 结果角色 `role` | 网站稳定读取的产物语义，例如 `preview_html`、`plain_text` |
| 结果清单 | 列出本次成功 attempt 的固定入口、哈希、媒体类型和运行版本的 JSON 文件 |

---

## 4. 总体架构与职责

```text
浏览器
  │
  │ HTTPS
  ▼
网站后端
  ├── 查询执行配置目录
  ├── 生成 job_id 和幂等键
  ├── 上传输入到 OSS
  ├── OSS HEAD 校验
  ├── 创建/查询/取消 MySQL 任务
  └── 为结果生成短期签名 URL
          │
          ├──────────────► OSS
          │                 ├── 输入文件
          │                 └── 每次 attempt 的结果
          │
          ▼
        MySQL
          ├── execution_profiles
          ├── jobs
          ├── job_attempts
          ├── workers
          └── job_events
          ▲
          │ 轮询、抢单、租约、进度、心跳
          │
离线识别 Worker
  ├── MinerU
  ├── Docling
  ├── PaddleOCR-VL
  ├── 统一 Document JSON
  ├── HTML / Markdown / 原始输出
  └── 质量验证
```

### 4.1 网站前端

网站前端负责：

- 展示可用执行配置；
- 根据输入类型过滤不适用模式；
- 展示模式的精度、速度、用途、硬件和可用性说明；
- 提交任务；
- 查询进度、错误、Worker 状态和结果；
- 展示 PDF、Markdown、HTML、JSON 和验证报告；
- 发送取消或重试请求。

网站前端不得：

- 保存 OSS AccessKey、MySQL 密码或 Worker 密钥；
- 自行推断某个框架版本当前可用；
- 自行拼接未经过网站后端授权的 OSS 地址；
- 把 `progress_percent=100` 当作成功；
- 修改已创建任务的框架、版本或模式。

### 4.2 网站后端

网站后端负责：

- 对浏览器进行身份和租户校验；
- 提供执行配置查询 API；
- 校验用户选择的 `profile_id`；
- 上传输入并验证 OSS 对象；
- 创建幂等任务；
- 查询任务、attempt、事件和 Worker；
- 取消任务；
- 为结果文件生成短期签名 URL；
- 对执行配置目录进行缓存，但不能绕过数据库状态。

### 4.3 Worker

Worker 负责：

- 注册自身能力和本地框架状态；
- 每约 60 秒轮询 MySQL；
- 只领取自身支持的执行配置；
- 维护节点心跳和任务租约；
- 下载并校验输入；
- 完全离线运行识别框架；
- 生成统一结果和质量报告；
- 上传每次 attempt 的独立结果；
- 上传并校验最终清单；
- 在仍持有有效租约时提交成功。

### 4.4 MySQL

MySQL 保存：

- 网站可选择的执行配置；
- 任务状态；
- 任务配置快照；
- attempt；
- Worker 在线状态和能力；
- 租约；
- 进度；
- 错误；
- 最终结果地址；
- 追加式事件审计记录。

### 4.5 OSS

OSS 保存：

- 原始 PDF 或图片；
- 原始框架输出；
- 统一 Document JSON；
- Markdown；
- HTML；
- 图片、表格、公式截图等资源；
- 日志；
- 验证报告；
- `result-manifest.json`。

OSS 不保存可覆盖的全局 `status.json`，也不通过对象是否存在来决定抢单。

---

## 5. 网站端执行方式选择

### 5.1 选择模型

网站把每一种可执行组合展示为一个“执行配置”。配置至少包含：

```text
框架 + 固定版本 + 模式 + 输入限制 + 输出能力 + 质量/速度说明
```

例如：

```text
MinerU 3.4.4 / 混合高精度
Docling 2.114.0 / 标准精确
PaddleOCR-VL 3.4.0 / 视觉语言模型
```

用户选择的是 `profile_id`，不是自由输入的 `framework` 和 `mode`。

网站后端根据 `profile_id` 解析并保存：

- `framework`
- `framework_version`
- `mode`
- `execution_options`
- `profile_snapshot`

### 5.2 当前稳定执行配置

以下是本协议发布时的稳定基线。配置目录仍是运行时事实来源；此表用于让本文可以独立阅读。

| 配置 ID | 网站名称 | 框架/版本 | 模式 | 推荐用途 | 相对质量 | 相对速度 |
|---|---|---|---|---|---|---|
| `mineru-3.4.4-hybrid-high` | MinerU 混合高精度 | MinerU 3.4.4 | `hybrid-high` | 原生 PDF、教材、公式、表格、复杂版面 | 最高优先 | 慢 |
| `mineru-3.4.4-vlm-engine` | MinerU 视觉模型 | MinerU 3.4.4 | `vlm-engine` | 扫描页、图片型页面、复杂视觉元素 | 高 | 中等 |
| `mineru-3.4.4-pipeline-ocr` | MinerU 全量 OCR | MinerU 3.4.4 | `pipeline-ocr` | 文字层缺失或损坏的扫描件 | 中高 | 中等 |
| `docling-2.114.0-standard-accurate` | Docling 标准精确 | Docling 2.114.0 | `standard-accurate` | 结构化文档、精确表格、统一 JSON | 高 | 中等 |
| `docling-2.114.0-standard-fast` | Docling 标准快速 | Docling 2.114.0 | `standard-fast` | 快速预览、普通数字 PDF | 中 | 快 |
| `paddleocr-vl-3.4.0-paddle-vl` | PaddleOCR-VL 视觉解析 | PaddleOCR 3.4.0 | `paddle-vl` | 中文扫描件、复杂视觉页面、跨框架复核 | 高 | 中等 |

### 5.3 当前模式的实际运行语义

#### MinerU `hybrid-high`

等价核心参数：

```text
-m auto
-b hybrid-engine
--effort high
--formula true
--table true
--image-analysis true
```

特点：

- 优先融合 PDF 原生文字和视觉识别；
- 开启公式、表格、图片分析；
- 适合作为默认高精度路径；
- 使用 MinerU2.5-Pro 与 PDF-Extract-Kit 本地模型；
- 比快速模式消耗更多 GPU 时间。

#### MinerU `vlm-engine`

等价核心参数：

```text
-b vlm-engine
--formula true
--table true
--image-analysis true
```

特点：

- 视觉模型承担更多页面理解；
- 适合扫描页和视觉结构复杂的页面；
- 对原生文字可靠的 PDF，不一定优于 Hybrid；
- 应保留原始输出和验证报告，防止 VLM 漏识别或幻觉。

#### MinerU `pipeline-ocr`

等价核心参数：

```text
-m ocr
-b pipeline
--formula true
--table true
--image-analysis true
```

特点：

- 强制使用 OCR 路径；
- 适合扫描件和损坏文字层；
- 对原生数字 PDF 可能引入额外字符错误；
- 不应作为所有 PDF 的无条件默认模式。

#### Docling `standard-accurate`

核心行为：

- Standard Pipeline；
- 表格模式 `accurate`；
- 公式增强；
- CUDA；
- 远程服务关闭；
- 输出原始 JSON、Markdown 和 HTML。

#### Docling `standard-fast`

与 `standard-accurate` 相同，但表格模式改为 `fast`。适合预览或对复杂表格要求不高的任务。

#### PaddleOCR-VL `paddle-vl`

核心行为：

- 使用官方 NVIDIA 离线容器；
- 容器网络为 `none`；
- 使用 PaddleOCR-VL-1.5-0.9B；
- GPU 推理；
- 合并版面块并格式化块内容。

兼容性说明：本地稳定容器标签为 PaddleOCR 3.4.0，内置 PaddleOCR-VL-1.5。网站必须显示该真实版本，不能把它标为 3.4.1 或 1.6。

### 5.4 输入和输出能力

| 配置系列 | PDF | PNG/JPG/JPEG | TIFF | Document JSON | Markdown | HTML | 原始输出 |
|---|---:|---:|---:|---:|---:|---:|---:|
| MinerU 3.4.4 | 是 | 是 | 否 | 是 | 是 | 是 | 是 |
| Docling 2.114.0 | 是 | 是 | 是 | 是 | 是 | 是 | 是 |
| PaddleOCR-VL 3.4.0 | 是 | 是 | 否 | 是 | 是 | 是 | 是 |

无论底层框架原生输出何种格式，Worker 都必须尝试生成统一的：

```text
document.json
document.md
document.html
```

若某种格式无法生成，任务可以进入 `NEEDS_REVIEW` 或 `FAILED_FINAL`，具体由验证策略决定；不得静默伪造空结果。

### 5.5 网站默认选择

默认配置：

```text
mineru-3.4.4-hybrid-high
```

推荐 UI：

- 标记“默认高精度”；
- 显示“公式、表格、图片分析”能力；
- 显示“速度较慢”；
- 扫描件可建议 `pipeline-ocr` 或 `paddle-vl`；
- 快速预览可建议 `docling standard-fast`；
- 不替用户自动切换已经明确选择的配置。

### 5.6 执行配置可用性

一个配置可以被网站选择，必须同时满足：

1. `execution_profiles.enabled = 1`；
2. 配置未进入退役状态；
3. 至少有一个在线 Worker 宣告支持该 `profile_id`；
4. 该 Worker 的框架 doctor 状态为成功；
5. 本地模型完整性检查通过；
6. Worker 的 GPU、显存、容器或运行时满足要求；
7. 输入扩展名和大小符合配置限制。

没有在线 Worker 时，网站可以继续展示配置，但必须：

- 标记“当前无可用节点”；
- 禁止提交，或者明确显示将排队等待节点；
- 不得显示为可立即执行。

### 5.7 不允许自由透传命令行参数

网站不得允许浏览器提交任意 MinerU、Docling、PaddleOCR 或 Docker 命令行参数。

允许的参数必须出现在配置的 `options_schema` 中。首期建议：

```json
{
  "type": "object",
  "additionalProperties": false,
  "properties": {}
}
```

后续增加参数时，必须：

- 定义类型和范围；
- 提供默认值；
- 记录到任务快照；
- Worker 再次校验；
- 不允许参数改变本地路径、网络、Docker 挂载或执行任意命令。

---

## 6. 执行配置目录

### 6.1 配置对象

网站使用以下对象展示可选项：

```json
{
  "profile_id": "mineru-3.4.4-hybrid-high",
  "display_name": "MinerU 混合高精度",
  "description": "融合原生文字与视觉识别，适合公式、表格和复杂版面。",
  "framework": "mineru",
  "framework_version": "3.4.4",
  "mode": "hybrid-high",
  "status": "stable",
  "enabled": true,
  "offline": true,
  "recommended": true,
  "quality_tier": "highest",
  "speed_tier": "slow",
  "input_types": ["pdf", "png", "jpg", "jpeg"],
  "output_types": ["document-json", "markdown", "html", "raw"],
  "features": [
    "native-text-fusion",
    "ocr",
    "formula",
    "table",
    "image-analysis",
    "layout"
  ],
  "hardware": {
    "gpu_required": true,
    "gpu_vendor": "nvidia",
    "minimum_vram_mib": 8192
  },
  "limits": {
    "maximum_input_bytes": 1073741824,
    "maximum_pages": 2000
  },
  "options_schema": {
    "type": "object",
    "additionalProperties": false,
    "properties": {}
  },
  "default_options": {},
  "available_worker_count": 1,
  "availability": "AVAILABLE",
  "revision": 1
}
```

### 6.2 可用性枚举

| 值 | 网站含义 |
|---|---|
| `AVAILABLE` | 至少一个在线健康 Worker 支持，可提交 |
| `QUEUE_ONLY` | 当前无空闲节点，但存在在线兼容节点，可排队 |
| `NO_WORKER` | 没有在线兼容 Worker |
| `UNHEALTHY` | Worker 存在，但 doctor 或模型完整性失败 |
| `DISABLED` | 管理员禁用 |
| `RETIRED` | 不再接受新任务，只保留历史解释能力 |

### 6.3 Worker 能力对象

Worker 注册和心跳时写入：

```json
{
  "schema_version": "2.0",
  "output_protocol_versions": ["3.0.1"],
  "profiles": {
    "mineru-3.4.4-hybrid-high": {
      "ready": true,
      "output_protocol_versions": ["3.0.1"],
      "doctor_checked_at": "2026-07-25T10:00:00.000000Z",
      "model_integrity_ok": true
    },
    "mineru-3.4.4-vlm-engine": {
      "ready": true,
      "output_protocol_versions": ["3.0.1"],
      "doctor_checked_at": "2026-07-25T10:00:00.000000Z",
      "model_integrity_ok": true
    }
  },
  "gpu": {
    "vendor": "nvidia",
    "name": "NVIDIA GeForce RTX 4080 SUPER",
    "vram_total_mib": 16376,
    "driver": "591.86"
  },
  "runtime": {
    "os": "windows",
    "worker_version": "0.4.0",
    "docker_available": true
  }
}
```

网站计算配置可用性时，节点在线与否必须使用数据库心跳时间判断，不能只读取 `ready=true`。

### 6.4 配置变化规则

- `profile_id` 创建后不得改变其框架、版本或模式含义。
- 修改显示名称、描述、限制或推荐标识时递增 `revision`。
- 改变框架版本或模式语义时创建新的 `profile_id`。
- 旧配置可设为 `RETIRED`，但不能删除历史任务所需的快照。
- 网站创建任务时保存完整 `profile_snapshot`。

---

## 7. 网站后端 API 契约

实际网站可以使用不同 URL，但字段语义必须保持一致。

### 7.1 查询执行配置

```http
GET /api/document-processing/profiles?input_type=pdf
```

响应：

```json
{
  "schema_version": "1.0",
  "default_profile_id": "mineru-3.4.4-hybrid-high",
  "items": [
    {
      "profile_id": "mineru-3.4.4-hybrid-high",
      "display_name": "MinerU 混合高精度",
      "framework": "mineru",
      "framework_version": "3.4.4",
      "mode": "hybrid-high",
      "quality_tier": "highest",
      "speed_tier": "slow",
      "features": ["ocr", "formula", "table", "image-analysis"],
      "input_types": ["pdf", "png", "jpg", "jpeg"],
      "availability": "AVAILABLE",
      "available_worker_count": 1,
      "recommended": true,
      "options_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {}
      },
      "default_options": {}
    }
  ]
}
```

### 7.2 创建任务

```http
POST /api/document-processing/jobs
Content-Type: application/json
Idempotency-Key: user-visible-operation-id
```

请求：

```json
{
  "input_upload_id": "upload_01K0...",
  "profile_id": "mineru-3.4.4-hybrid-high",
  "execution_options": {},
  "priority": 0,
  "client_metadata": {
    "original_file_name": "linear-algebra.pdf"
  }
}
```

响应：

```json
{
  "job_id": "4a43e267-8bee-4cf4-a856-37162baf02ee",
  "status": "QUEUED",
  "profile": {
    "profile_id": "mineru-3.4.4-hybrid-high",
    "display_name": "MinerU 混合高精度",
    "framework": "mineru",
    "framework_version": "3.4.4",
    "mode": "hybrid-high"
  },
  "created_at": "2026-07-25T10:10:00.000000Z"
}
```

网站后端创建任务前必须重新校验配置，不能信任浏览器先前获取的列表。

### 7.3 查询任务

```http
GET /api/document-processing/jobs/{job_id}
```

响应至少包含：

```json
{
  "job_id": "4a43e267-8bee-4cf4-a856-37162baf02ee",
  "status": "RUNNING",
  "progress": {
    "stage": "PAGE_RECOGNITION",
    "percent": 46.2,
    "page_done": 108,
    "page_total": 245,
    "message": "正在识别页面"
  },
  "profile": {
    "profile_id": "mineru-3.4.4-hybrid-high",
    "display_name": "MinerU 混合高精度",
    "framework": "mineru",
    "framework_version": "3.4.4",
    "mode": "hybrid-high"
  },
  "attempt": {
    "attempt_no": 1,
    "worker_id": "worker-gpu-01",
    "last_heartbeat_at": "2026-07-25T10:14:00.000000Z"
  },
  "result": null,
  "error": null,
  "created_at": "2026-07-25T10:10:00.000000Z",
  "updated_at": "2026-07-25T10:14:00.000000Z"
}
```

### 7.4 取消任务

```http
POST /api/document-processing/jobs/{job_id}/cancel
```

只允许取消非终态任务。重复取消必须幂等返回当前状态。

### 7.5 重试

```http
POST /api/document-processing/jobs/{job_id}/retry
```

推荐语义：

- 对终态任务创建新任务；
- 新任务引用 `replaces_job_id`；
- 复制输入对象和配置快照；
- 允许用户选择新的 `profile_id`；
- 不覆盖旧任务、旧 attempt 或旧结果。

### 7.6 查询结果文件

```http
GET /api/document-processing/jobs/{job_id}/artifacts
```

网站后端读取 `result_manifest_key` 指向的清单，返回：

```json
{
  "job_id": "4a43e267-8bee-4cf4-a856-37162baf02ee",
  "attempt_no": 1,
  "items": [
    {
      "category": "source",
      "name": "source.pdf",
      "kind": "pdf",
      "size_bytes": 12003456,
      "download_url": "https://signed-url.example/...",
      "preview_url": "/api/document-processing/jobs/.../preview/source"
    },
    {
      "category": "final",
      "name": "document.html",
      "role": "preview_html",
      "media_type": "text/html; charset=utf-8",
      "size_bytes": 935041,
      "download_url": "https://signed-url.example/...",
      "preview_url": "/api/document-processing/jobs/.../preview"
    },
    {
      "category": "final",
      "name": "document.txt",
      "role": "plain_text",
      "media_type": "text/plain; charset=utf-8",
      "size_bytes": 182304,
      "download_url": "https://signed-url.example/...",
      "content_url": "/api/document-processing/jobs/.../content/plain-text"
    }
  ]
}
```

签名 URL 应短期有效，不能把永久公开地址写入数据库。

网站必须按 `role` 选择入口，不能依赖文件名猜测用途：

| `role` | 网站用途 |
|---|---|
| `preview_html` | 默认预览；放入隔离 iframe，不能插入网站主 DOM |
| `plain_text` | “复制全文”与纯文本下载 |
| `markdown` | Markdown 源码查看、复制和受控渲染 |
| `structured` | JSON 树查看、程序下载和二次处理 |
| `validation` | 质量摘要、警告和失败项 |
| `debug` | 根目录 `debug.zip`；仅供运维下载，普通用户界面默认隐藏 |

HTML 预览必须使用独立来源域名，或使用不带 `allow-same-origin` 的
`iframe sandbox="allow-scripts"`。Markdown 渲染必须禁用任意 HTML，或经过
严格 HTML 清洗。浏览器不得直接获取 OSS 长期凭据。

---

## 8. 输入文件与任务提交顺序

### 8.1 OSS 输入路径

```text
documents/{tenant_id}/{job_id}/input/source.{ext}
```

`tenant_id` 和 `job_id` 必须经过严格格式校验，不允许包含 `/`、`\`、`..` 或 URL 编码后的路径分隔符。

### 8.2 正确提交顺序

1. 网站后端验证用户、租户和配额。
2. 网站后端读取并验证 `profile_id`。
3. 网站后端生成 UUIDv4 `job_id`。
4. 网站后端确定 OSS 输入 key。
5. 浏览器直传 OSS，或由网站后端代理上传。
6. 网站后端执行 OSS `HEAD`。
7. 校验对象存在、大小、版本和 ETag。
8. 计算并保存 SHA-256；大文件可以由上传流程流式计算。
9. 在 MySQL 事务中创建 `jobs` 和 `job_events`。
10. 网站向浏览器返回任务 ID。

若 OSS 上传成功但数据库写入失败，该对象属于未提交孤立输入，可由生命周期任务延迟清理。

### 8.3 输入校验

至少检查：

- 扩展名在配置允许列表内；
- MIME 类型与内容魔数基本一致；
- 文件大小不超过配置限制；
- PDF 可读取且未损坏；
- 加密 PDF 是否具备密码处理策略；
- SHA-256 为 64 位小写十六进制；
- 上传后的对象大小与客户端声明一致；
- OSS `version_id` 或 ETag 在任务创建后不再改变。

### 8.4 ETag 与 SHA-256

- ETag 用于确认 OSS 对象版本和上传结果；
- SHA-256 用于确认真实内容；
- 分片上传的 ETag 通常不是文件 MD5；
- ETag 不能替代 SHA-256。

---

## 9. 幂等规则

唯一键：

```text
tenant_id + idempotency_key
```

同一用户操作重试时必须复用相同 `idempotency_key`。

若唯一键冲突：

1. 网站读取已有任务；
2. 比较输入 SHA-256、`profile_id` 和 `execution_options`；
3. 完全一致时返回已有任务；
4. 不一致时返回 `IDEMPOTENCY_CONFLICT`，不得悄悄复用。

推荐幂等指纹：

```text
SHA-256(
  tenant_id
  + input_sha256
  + profile_id
  + canonical_json(execution_options)
  + client_operation_id
)
```

---

## 10. MySQL 数据模型

数据库要求：

- MySQL 8.0；
- InnoDB；
- `utf8mb4`；
- 队列运行时间统一使用 UTC+8；
- 精度使用 `DATETIME(6)`；
- 网站和 Worker 必须显式生成 UTC+8 时间，作为绑定参数写入或比较；
- 不使用 RDS 当前时间判断任务到期、租约到期或节点离线；
- 所有运行节点必须启用系统自动校时（NTP）。

### 10.1 执行配置表

```sql
CREATE TABLE execution_profiles (
  profile_id VARCHAR(128) NOT NULL,
  revision INT UNSIGNED NOT NULL DEFAULT 1,
  display_name VARCHAR(255) NOT NULL,
  description TEXT NULL,
  framework VARCHAR(64) NOT NULL,
  framework_version VARCHAR(64) NOT NULL,
  mode VARCHAR(64) NOT NULL,
  output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1',
  status ENUM('stable','candidate','retired') NOT NULL DEFAULT 'stable',
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  recommended TINYINT(1) NOT NULL DEFAULT 0,
  offline TINYINT(1) NOT NULL DEFAULT 1,
  quality_tier VARCHAR(32) NOT NULL,
  speed_tier VARCHAR(32) NOT NULL,
  input_types JSON NOT NULL,
  output_types JSON NOT NULL,
  features JSON NOT NULL,
  hardware_requirements JSON NOT NULL,
  limits_json JSON NOT NULL,
  options_schema JSON NOT NULL,
  default_options JSON NOT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (profile_id),
  UNIQUE KEY uq_profile_runtime (
    framework, framework_version, mode
  ),
  KEY ix_profile_select (enabled, status, framework)
) ENGINE=InnoDB;
```

### 10.2 任务表

```sql
CREATE TABLE jobs (
  id CHAR(36) NOT NULL,
  tenant_id VARCHAR(64) NOT NULL,
  idempotency_key VARCHAR(128) NOT NULL,

  input_bucket VARCHAR(128) NOT NULL,
  input_key VARCHAR(1024) NOT NULL,
  input_version_id VARCHAR(256) NULL,
  input_etag VARCHAR(128) NULL,
  input_sha256 CHAR(64) NOT NULL,
  input_size_bytes BIGINT UNSIGNED NOT NULL,
  original_file_name VARCHAR(512) NULL,
  input_media_type VARCHAR(128) NULL,

  profile_id VARCHAR(128) NOT NULL,
  profile_revision INT UNSIGNED NOT NULL,
  framework VARCHAR(64) NOT NULL,
  framework_version VARCHAR(64) NOT NULL,
  mode VARCHAR(64) NOT NULL,
  output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1',
  execution_options JSON NOT NULL,
  profile_snapshot JSON NOT NULL,

  status VARCHAR(32) NOT NULL DEFAULT 'QUEUED',
  priority INT NOT NULL DEFAULT 0,
  available_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  max_attempts SMALLINT UNSIGNED NOT NULL DEFAULT 3,
  attempt_count SMALLINT UNSIGNED NOT NULL DEFAULT 0,

  lease_owner VARCHAR(128) NULL,
  lease_token CHAR(36) NULL,
  lease_expires_at DATETIME(6) NULL,

  progress_stage VARCHAR(32) NULL,
  progress_percent DECIMAL(5,2) NOT NULL DEFAULT 0,
  progress_message VARCHAR(512) NULL,
  page_total INT UNSIGNED NULL,
  page_done INT UNSIGNED NULL,

  result_bucket VARCHAR(128) NULL,
  result_manifest_key VARCHAR(1024) NULL,

  error_code VARCHAR(64) NULL,
  error_message TEXT NULL,
  replaces_job_id CHAR(36) NULL,

  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  finished_at DATETIME(6) NULL,
  row_version BIGINT UNSIGNED NOT NULL DEFAULT 0,

  PRIMARY KEY (id),
  UNIQUE KEY uq_jobs_tenant_idempotency (tenant_id, idempotency_key),
  KEY ix_jobs_claim (status, available_at, priority, created_at),
  KEY ix_jobs_profile_claim (profile_id, status, available_at),
  KEY ix_jobs_lease (status, lease_expires_at),
  KEY ix_jobs_tenant_created (tenant_id, created_at),
  CONSTRAINT fk_jobs_profile
    FOREIGN KEY (profile_id) REFERENCES execution_profiles(profile_id)
) ENGINE=InnoDB;
```

任务中的 `framework`、`framework_version` 和 `mode` 是故意冗余的快照字段，用于查询、审计和避免配置目录变化后无法解释历史任务。

### 10.3 Worker 表

```sql
CREATE TABLE workers (
  worker_id VARCHAR(128) NOT NULL,
  instance_id CHAR(36) NOT NULL,
  hostname VARCHAR(255) NOT NULL,
  worker_version VARCHAR(64) NOT NULL,
  capabilities JSON NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'ONLINE',
  current_job_id CHAR(36) NULL,
  started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  last_heartbeat_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
    ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (worker_id),
  KEY ix_workers_heartbeat (last_heartbeat_at)
) ENGINE=InnoDB;
```

### 10.4 Attempt 表

```sql
CREATE TABLE job_attempts (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  job_id CHAR(36) NOT NULL,
  attempt_no SMALLINT UNSIGNED NOT NULL,
  worker_id VARCHAR(128) NOT NULL,
  worker_instance_id CHAR(36) NOT NULL,
  lease_token CHAR(36) NOT NULL,
  status VARCHAR(32) NOT NULL,
  profile_id VARCHAR(128) NOT NULL,
  framework VARCHAR(64) NOT NULL,
  framework_version VARCHAR(64) NOT NULL,
  mode VARCHAR(64) NOT NULL,
  output_protocol_version VARCHAR(16) NOT NULL DEFAULT '3.0.1',
  started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  last_heartbeat_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  finished_at DATETIME(6) NULL,
  result_manifest_key VARCHAR(1024) NULL,
  metrics JSON NULL,
  error_code VARCHAR(64) NULL,
  error_message TEXT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_job_attempt (job_id, attempt_no),
  UNIQUE KEY uq_attempt_lease (lease_token),
  KEY ix_attempt_worker (worker_id, started_at),
  CONSTRAINT fk_attempt_job
    FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB;
```

### 10.5 事件表

```sql
CREATE TABLE job_events (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  job_id CHAR(36) NOT NULL,
  attempt_no SMALLINT UNSIGNED NULL,
  event_type VARCHAR(64) NOT NULL,
  from_status VARCHAR(32) NULL,
  to_status VARCHAR(32) NULL,
  actor VARCHAR(128) NOT NULL,
  detail JSON NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_events_job_created (job_id, created_at),
  CONSTRAINT fk_event_job
    FOREIGN KEY (job_id) REFERENCES jobs(id)
) ENGINE=InnoDB;
```

---

## 11. 任务创建事务

网站后端在 OSS 校验完成后执行：

```sql
START TRANSACTION;

SELECT *
FROM execution_profiles
WHERE profile_id = :profile_id
  AND enabled = 1
  AND status IN ('stable','candidate')
  AND output_protocol_version = :output_protocol_version
FOR SHARE;

-- 网站后端还必须用 options_schema 校验 execution_options。

INSERT INTO jobs (
  id,
  tenant_id,
  idempotency_key,
  input_bucket,
  input_key,
  input_version_id,
  input_etag,
  input_sha256,
  input_size_bytes,
  original_file_name,
  input_media_type,
  profile_id,
  profile_revision,
  framework,
  framework_version,
  mode,
  output_protocol_version,
  execution_options,
  profile_snapshot,
  status,
  priority
) VALUES (
  :job_id,
  :tenant_id,
  :idempotency_key,
  :input_bucket,
  :input_key,
  :input_version_id,
  :input_etag,
  :input_sha256,
  :input_size_bytes,
  :original_file_name,
  :input_media_type,
  :profile_id,
  :profile_revision,
  :framework,
  :framework_version,
  :mode,
  :output_protocol_version,
  CAST(:execution_options AS JSON),
  CAST(:profile_snapshot AS JSON),
  'QUEUED',
  :priority
);

INSERT INTO job_events (
  job_id, event_type, to_status, actor, detail
) VALUES (
  :job_id,
  'JOB_CREATED',
  'QUEUED',
  :website_actor,
  JSON_OBJECT(
    'profile_id', :profile_id,
    'input_sha256', :input_sha256
  )
);

COMMIT;
```

若唯一键冲突，必须回滚并执行幂等比较，不得生成第二个任务。

---

## 12. 状态机

```text
QUEUED
  → CLAIMED
  → DOWNLOADING
  → PREPARING
  → RUNNING
  → VALIDATING
  → UPLOADING
  → SUCCEEDED
```

异常分支：

```text
活动状态
  ├── 临时错误 → RETRY_WAIT → CLAIMED
  ├── 确定性错误 → FAILED_FINAL
  ├── 超过最大尝试 → FAILED_FINAL
  ├── 用户取消 → CANCELLED
  └── 质量未完全通过 → NEEDS_REVIEW
```

### 12.1 状态定义

| 状态 | 是否终态 | 含义 |
|---|---:|---|
| `QUEUED` | 否 | 等待兼容 Worker |
| `CLAIMED` | 否 | Worker 已取得租约 |
| `DOWNLOADING` | 否 | 正在下载输入 |
| `PREPARING` | 否 | 检查环境、模型和渲染页面 |
| `RUNNING` | 否 | 正在识别 |
| `VALIDATING` | 否 | 正在生成统一结果并校验 |
| `UPLOADING` | 否 | 正在上传结果 |
| `RETRY_WAIT` | 否 | 等待下一次重试 |
| `NEEDS_REVIEW` | 是 | 有可用结果，但质量策略要求人工复核 |
| `SUCCEEDED` | 是 | 结果清单已验证并提交 |
| `FAILED_FINAL` | 是 | 不再自动重试 |
| `CANCELLED` | 是 | 已取消 |

`STALE` 只用于旧 `job_attempts`，不作为 `jobs` 的长期状态。

### 12.2 成功判定

必须同时满足：

```text
jobs.status = SUCCEEDED
AND jobs.result_manifest_key IS NOT NULL
AND result-manifest.json 已通过 OSS HEAD
```

只满足以下任何一项都不算成功：

- 进度为 100；
- OSS 中出现 `document.html`；
- 某个 attempt 目录存在；
- Worker 本地命令退出码为 0；
- 浏览器能打开某个结果文件。

---

## 13. Worker 抢单和能力匹配

### 13.1 可执行任务

任务满足以下条件才可领取：

1. `profile_id` 在当前 Worker 的 `ready=true` 配置集合中；
2. `attempt_count < max_attempts`；
3. 状态为 `QUEUED`；
4. 或状态为已到时间的 `RETRY_WAIT`；
5. 或活动状态租约已经过期。

### 13.2 原子抢单

Worker 把自身支持的 `profile_id` 列表作为参数，在一个事务中执行：

执行查询前，Worker 在客户端生成 `:client_now_utc8`。该值是显式
UTC+8 墙上时间，例如 Python 中：

```python
datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)
```

同一事务中的任务可用性、过期租约和新租约截止时间必须基于同一个
`:client_now_utc8` 快照，不得调用 RDS 当前时间。

```sql
START TRANSACTION;

SELECT id
FROM jobs
WHERE profile_id IN (:supported_profile_ids)
  AND output_protocol_version IN (:supported_output_protocol_versions)
  AND attempt_count < max_attempts
  AND (
    (
      status IN ('QUEUED','RETRY_WAIT')
      AND available_at <= :client_now_utc8
    )
    OR
    (
      status IN (
        'CLAIMED','DOWNLOADING','PREPARING',
        'RUNNING','VALIDATING','UPLOADING'
      )
      AND lease_expires_at < :client_now_utc8
    )
  )
ORDER BY priority DESC, created_at
LIMIT 1
FOR UPDATE SKIP LOCKED;
```

`:supported_profile_ids` 表示由数据库驱动展开的参数列表，例如
`IN (?, ?, ?)`；不得把逗号拼接字符串作为一个参数传入，也不得直接
拼接未经校验的 SQL 文本。

找到任务后，在同一事务中：

1. 旧 attempt 若存在且过期，将其状态写为 `STALE`；
2. `attempt_count = attempt_count + 1`；
3. 生成随机 UUID `lease_token`；
4. 写入 `lease_owner`；
5. `lease_expires_at = :client_now_utc8 + 10 分钟`；
6. 状态改为 `CLAIMED`；
7. 创建 `job_attempts`；
8. 创建 `job_events`；
9. 提交事务。

### 13.3 所有后续写操作

所有 Worker 对任务的写操作必须匹配：

```sql
WHERE id = :job_id
  AND lease_owner = :worker_id
  AND lease_token = :lease_token
```

进度、状态切换、上传完成和最终提交还必须匹配：

```sql
AND lease_expires_at > :client_now_utc8
AND status NOT IN (
  'SUCCEEDED','NEEDS_REVIEW','FAILED_FINAL','CANCELLED'
)
```

影响行数不是 1 时：

- 立即停止更新任务；
- 停止提交最终状态；
- 可以中止本地进程；
- 已上传文件只能留在当前 attempt 前缀；
- 记录 `LEASE_LOST` 本地日志。

---

## 14. 心跳和离线判定

### 14.1 Worker 心跳

- 默认每 5 分钟一次；
- 更新必须匹配 `worker_id + instance_id`；
- 使用 Worker 客户端生成的 UTC+8 时间；
- 10 分钟未更新，网站显示节点离线；
- Worker 每次启动必须生成新的 `instance_id`。

```sql
UPDATE workers
SET last_heartbeat_at = :client_now_utc8,
    status = 'ONLINE',
    current_job_id = :current_job_id
WHERE worker_id = :worker_id
  AND instance_id = :instance_id;
```

数据库实际影响一行才算成功。

### 14.2 任务租约心跳

- 默认每 2 分钟续租；
- 每次延长至 Worker 客户端 UTC+8 当前时间之后 10 分钟；
- 同时刷新对应 attempt 心跳；
- 更新必须匹配 `job_id + worker_id + lease_token`。

```sql
UPDATE jobs
SET lease_expires_at = :client_now_utc8_plus_10_minutes,
    row_version = row_version + 1
WHERE id = :job_id
  AND lease_owner = :worker_id
  AND lease_token = :lease_token
  AND lease_expires_at > :client_now_utc8;
```

以下行为不算心跳：

- 仅发出网络请求；
- 更新本地文件时间；
- 上传 OSS 文件；
- 使用未开启自动校时或时钟偏差超出允许范围的客户端时间；
- 数据库返回成功但影响行数为 0。

---

## 15. 进度协议

### 15.1 固定阶段映射

| 阶段 | 百分比范围 |
|---|---:|
| `DOWNLOADING` | 0–5 |
| `PREPARING` | 5–10 |
| `RUNNING` | 10–80 |
| `VALIDATING` | 80–90 |
| `UPLOADING` | 90–99 |
| `SUCCEEDED` | 100 |

识别阶段：

```text
progress_percent =
10 + (page_done / page_total) × 70
```

### 15.2 更新频率

- 阶段变化立即写入；
- 每完成一个页面批次可以写入；
- 普通进度至少间隔 60 秒，避免频繁写数据库；
- 心跳和进度是两种不同操作；
- 没有总页数时，页面进度可为空，但阶段必须更新。

### 15.3 网站显示

网站建议显示：

- 状态；
- 阶段；
- 百分比；
- 已完成页数/总页数；
- 当前 attempt；
- 最后任务心跳；
- 当前 Worker；
- 所选执行配置；
- 已运行时间。

网站不得根据长时间没有进度变化直接判断失败；应同时检查租约和 Worker 心跳。

---

## 16. 重试策略

默认：

```text
最大尝试次数：3
等待时间：1 分钟、5 分钟、15 分钟
```

### 16.1 可重试错误

- 临时 OSS 下载/上传错误；
- 数据库临时断线；
- Worker 进程意外退出；
- GPU 暂时不可用；
- 框架运行时临时错误；
- 任务租约过期。

### 16.2 不可自动重试错误

- 输入文件损坏；
- 输入 SHA-256 不一致；
- 不支持的输入类型；
- 配置不存在或配置快照非法；
- 执行参数不符合 schema；
- 模型完整性长期失败；
- 加密 PDF 无密码；
- 确定性的归一化结构错误；
- 达到最大尝试次数。

同一次自动重试必须使用原任务保存的配置快照，不能自动换模式。若用户希望改用另一个模式，应创建新任务。

---

## 17. 取消协议

网站取消尚未进入终态的任务：

```sql
UPDATE jobs
SET status = 'CANCELLED',
    finished_at = :client_now_utc8,
    lease_owner = NULL,
    lease_token = NULL,
    lease_expires_at = NULL,
    row_version = row_version + 1
WHERE id = :job_id
  AND tenant_id = :tenant_id
  AND status NOT IN (
    'SUCCEEDED','NEEDS_REVIEW','FAILED_FINAL','CANCELLED'
  );
```

同一事务中写入 `JOB_CANCELLED` 事件。

清空租约令牌后，旧 Worker 的后续写操作影响行数为 0，不能提交成功。

Worker 应在下一次租约续期或进度写入失败时停止本地进程。已经上传的 attempt 文件由 OSS 生命周期规则延迟清理。

---

## 18. OSS 对象协议

### 18.1 输入

```text
documents/{tenant_id}/{job_id}/input/source.{ext}
```

### 18.2 Attempt 结果

```text
documents/{tenant_id}/{job_id}/attempts/{attempt_no}/
├── result/
│   ├── document.json
│   ├── document.md
│   ├── document.txt
│   ├── document.html
│   └── validation.json
├── debug.zip
└── result-manifest.json
```

每个成功 attempt 固定为七个 OSS 对象。禁止把 `raw/`、`assets/`、`logs/`
或框架内部文件逐个上传。它们必须合并到根目录 `debug.zip`，从而避免
OSS 目录中出现数十至数千个内部对象。

五个 `result/` 文件定义如下：

| 对象 | 要求 |
|---|---|
| `document.json` | 跨框架统一 Document JSON，机器事实层 |
| `document.md` | UTF-8 Markdown，保留 LaTeX，适合源码查看和复制 |
| `document.txt` | UTF-8 纯文本，按阅读顺序生成，作为复制全文入口 |
| `document.html` | 单文件、自包含 HTML；CSS、JS、字体和图片均内嵌，不依赖相邻 OSS 对象或 CDN |
| `validation.json` | 固定结构的质量检查摘要与问题列表 |

`debug.zip` 保存 `run.json`、框架原始输出、日志、完整验证报告和
证据。它用于复核和问题诊断，不是网站预览所需依赖。

每个 attempt 使用独立目录，禁止不同 attempt 覆盖同一对象。网站只读取
数据库中的 `result_manifest_key`，不得调用 OSS ListObjects 猜测结果。

### 18.3 结果清单

```json
{
  "schema_version": "3.0.1",
  "contract": "falconest-unified-document",
  "job_id": "4a43e267-8bee-4cf4-a856-37162baf02ee",
  "tenant_id": "tenant-001",
  "attempt_no": 1,
  "input": {
    "bucket": "document-bucket",
    "key": "documents/tenant-001/.../input/source.pdf",
    "sha256": "64-lowercase-hex"
  },
  "profile": {
    "profile_id": "mineru-3.4.4-hybrid-high",
    "profile_revision": 1,
    "framework": "mineru",
    "framework_version": "3.4.4",
    "mode": "hybrid-high",
    "execution_options": {},
    "output_protocol_version": "3.0.1"
  },
  "result": {
    "status": "SUCCEEDED",
    "page_count": 245,
    "validation": {
      "pass": 34,
      "warn": 2,
      "fail": 0
    }
  },
  "entrypoints": {
    "structured": "documents/tenant-001/.../result/document.json",
    "markdown": "documents/tenant-001/.../result/document.md",
    "plain_text": "documents/tenant-001/.../result/document.txt",
    "preview_html": "documents/tenant-001/.../result/document.html",
    "validation": "documents/tenant-001/.../result/validation.json"
  },
  "artifacts": [
    {
      "role": "structured",
      "name": "document.json",
      "key": "documents/tenant-001/.../result/document.json",
      "media_type": "application/json",
      "size_bytes": 1823401,
      "sha256": "64-lowercase-hex",
      "etag": "oss-etag"
    },
    {
      "role": "debug",
      "name": "debug.zip",
      "key": "documents/tenant-001/.../debug.zip",
      "media_type": "application/zip",
      "size_bytes": 12000000,
      "sha256": "64-lowercase-hex",
      "etag": "oss-etag"
    }
  ],
  "runtime": {
    "worker_id": "worker-gpu-01",
    "worker_instance_id": "uuid",
    "worker_version": "0.4.0",
    "started_at": "2026-07-28T10:10:10+08:00",
    "finished_at": "2026-07-28T10:19:42+08:00",
    "elapsed_seconds": 572.0
  },
  "created_at": "2026-07-28T10:19:42+08:00"
}
```

清单中不得包含 `lease_token`、OSS 密钥或数据库凭据。`entrypoints` 是网站
的主读取接口；`artifacts` 用于完整性校验、下载列表和哈希验证。

`artifacts` 必须恰好包含六项，且
`structured`、`markdown`、`plain_text`、`preview_html`、`validation`、
`debug` 各出现一次。`entrypoints` 只包含前五个网页入口。Manifest 自身
不得列入 `artifacts`，避免不可实现的 SHA-256 自引用。

3.0.1 是不可变发布。网站对 3.0.1 必须严格执行 JSON Schema；历史 3.0
结果只读兼容，将 `debug_archive` 显示为 `debug`，并允许读取历史
`archive/debug.zip` 和 `pages[]` Document 1.0，但不得把它标记为严格
3.0.1。

### 18.4 完成顺序

Worker 必须：

1. 生成统一发布结果和调试 ZIP；
2. 上传固定六个产物，并逐个执行 OSS `HEAD` 校验大小；
3. 检查当前租约；
4. 生成并上传 `result-manifest.json`；
5. 对清单执行 OSS `HEAD`；
6. 再次检查当前租约；
7. 在数据库事务中写 `SUCCEEDED` 和 `result_manifest_key`；
8. 写 `JOB_SUCCEEDED` 事件。

网站只读取 `jobs.result_manifest_key`，不能通过最大 attempt 目录猜测结果。

---

## 19. 统一文档与验证要求

### 19.1 Document JSON 最低字段

```json
{
  "schema_version": "3.0.1",
  "run_id": "job-uuid-attempt-1",
  "source": {
    "file_name": "source.pdf",
    "sha256": "64-lowercase-hex",
    "size_bytes": 1234567,
    "page_count": 245
  },
  "recognition": {
    "framework": "mineru",
    "version": "3.4.4",
    "mode": "hybrid-high",
    "offline": true,
    "elapsed_seconds": 572.0
  },
  "blocks": [
    {
      "id": "p18-b07",
      "page": 18,
      "type": "formula",
      "reading_order": 23,
      "bbox": [82.0, 430.0, 912.0, 528.0],
      "latex": "\\sum_{i=1}^{n} x_i",
      "markdown": "\\[\\sum_{i=1}^{n} x_i\\]",
      "confidence": null,
      "confidence_source": "unavailable",
      "provenance": {
        "framework": "mineru",
        "framework_version": "3.4.4",
        "mode": "hybrid-high",
        "page": 18,
        "raw_type": "equation"
      }
    }
  ]
}
```

`blocks[]` 是全局原子阅读流，`id` 唯一，`reading_order` 必须从 0 连续递增，
页码从 1 开始。允许的标准类型为 `heading`、`paragraph`、`list`、
`quote`、`formula`、`image`、`table`、`code`、`divider`。

置信度必须同时提供 `confidence` 和 `confidence_source`。模型没有返回可靠
数值时写 `null` 和 `unavailable`，不得用虚假 `0` 代替。图片必须有稳定
`asset_ref`；表格必须提供二维 `cells`、Markdown、TSV，并可附带
`row_span`、`column_span`。页眉、页脚和页码不进入正文阅读流，保留在
调试归档或 provenance。

### 19.2 HTML 与复制

`document.html` 必须是自包含单文件，不引用 CDN、相邻 OSS 对象或公网资源。
每个内容节点必须有唯一 `data-block-id`；图片还必须有
`data-asset-ref`；公式必须保留：

```html
<annotation encoding="application/x-tex">\sum_{i=1}^{n} x_i</annotation>
```

网站逐块复制时用 `data-block-id` 回查 Document JSON；复制全文读取
`document.txt`。HTML 必须在隔离 iframe 或独立预览域中渲染。

### 19.3 验证报告

至少检查：

- 输入页数与输出页数；
- 页面是否全部有状态；
- 坐标是否合法；
- 阅读顺序是否连续；
- 是否有大面积漏识别；
- 公式 LaTeX 是否可解析；
- HTML 公式是否可本地渲染；
- Markdown/HTML 资源链接是否有效；
- 表格行列和合并单元格是否基本合法；
- 是否存在大量乱码、重复字符或重复段落；
- 运行时长、峰值内存和显存；
- 所有框架、模型和模式版本是否已记录。
- Document JSON、Markdown、纯文本和 HTML 的块、公式、表格与图片数量
  是否可以互相追溯。

网站应在同一个任务文件阅览器中展示：

- 原 PDF；
- 原始框架输出；
- 中间 JSON；
- 最终 Markdown；
- 最终 HTML；
- 验证报告；
- 证据图。

---

## 20. 错误码

| 错误码 | 默认重试 | 含义 |
|---|---:|---|
| `INVALID_INPUT` | 否 | 输入损坏或格式不合法 |
| `INPUT_HASH_MISMATCH` | 否 | 下载内容与任务 SHA-256 不一致 |
| `ENCRYPTED_PDF` | 否 | PDF 加密且没有可用密码 |
| `UNSUPPORTED_INPUT_TYPE` | 否 | 配置不支持该输入 |
| `PROFILE_NOT_FOUND` | 否 | 执行配置不存在 |
| `PROFILE_DISABLED` | 否 | 执行配置已禁用 |
| `INVALID_OPTIONS` | 否 | 参数不符合 `options_schema` |
| `NO_COMPATIBLE_WORKER` | 保持排队 | 当前无兼容节点；任务继续等待兼容节点 |
| `FRAMEWORK_UNAVAILABLE` | 是 | 本地框架暂时不可用 |
| `MODEL_INTEGRITY_FAILED` | 通常否 | 本地模型缺失或哈希错误 |
| `GPU_OUT_OF_MEMORY` | 是 | GPU 显存不足 |
| `FRAMEWORK_TIMEOUT` | 是 | 框架运行超时 |
| `WORKER_ERROR` | 是 | Worker 或本地进程临时错误 |
| `OSS_DOWNLOAD_ERROR` | 是 | OSS 下载失败 |
| `OSS_UPLOAD_ERROR` | 是 | OSS 上传失败 |
| `DATABASE_ERROR` | 是 | 数据库临时错误 |
| `LEASE_LOST` | 新 attempt 接管 | Worker 已失去租约 |
| `CANCELLED_BY_USER` | 否 | 用户取消 |
| `NORMALIZATION_FAILED` | 视情况 | 无法生成统一 Document JSON |
| `VALIDATION_FAILED` | 视策略 | 质量验证未通过 |
| `IDEMPOTENCY_CONFLICT` | 否 | 同一幂等键对应不同请求 |
| `MAX_ATTEMPTS_EXCEEDED` | 否 | 达到最大尝试次数 |

错误消息必须对用户安全，不得包含本地绝对路径、数据库连接串、AccessKey、命令行密钥或堆栈中的敏感信息。

---

## 21. 查询示例

### 21.1 任务详情

```sql
SELECT
  id,
  tenant_id,
  original_file_name,
  profile_id,
  framework,
  framework_version,
  mode,
  status,
  progress_stage,
  progress_percent,
  progress_message,
  page_done,
  page_total,
  attempt_count,
  max_attempts,
  lease_owner,
  lease_expires_at,
  error_code,
  error_message,
  result_bucket,
  result_manifest_key,
  created_at,
  updated_at,
  finished_at
FROM jobs
WHERE id = :job_id
  AND tenant_id = :tenant_id;
```

### 21.2 Worker 在线状态

```sql
SELECT
  worker_id,
  instance_id,
  hostname,
  status,
  current_job_id,
  capabilities,
  last_heartbeat_at,
  last_heartbeat_at >=
    :client_now_utc8_minus_10_minutes AS online
FROM workers;
```

### 21.3 配置可用 Worker 数量

建议网站后端读取在线 Worker 的 `capabilities.profiles` 并在应用层计算。初期节点数量较少时不需要把 JSON 展开成关系表。

节点数量增加后，可增加 `worker_profiles` 关系表：

```sql
CREATE TABLE worker_profiles (
  worker_id VARCHAR(128) NOT NULL,
  instance_id CHAR(36) NOT NULL,
  profile_id VARCHAR(128) NOT NULL,
  ready TINYINT(1) NOT NULL,
  doctor_checked_at DATETIME(6) NULL,
  PRIMARY KEY (worker_id, profile_id)
) ENGINE=InnoDB;
```

---

## 22. 安全要求

### 22.1 MySQL

- RDS 强制 TLS；
- 禁止 `0.0.0.0/0` 白名单；
- 网站、Worker 和迁移程序使用不同账号；
- 网站账号不能更新 Worker 租约；
- Worker 账号不能修改执行配置；
- 数据库密码只通过环境变量或未提交的本地配置注入。

### 22.2 OSS

- 使用最小权限 RAM 角色或短期 STS；
- Worker 只读任务输入；
- Worker 只写当前租户、任务和 attempt 前缀；
- Worker 默认没有删除权限；
- 网站向浏览器返回短期签名 URL；
- 结果对象默认私有；
- 对输入和结果配置生命周期规则。

### 22.3 Worker

- 生产推理时禁用外部模型服务；
- 容器使用 `--network none`；
- 不允许任务参数指定本地路径；
- 不允许任务参数指定 Docker 镜像；
- 不允许任务参数注入命令行；
- 日志脱敏；
- 本地工作目录按 job/attempt 隔离。

### 22.4 网站

- 浏览器不能得到 MySQL 或 OSS 管理凭据；
- 所有查询都校验 `tenant_id`；
- 结果预览防止路径穿越；
- HTML 结果在 sandbox iframe 中展示；
- Markdown 先清理危险 HTML；
- 文件下载设置正确的 Content-Type 和 Content-Disposition；
- 不允许跨租户访问 job ID。

---

## 23. 网站页面实现要求

### 23.1 新建任务页面

必须包含：

1. 输入文件选择；
2. 执行配置选择；
3. 框架；
4. 固定版本；
5. 模式；
6. 适用场景；
7. 支持能力；
8. 质量等级；
9. 速度等级；
10. 当前可用 Worker 数；
11. 离线运行标识；
12. 不可用原因；
13. 可选参数表单；
14. 预计排队说明。

推荐按以下顺序展示：

```text
推荐配置
  MinerU 混合高精度

同框架其他模式
  MinerU 视觉模型
  MinerU 全量 OCR

其他框架
  Docling 标准精确
  Docling 标准快速
  PaddleOCR-VL 视觉解析
```

### 23.2 任务列表

至少显示：

- 文件名；
- 配置显示名称；
- 框架和固定版本；
- 模式；
- 状态；
- 页面进度；
- attempt；
- Worker；
- 创建时间；
- 耗时；
- 验证状态。

### 23.3 任务详情

建议采用文件阅览器布局：

```text
左侧：
  原文件
  转换中间结果
  最终结果
  验证结果

右侧：
  PDF / Markdown / HTML / JSON / 图片 / 日志预览
```

任务详情必须展示创建任务时保存的配置快照，而不是当前配置目录中的新描述。

### 23.4 配置不可用

网站不得隐藏所有不可用配置。建议保留展示并说明：

- 无在线 Worker；
- 模型缺失；
- Docker 不可用；
- GPU 不满足；
- 输入格式不支持；
- 配置已退役。

只有管理员禁用且不希望普通用户看到的配置可以完全隐藏。

---

## 24. 版本升级与兼容

### 24.1 新版本上线

1. 在隔离环境安装候选版本；
2. 创建新的固定版本 manifest；
3. 运行相同基准集；
4. 生成质量、性能和兼容性对比报告；
5. 创建新的 `execution_profile`；
6. 将状态设为 `candidate`；
7. 只允许测试租户或管理员选择；
8. 人工确认后改为 `stable`；
9. 旧配置继续保留。

### 24.2 不允许原地替换

以下变化必须创建新配置：

- MinerU 3.4.4 升级到其他版本；
- 模型 revision 或哈希变化；
- Docker 镜像 digest 变化；
- 模式底层参数语义变化；
- Document JSON 不兼容变化。

### 24.3 历史任务

历史任务必须保留：

- `profile_id`；
- `profile_revision`；
- `profile_snapshot`；
- 框架版本；
- 模式；
- 模型信息；
- Worker 版本；
- 结果清单；
- attempt。

即使旧配置已退役，网站仍应能显示历史任务使用了什么。

---

## 25. 监控与告警

建议至少监控：

- 排队任务数量；
- 最老排队任务等待时间；
- 每个配置的在线兼容 Worker 数；
- Worker 心跳延迟；
- 即将过期和已过期租约；
- 每个框架/模式的成功率；
- 每个框架/模式的平均每页耗时；
- GPU OOM；
- OSS 错误率；
- 数据库错误率；
- `NEEDS_REVIEW` 比例；
- 公式渲染失败率；
- 结果清单缺失；
- 孤立 attempt 目录数量。

推荐告警：

| 条件 | 级别 |
|---|---|
| Worker 超过 10 分钟无心跳 | 警告 |
| 所有稳定配置无兼容 Worker | 严重 |
| 活动任务租约过期 | 警告 |
| 同一配置连续 3 次框架失败 | 严重 |
| OSS 上传完成但数据库未成功 | 警告 |
| 模型完整性失败 | 严重 |

---

## 26. 数据保留与清理

建议策略：

- 输入文件：按业务要求保留；
- 成功 attempt：与任务结果同生命周期；
- 失败 attempt：保留 7–30 天用于诊断；
- 孤立输入：7 天后清理；
- 孤立 attempt：30 天后清理；
- 数据库任务和事件：长期保留或归档；
- 不自动删除用户明确要求保留的验证证据；
- 清理前必须确认对象不被 `result_manifest_key` 引用。

---

## 27. 基础设施建议

首期：

- OSS 与 RDS 使用同一地域；
- RDS MySQL 8.0；
- 基础版 1 核 1 GB、20 GB ESSD PL0；
- 若目标地域没有该规格，使用最小 1 核 2 GB；
- Worker 每约 60 秒轮询；
- 轮询增加 0–10 秒随机抖动；
- 固定小实例通常比持续轮询下的 Serverless 更可预测。

推荐 Worker 默认参数：

```yaml
poll_interval_seconds: 60
poll_jitter_seconds: 10
worker_heartbeat_seconds: 300
worker_stale_seconds: 600
lease_renew_seconds: 120
lease_ttl_seconds: 600
progress_min_interval_seconds: 60
max_attempts: 3
retry_delays_seconds: [60, 300, 900]
```

---

## 28. 验收测试

### 28.1 模式选择

- 网站能列出全部稳定配置；
- MinerU 三种模式可分别提交；
- Docling 两种模式可分别提交；
- PaddleOCR-VL 可提交；
- 不支持输入类型的配置被禁用；
- 无兼容 Worker 的配置显示正确原因；
- 浏览器不能提交任意未声明参数；
- 创建后的任务保存完整配置快照。

### 28.2 并发与租约

- 两个 Worker 同时抢单时只有一个获得同一 attempt；
- Worker 只领取支持的 `profile_id`；
- Worker 崩溃后 10 分钟可被接管；
- 旧 Worker 恢复后不能更新进度或成功状态；
- 取消任务后旧 Worker 不能提交成功。

### 28.3 OSS 与成功状态

- 输入未完成 `HEAD` 时不能创建正式任务；
- 上传失败不能出现假成功；
- 清单未上传不能成功；
- 清单 `HEAD` 失败不能成功；
- 网站只读取数据库指定的结果清单；
- 不同 attempt 不覆盖彼此。

### 28.4 幂等

- 相同幂等键和相同请求返回同一任务；
- 相同幂等键和不同模式返回冲突；
- 网络重试不会创建重复任务。

### 28.5 结果和验证

- 结果包含 Document JSON、Markdown、HTML 和原始输出；
- PDF、Markdown、HTML 可在任务详情页预览；
- 公式渲染失败有明确报告；
- 失败公式保留 LaTeX 源码和原始证据；
- 历史任务始终显示当时的框架、版本和模式。

---

## 29. 网站团队实施清单

网站团队可以按以下顺序实现：

1. 建立执行配置读取接口；
2. 在新建任务页增加配置选择器；
3. 显示框架、固定版本、模式、质量、速度和可用性；
4. 实现 OSS 上传与 `HEAD`；
5. 实现 SHA-256；
6. 实现幂等任务创建；
7. 实现任务状态查询；
8. 实现取消；
9. 实现重试为新任务；
10. 实现 Worker 在线和租约显示；
11. 实现结果清单读取；
12. 实现短期签名 URL；
13. 实现任务文件阅览器；
14. 实现跨租户权限检查；
15. 完成第 28 节验收测试。

---

## 30. 最终约定摘要

网站向用户展示的是**可发现、可验证、固定版本的执行配置**。任务创建时把配置解析为固定的：

```text
profile_id
framework
framework_version
mode
execution_options
profile_snapshot
```

Worker 只领取自身明确支持的 `profile_id`。MySQL 负责状态、抢锁、租约、进度和心跳；OSS 负责输入和结果文件。成功必须以数据库终态和经过验证的结果清单为准。

在当前稳定基线中，网站应提供六个可选执行配置：

```text
MinerU 3.4.4
  ├── hybrid-high
  ├── vlm-engine
  └── pipeline-ocr

Docling 2.114.0
  ├── standard-accurate
  └── standard-fast

PaddleOCR-VL 3.4.0
  └── paddle-vl
```

其中默认配置为：

```text
mineru-3.4.4-hybrid-high
```

任何框架、模型、镜像或模式语义升级都必须创建新的固定配置并保留旧配置，不能直接改变历史任务的解释方式。
