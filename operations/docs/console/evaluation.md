# 评测

正式比较直接使用 OmniDocBench 官方 end-to-end evaluator。摘要只读取官方标注集合和最新正式 scorecard，显示文本 `Edit_dist`、公式 `CDM`、表格 `TEDS`、阅读顺序 `Edit_dist` 及预测完整性。

正式记录必须同时提供 ground-truth 路径与 SHA-256、evaluator 镜像/config hash、split 和网络策略。公开工具与本地流水线分开显示。线性代数教材是 source-derived exploratory reference，不可用于正式排名或官方结论。

