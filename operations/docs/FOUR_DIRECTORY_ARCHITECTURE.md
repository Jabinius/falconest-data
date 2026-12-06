# 四目录文档解析平台

业务实现只放在四个一级目录：

| 目录 | 责任 |
| --- | --- |
| `pipeline/` | 本地解析运行、适配器、模型/运行时资源、规范化和 HTML/Markdown/DOCX 导出 |
| `benchmarks/` | OmniDocBench 官方评测、补充数据集、冻结 holdout、样本、报告和版本候选 |
| `worker/` | MySQL/OSS 任务领取、租约、心跳、协议和 worker 专用配置/脚本 |
| `operations/` | 管理 API/UI、文档、迁移映射、测试、日志和运维脚本 |

## 执行约束

`pipeline` 的 `local` profile 是默认值，模型、wheel、JRE 和 Docker 镜像必须来自本地缓存，运行环境设置 `network_policy=none`。`online` 只能显式指定；结果标记为非严格本地结果，不进入默认 worker 或官方排名。

所有 registry 项都要有版本锁定的 manifest。实验/未运行对象使用 `experimental_not_promoted` 或 `not-runnable` 状态，doctor 失败时不能伪装为可用。

## 评测约束

OmniDocBench 评测调用 `benchmarks/tools/evaluate_omnidocbench_official.py`，使用固定 evaluator digest 和 Docker `--network none`。官方指标由原生 evaluator 计算：`Edit_dist`、公式 `CDM`、表格 `TEDS`、阅读顺序；本地 wrapper 只负责输入完整性、缺失输出、UTF-8、资源、耗时、网络和证据记录。

升级流程由 `benchmarks/tools/monitor_framework_upgrades.py` 管理：离线模式只检查本地 registry，`--online` 才查询官方 GitHub/PyPI；候选计划记录 baseline hash，绝不自动修改 registry 的 `current`。

## 兼容入口

根目录的 `start-admin.ps1`、`start-worker.ps1`、`convert.ps1`、`benchmark.ps1`、`doctor.ps1` 和 `install-local.ps1` 仅为兼容薄入口。旧包名和少量 junction 只用于旧测试/启动器/依赖链接，目标实现仍在四个业务目录；完整映射见 `operations/migrations/layout-map.json`。

## 证据状态

报告必须分别给出运行完整性、结构正确性、语义质量和人工金标准。样本不足、缺失页面、公式/表格/图片未核验时使用 `NEEDS_REVIEW`，不得以删样本、过滤异常或手工修补宣称 100%。
