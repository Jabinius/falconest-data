# OmniDocBench dev-70 / MinerU 3.4.4 基线审计

## 结论

MinerU 3.4.4 `hybrid-high` 已对固定的 OmniDocBench v1.7 开发集完成
70/70 页预测，冻结的 50 页 holdout 未使用。这个结果证明运行与输出工件完整，
不等于识别准确率；官方文本、公式、表格和阅读顺序分数尚未生成。

## 转换完整性

| 阶段 | 完成 | 失败 | 用时 | 结论 |
|---|---:|---:|---:|---|
| 主运行 | 66/70 | 4 | 2862.27 秒 | 4 页均在 Windows 嵌套输出路径落盘时触发 `FileNotFoundError` |
| 恢复 A：只缩短输入名 | 0/4 | 4 | 129.90 秒 | 恢复工作根仍过长，策略不足；失败报告保留 |
| 恢复 B：短输入名与短工作根 | 4/4 | 0 | 135.81 秒 | 四份 staged PDF 与原 PDF 的 SHA-256 全部一致 |
| 合并实验 | 70/70 | 0 | 2998.08 秒 | 原始失败证据和两轮恢复证据均保留 |

恢复 B 只改变输入文件名和隔离工作目录，不改变 PDF 字节、模型、模式、提示或
判分条件，因此是平台兼容修复，不是内容层调参。恢复 A 的 0/4 不被覆盖或删除。

## 预测工件盘点

- 预期 Markdown：70；
- 实际 Markdown：70；
- 缺失：0；
- 意外文件：0；
- 非法 UTF-8：0；
- U+FFFD、NUL 或无效代理项哨兵：0。

上述检查只证明工件完整且可解码，不能证明正文、公式、表格或阅读顺序正确。

## 官方评测器状态

官方仓库固定在 commit
`193627ae9e97d89188468ed1ee3b7a856ff76044`，评测镜像固定为
`ghcr.io/zeng-weijun/omnidocbench-eval@sha256:6116ad72172e763b5c43e963d5efebf2093f2362b975f58156ce4f6c9142e617`。
运行时自检通过 48/48 个官方单元测试，CDM 与 TEDS smoke test 均通过；
开发 Gold 为 70 页，SHA-256
`7cfb429de003e42754917af3cda731ca70299e3f1b4dc1686e7800a13e3b559a`。

本轮正式评分在容器启动前被本地沙箱拒绝访问 Docker API：
`permission denied while trying to connect to the docker API`。因此：

- `official_summary = null`；
- `official_metrics = null`；
- 不发布自算或替代分数；
- 不把 70/70 预测完整性称为 100% 识别率；
- 解除 Docker 权限后，必须继续使用同一固定镜像、同一配置和同一 70 份预测。

## 指标范围

锁定配置包含：

- 文本块：Edit distance；
- 显示公式：Edit distance、CDM；
- 表格：TEDS、Edit distance；
- 阅读顺序：Edit distance；
- 匹配策略：`quick_match`；
- 每阶段 worker：4；
- 缺失预测按空页计分，转换失败不从评测集合移除。

## 审计工件

- 主实验：`benchmarks/runs/omnidocbench-dev-20260730/mineru-hybrid-high/experiment.json`
- 第一次恢复：
  `benchmarks/runs/omnidocbench-dev-20260730/mineru-hybrid-high-short-path-recovery/experiment.json`
- 短工作根恢复：
  `benchmarks/runs/omnidocbench-dev-20260730/mineru-hybrid-high-short-root-recovery-v2/experiment.json`
- 合并实验：
  `benchmarks/runs/omnidocbench-dev-20260730/mineru-hybrid-high/merged-experiment-short-root.json`
- 评测器锁：
  `benchmarks/reports/omnidocbench-official-evaluator-lock-20260730.json`
- Docker 权限失败报告：
  `benchmarks/reports/omnidocbench-dev-mineru-3.4.4-hybrid-high-20260730.json`

