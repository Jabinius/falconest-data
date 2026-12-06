# Falconest 网站与文档算力节点对接协议

协议版本：3.0.1  
文档状态：可实施兼容修订  
更新时间：2026-07-28

## 1. 修订目标

3.0.1 保持 3.0 的七对象发布方式，修正 Manifest 自引用、调试归档角色、
缺失置信度和跨框架原子块定义。3.0 发布目录不可修改，历史结果由网站兼容层
只读展示。

## 2. 输出协议

每个成功或需复核的 attempt 固定发布：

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

Manifest 最后上传，但不把自身列入 `artifacts`。`artifacts` 必须恰好包含
六项：`structured`、`markdown`、`plain_text`、`preview_html`、
`validation`、`debug`。五个网页入口写入 `entrypoints`，调试 ZIP 仅供运维下载。

## 3. Document JSON

`document.json` 必须通过同目录 Schema。正文使用全局 `blocks[]`，每块只表达
一种语义；页眉和页码不进入正文阅读流。阅读顺序从 0 连续递增，页码从 1
开始。置信度缺失时写 `null` 和 `confidence_source=unavailable`，不得伪造 0。

图片使用稳定 `asset_ref` 并与 HTML 的 `data-asset-ref` 对齐。表格同时提供
二维单元格、Markdown、TSV，可附带跨行跨列信息。

## 4. HTML 和复制

HTML 必须自包含且不得访问公网资源。每个可操作块包含 `data-block-id`；
图片包含 `data-asset-ref`；公式保留
`<annotation encoding="application/x-tex">`。网站在隔离 iframe 中预览，
全文复制读取 `plain_text`，逐块复制读取 Document JSON。

## 5. 发布与终态

Worker 在离线环境使用固定的本地 Schema。前六个对象上传后逐一执行 OSS
`HEAD`，Manifest 通过 Schema 和关联校验后最后上传。结构或完整性错误进入
`FAILED_FINAL/OUTPUT_SCHEMA_INVALID`；结构有效但质量失败时发布结果并进入
`NEEDS_REVIEW`；其余进入 `SUCCEEDED`。

## 6. 版本握手

执行配置、任务快照和 Worker capabilities 都声明 `output_protocol_version`。
Worker 只能领取自身支持的输出版本。3.0.1 Worker 版本为 0.4.0，任务运行时
不得从 OSS 动态下载协议或 Schema。
