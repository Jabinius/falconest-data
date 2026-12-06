# 评测参考标注术语

项目新代码使用公开评测工具的标准名称，不再把 `Gold` 作为字段或业务概念。

| 用途 | 标准名称 |
| --- | --- |
| 评测参考答案 | `ground_truth` |
| 人工确认的参考数据 | `human_verified_reference` |
| 合成样本参考数据 | `synthetic_reference` |
| 从 PDF 自动提取的参考草稿 | `source_derived_reference` |
| 冻结测试参考数据 | `holdout_reference` |

OmniDocBench 官方配置使用 `ground_truth` 和 `GT`。历史报告中的 `gold_path`、`gold` 和包含 `gold` 的文件名只作为兼容证据读取，不在新报告、API 或页面中新增。

参考数据只能用于离线评测。运行时不得读取冻结测试参考数据，也不能把由 PDF 自动提取的草稿当作语义真值。

新 API 使用 `ground_truth_path`、`reference_metrics` 和 `reference_available`。旧字段暂时保留兼容读取，迁移完成后再移除。
## 线性代数教材的评测边界

`linear-algebra-strang-5e-source-ground-truth-v1.json` 是从 PDF 对象和文本层生成的源一致性草稿，状态为 `DRAFT_SOURCE_GROUNDED_NEEDS_REVIEW`，不是权威语义参考答案。它只能用于探索性源一致性诊断，不能用于 OmniDocBench 正式分数、工具排名或 100% 结论。

公开工具/模型与本地自研流水线分组排名；两组都只能使用同一评测集上的可比较本地结果。
## OmniDocBench 正式比较原则

正式比较的最小单位不是一个“分数”，而是以下四项绑定关系：

1. 相同的输入页面集合；
2. OmniDocBench 官方 JSON 标注及其固定 revision/hash；
3. 官方 `end2end` evaluator 和固定配置；
4. 预测目录、缺页和失败输出均按原样交给 evaluator。

官方 `end2end` 评测使用 JSON 标注保留类别、属性、忽略标记和阅读顺序；不要把 Markdown 对 Markdown 的结果当成正式主结果。正式指标包括文本 `Edit_dist`、公式 `CDM`、表格 `TEDS` 和阅读顺序 `Edit_dist`，并同时记录页覆盖率、乱码、运行资源和失败原因。

当前本地可用的 OmniDocBench v1.7 标注分为：完整 1651 页官方全集，以及从同一官方标注冻结出的 70 页开发集和 50 页 holdout 子集。后两者的标注来源仍是官方，但 split 是本地冻结的，不能直接宣称为官方排行榜结果。

线性代数教材的 `source-ground-truth` 是从该 PDF 的文字层和对象层推导的结构草稿；它没有独立人工确认的公式 LaTeX、表格 HTML 和语义阅读顺序。因此它只能做源一致性和结构诊断，不能进入 OmniDocBench 分数、工具排名或“准确率”结论。
