# 本地 PDF → 富文本能力、样本充分性与补缺路线

更新时间：2026-07-30

## 结论

当前最强的完整本地配置是 Falconest 的
`Infinity-Parser2-Flash + conservative KaTeX syntax repair + conservative
table structure repair v2`：在固定的 14 页 olmOCR 开发集上完成 14/14 页，
通过 176/191 项官方事实测试（92.15%），表格达到 31/31，无缺页、无非法
UTF-8、无 evaluator 错误。底层 Infinity
原始结果为 169/191；确定性修复平均只增加约 0.016 秒/页，总计约
99.93 秒/页。

这不是 100%，也不支持“任意 PDF 必然完美转换”的结论。即使先读取 Gold
再从八个已测配置的结果中选择通过项，不可部署的 oracle 也只有
180/191（94.24%）；仍有 11 项所有配置都失败。

合理目标应拆成两层：

1. 对命名、冻结、可审计的测试集达到全部质量门槛。
2. 对未知文档提供可验证的高保真结果、置信度和 `requires_review`，不把
   弃权或人工修正计成自动成功。

## 实测能力差异

所有正式 profile 使用相同的 14 页开发集和 191 项官方 fact tests。

| 工具/模式 | 完整页 | 通过 | 得分 | 平均秒/页 | 主要结论 |
|---|---:|---:|---:|---:|---|
| OpenDataLoader 2.5 local-fast | 14/14 | 58/191 | 30.37% | 2.20 | 快；适合原生文本、字体、坐标、资源保留；公式和复杂表格事实为 0 |
| OpenDataLoader 2.5 local-cluster | 14/14 | 58/191 | 30.37% | 2.22 | 与 fast 的通过集合完全相同，不构成质量互补 |
| Docling 2.114 accurate | 14/14 | 90/191 | 47.12% | 20.77 | 标题、页眉页脚、常规表格较稳；扫描数学明显不足 |
| MinerU 3.4.4 hybrid-high | 14/14 | 151/191 | 79.06% | 50.17 | 当前模块化基线；旧扫描强，公式/表格仍有系统性缺口 |
| Infinity-Parser2-Flash 8.4M | 14/14 | 169/191 | 88.48% | 99.91 | 当前基础模型最佳；公式、表格强，但更慢、显存压力大 |
| Falconest Infinity + 保守公式修复 | 14/14 | 173/191 | 90.58% | 99.93 | 只修复严格不可渲染的环境外对齐符，不替换识别字符 |
| Falconest Infinity + 公式/表格保守修复 v2 | 14/14 | 176/191 | 92.15% | 99.93 | 当前开发集最佳；表格 31/31，结构规则不读取 Gold 且不改变可见文字 |
| PaddleOCR-VL 1.6 / vLLM | 14/14 | 134/191 | 70.16% | 11.90 | 很快且页面完整；但公式、表格弱于 Infinity/MinerU，对现有工具没有新增独有通过项 |

Infinity 8.4M 的分项结果：

| 类型 | 通过/总数 | 得分 |
|---|---:|---:|
| 公式 | 50/61 | 81.97% |
| 表格 | 28/31 | 90.32% |
| 阅读顺序 | 14/17 | 82.35% |
| 必须存在文本 | 48/51 | 94.12% |
| 必须不存在文本 | 29/31 | 93.55% |

### 资源边界实验

- 300 DPI、16,777,216 像素上限：12/14 页完成，两张旧扫描页 CUDA OOM；
  峰值 PyTorch 显存 16.04 GB，运行状态严格为 `PARTIAL_FAILURE`。
- 300 DPI、8,388,608 像素上限：14/14 页完成；峰值 PyTorch 显存
  10.74 GB；总耗时 1,398.76 秒。
- 降低像素预算不是无成本优化。部分长小字页变慢，最终质量必须用完整
  开发集重新评估，不能只补跑 OOM 页后拼分。

### PaddleOCR-VL 1.6 探索

原生 `paddle_dynamic` 路径在固定的单页 300 秒预算内没有产出，按失败保留；
随后使用隔离的 vLLM 0.12.0 CUDA 容器、固定本地权重和网络禁用的同一批
14 页重新实验。为了不让缺失的可选 `python-docx` 依赖掩盖已经完成的推理，
适配器使用固定 SHA-256 的最小 overlay，只调用上游 JSON 和 Markdown
保存接口，不改变识别结果。

- 完整性：14/14 页，缺页、非法 UTF-8、判分异常均为 0；
- 速度：166.6 秒/批，平均 11.9 秒/页；
- 官方事实：134/191（70.16%）；
- 分项：公式 35/61、表格 19/31、阅读顺序 14/17、
  必须存在 41/51、必须不存在 25/31；
- 互补性：对其余已测配置新增独有通过项为 0，Gold oracle 仍为 178/191。

因此 PaddleOCR-VL 1.6 是有价值的低时延候选，不是本机质量最佳配置，也不能
依据公开基准宣传值替代本地同条件实测。

### GLM-OCR 0.9B 本地探索

固定 `zai-org/GLM-OCR` revision
`ca5d8b3e287e52589e37c28385d9655ee4372f9d`，模型 11 个文件逐一通过
SHA-256，权重为 2,650,579,464 字节。先复用不修改依赖的 Docling 隔离
环境，只读验证 Transformers 能原生加载 `GlmOcrConfig` 与
`Glm46VProcessor`，再运行官方支持的 `Text Recognition:` 整页提示：

- 300 DPI、PDFium、BF16、网络禁用；
- 14/14 页完成，失败 0、非法 UTF-8 0；
- 543.43 秒，总平均 38.82 秒/页；
- 模型加载 1.66 秒，峰值显存 8.59 GB；
- 输出以平面文本为主，没有形成官方 SDK 两阶段流水线的 HTML 表格语义。

该结果不能直接套用模型卡的 API/OmniDocBench 成绩，因为本地缺少
PP-DocLayout-V3 布局阶段。全量事实评估还出现 48 个数学判分器错误：
Playwright 的 Node driver 无权 `lstat` 当前沙箱父目录。因此失败闭合
103/191 只是不可比较下界，已从正式排名和 oracle 排除。143 个没有判分
异常的测试中，它相对当前最佳仅有 1 个独有通过项，而该项是“删除可见页眉”
的目标冲突，对源文件完美转录没有价值。

为验证完整 SDK 的设计思想，进一步使用既有 Gold-free 文档图 bbox 裁剪古籍
页全部 26 个公式区域，并逐个调用 `Formula Recognition:`。26/26 完成，
约 20.42 秒。4 个当前含 `\dots` 或 GLM `&c` 证据的候选中：

- 2 个满足“恰好一个 `\dots`、恰好一个 `&c`、去掉 LaTeX 结构命令后全部
  字母数字完全一致”的保守门；
- 1 个把 `&c` 误读成 `ac`，拒绝；
- 1 个把指数 11 误读为 21，拒绝。

候选 v2 仅把两个通过门的 `\dots` 改为 `\&c`，不改任何字母数字。但这个
符号使 24 个旧扫描数学测试进入渲染比较分支，同一 Node 沙箱问题使目标项也
无法完成判分。因此它保留为“候选已生成、评估受阻”，当前最佳仍为干净的
176/191；不得把失败闭合 157/191 当成质量回退或新成绩。

### 公式候选与语法修复探索

对 17 组空间对齐的 Infinity/MinerU 公式候选使用固定本地 KaTeX 0.18.1
严格渲染审计，只发现 1 组“主候选失败、辅助候选成功”。直接按可渲染性选择
辅助候选后，完整开发集从 169/191 降至 168/191：MinerU 虽能渲染，却把
公式中的 `C` 识别为 `O`。该规则已拒绝并保留报告，证明“能渲染”不能代理
字符准确性。

更保守的规则只处理数学环境外的非法 `&`：

- 原片段必须被固定 KaTeX 严格拒绝；
- 修复片段必须被同一 KaTeX 接受；
- 只移除环境外对齐符，或把环境间对齐符改为纯间距；
- 不替换任何字母、数字或 LaTeX 命令；
- 不读取类别名或 Gold。

14 页中仅 2 个片段满足规则。完整复评为 173/191（90.58%），公式
54/61；相对 169/191 新增 4 个已核验通过项，原有通过项损失 0，判分异常 0。
这 4 项也是 MinerU 相对原始 Infinity 的互补项；在加入后续表格修复以前，
不可部署 oracle 为 178/191。

### 表格语义结构修复探索

在公式修复 v2 的字节输出上增加 Gold-free 表格规则，只操作 HTML 单元格
语义与跨列属性，不替换任何可见文本：

- 当短、非数字、等宽 `td` 行之后紧跟含数字数据行时，提升为
  `th scope="col"`；
- 由已确认的列标题宽度推断规范列数，将刚好多一列的全跨列分组行收敛到
  规范宽度并提升为 `th scope="colgroup"`；
- 对刚好多一个空单元格、且空位位于可判定边界/内部位置的汇总行做保守
  对齐；存在歧义或多个空位时不修改；
- 每次操作记录 `recognized_text_changed=false`，规则既不读取类别名，也
  不读取 Gold。

v1 触发 3 次操作，结果为 175/191、表格 30/31；v2 扩展分组标题和汇总行
规则，触发 21 次结构操作，结果为 176/191（92.15%）、表格 31/31。相对
v1 仅新增通过 `033c…_table_09`，丢失通过项 0；相对公式修复基线新增 3 项，
丢失 0。由于可见文本不变，此修复提升的是表格语义结构，不是 OCR 字符识别。
加入该配置后八配置 Gold oracle 为 180/191（94.24%），当前单一可部署配置
与 oracle 差 4 项。

### 源文件与 Gold 分歧审计

对当前最佳的 15 个官方失败项逐项渲染源 PDF（Poppler 300 DPI）并人工核对，
得到 8 项 Gold 错标、2 项评估目标冲突、1 项 Gold 与模型混合错误、4 项纯
模型错误；其中一个 Gold 错标项同时暴露相似度阈值边界异常。典型例子包括：

- 源公式为 `k'z'` 与 `k'C`，Gold 分别误标为 `k'x'` 与 `h'C`；
- 源古籍为 `-21x^5`，Gold 误标为 `-21x^3`，而模型又把源 `&c` 归一化为
  `\dots`，因此必须判为混合错误；
- 源小字使用拉丁 `To`、`N`，Gold 使用外形相同的希腊字符；
- 源专利的 field-number 位串是 `(1,0,0)`，Gold 错用了下一段 array-index
  的 `(0,1,1)`；
- 两个 `absent` 页眉测试要求删除源页可见文字，与“100% 保留原文件可见
  内容”的项目目标冲突。

这份审计不修改 Gold、不把人工结论加回官方分数、不用于运行时选择候选，也
不触碰冻结 holdout。官方可比结果仍是 176/191。详细逐项证据见
`benchmarks/reports/olmocr-dev-source-gold-disagreement-audit-20260730.json`。

## 互补性

MinerU 与 Infinity 的通过集合并不相同：

- 交集 144 项；
- MinerU 独有 7 项；
- Infinity 独有 25 项；
- 两者 Gold oracle 为 176/191（92.15%）。

加入 OpenDataLoader 和 Docling 后，Gold oracle 为 178/191（93.19%）：

- 公式 56/61；
- 表格 29/31；
- 阅读顺序 15/17；
- 必须存在 48/51；
- 必须不存在 30/31。

再纳入保守公式/表格修复和 PaddleOCR-VL 1.6 后，八配置诊断 oracle 为
180/191（94.24%）：公式 56/61、表格 31/31、阅读顺序 15/17、必须存在
48/51、必须不存在 30/31。这里的提升来自候选通过集合并集，依然不可部署。

这证明组合框架有价值，但 Gold oracle 只能说明“候选中曾出现正确答案”，
不能说明在不知道 Gold 时可以正确选择。部署前必须训练或制定只使用输入
特征、模型置信度和交叉一致性的路由策略。

### 不看 Gold 的块级融合探索

已实现统一文档图、块对齐、候选冲突、来源、置信度、阅读顺序冲突和
`requires_review`。融合决策只使用解析输出，不读取 Gold，Infinity 为主结果，
MinerU 作为辅助证据。14 页共记录：

- 一致块 157 个；
- 冲突块 50 个；
- 未对齐的辅助候选 74 个；
- 阅读顺序冲突 4 个；
- 12/14 页需要复核。

第一次结构化导出把公式/表格重新串行化，导致 163/191，比主解析器少 6 项；
该结果作为退化实验保留，没有覆盖或删除。修复为“主解析器 Markdown 字节级
保真，文档图仅提供审计和 HTML 结构”后恢复 169/191，与 Infinity 完全相同。
这证明文档图可以在不降质的前提下增加审计能力；该融合阶段本身没有自动选择
MinerU 的 7 个互补正确事实，因此融合本身的准确率提升为 0。

随后把无坐标系标记但数值明确处于 MinerU 规范化 0–1000 空间的 bbox 纳入
可审计推断，并按 IoU≥0.8 合并重复图片区域；只在主结果图片 alt 缺失时，
从空间重合的辅助候选补入 alt，并保持 `requires_review` 和字段级来源。
融合 v5 为 169/191，判分异常 0；其后独立的保守公式语法修复 v2 将当前最佳
提高到 173/191，表格语义结构修复 v2 进一步提高到 176/191。

真实离线富文本验收覆盖 14 份 HTML、383 个块：383/383 个块有独立复制按钮，
47/47 个公式经 KaTeX 成功渲染，12/12 个去重图片区域从源 PDF 哈希校验后按
144 DPI 裁剪并实际加载，图片占位符 0，远程资源引用 0。HTML 展示包装不改变
源 LaTeX；Markdown 中 2 个 invalid→valid 语法修复及其原值保存在文档审计中。
当前仍有 6 个图片区域缺少可信 alt，129 个块明确标记需要复核；区域截图也
不等于嵌入图片的二进制身份，因此这仍不是“100% 原文件还原”。

在此基础上新增了与语义层分离的逐页原貌视图。14 个源 PDF 均先通过 SHA-256
核对，再由本地 PDFium 以 144 DPI 渲染；14/14 个页面 PNG 已嵌入对应离线
HTML，并记录像素尺寸与 PNG SHA-256。独立重渲染复核得到 14/14 个字节哈希
一致，且 383/383 个语义块复制控件、47/47 个公式 LaTeX 注释、12/12 个区域图
仍完整，远程引用 0、无效 Unicode 文档 0。这个结果证明固定渲染器和参数下
的原貌参考层可重复，不证明可编辑语义、字体身份、跨渲染器输出或版式重建
达到 100%；原貌层在协议中明确标记 `semantic_score_affected=false`。

### 页面级路由探索

使用文件大小、页面宽高、页面面积、原生文本字符/词数、文本密度、图片数、
矢量对象数和旋转角度进行 leave-one-page-out 决策树桩实验，类别名不进入
特征。结果是：

- 全选 Infinity：169/191；
- Gold 页面级 oracle：169/191；
- leave-one-page-out 特征路由：169/191，14/14 折都选择 Infinity；
- 在全部开发页上拟合的宽度规则可在样本内保持 169/191 并降低估计时延，
  但只有 14 页，不能部署，也没有跨页泛化证据。

MinerU 的 7 个独有事实位于 Infinity 在整页总分仍更高的页面中。因此整页
路由无法获得 176/191 的两工具 fact oracle；下一步必须在文本块、公式、
表格和阅读顺序边级别融合。

### 共同失败前沿

八个已测配置共同失败的 11 项已经固定到 ID：

- 旧扫描数学公式 5 项；
- 长小字文本存在性 3 项；
- 阅读顺序 2 项；
- 应删除页眉文本 1 项。

其中源文件复核已确认多数并非运行时工具共同“识别错误”：11 项里包含 Gold
错标、目标冲突和真正模型缺陷。MinerU 相对原始 Infinity 独有的 7 项中有
6 项是旧扫描数学公式、1 项是表格；当前表格修复已吸收其中可由结构规则确定
的表格项。因此下一步重点是保持古籍符号（如 `&c`）、微小公式标记、小字
Unicode 字形身份、阅读顺序证据图，以及为“全文保留”和“正文净化”分别定义
可切换目标，不能用删掉源页文字来伪装通用 100%。

## 测试样本是否足够

现有样本已经足够推翻“少量合成样本成功即代表完美转换”的说法：

- 3 个合成混合内容案例，共 9 页，用于快速回归；
- OmniDocBench 固定修订的 120 页：70 页开发、50 页冻结 holdout；
- olmOCR-bench 固定修订的 21 个一页 PDF：14 页开发、7 页冻结 holdout，
  共 301 项事实测试，其中开发集 191 项；
- 公共冻结语料共 141 页。

但它仍不足以证明通用 100% 或“原文件 100% 还原”，缺少：

- 出版商、模板、文档家族互斥的自建双人标注语料；
- 四个 100–500 页完整长文档；
- 跨页表格、脚注延续、标题层级和章节连续性；
- 字体、字号、颜色、超链接、可选文本 span 的 Gold；
- 图片提取二进制身份、裁剪 IoU、图注关联和图表语义 Gold；
- 表单、签章、手写、RTL、化学式、异常 Unicode、透明/隐藏文本；
- 低 DPI、扭曲、阴影、拍照、压缩损伤和提示注入式页面；
- HTML DOM 与离线渲染截图的结构和视觉回归。

因此应继续构建更丰富样本。冻结 holdout 在路由、融合和后处理策略固定前
不得用于调参；本轮尚未使用 holdout。

### OmniDocBench 70 页全量基线

固定开发集已用 MinerU 3.4.4 `hybrid-high` 完成转换。主运行 66/70，
4 页因 Windows 嵌套输出路径过长而失败；第一次只缩短输入名仍为 0/4，
证明工作根也必须缩短。第二次保持四份 PDF 字节 SHA-256 不变，同时使用
短输入名与独立短工作根，恢复 4/4；合并实验因此为 70/70。原主运行和第一次
失败均保留，不作为“成功页”删除。

官方评测前盘点确认 70/70 个 Markdown、缺失 0、意外 0、非法 UTF-8 0、
Unicode 哨兵异常 0。锁定的官方镜像已通过 48/48 个单元测试及 CDM/TEDS
smoke test，但正式评分在容器启动前被沙箱的 Docker API 权限阻止，
所以 `official_metrics` 仍为 `null`。70/70 只代表运行完整，不能作为准确率；
不得用非官方替代分数填补该空缺。详见
`benchmarks/reports/omnidocbench-dev-mineru-baseline-analysis-20260730.md`。

## 建议的补缺框架

单一解析器不应承担全部任务。建议构建可追溯的级联：

1. **无损 PDF 保存层**：保留原 PDF、页面渲染、对象、字体、向量、链接、
   嵌入图片和坐标，任何语义转换都不能覆盖原始证据。
2. **确定性原生提取层**：原生文本、字体和资源优先走
   OpenDataLoader/PDF 对象解析，避免 VLM 改写字符。
3. **页面/区域分类器**：基于可观测特征判断原生/扫描、文本密度、版式、
   公式/表格/图像比例、旋转和输入像素规模。
4. **主解析器路由**：MinerU 作为较快模块化基线；Infinity 8.4M 用于
   复杂公式、表格和疑难扫描；超大页面先切块或受控降采样。
5. **专用识别器**：公式、表格、图表、化学式、手写和 OCR 使用独立专家，
   与主解析器做语义/渲染一致性检查。
6. **文档图融合**：以稳定 ID 保存页面、block、bbox、层级、阅读顺序、
   span、公式、单元格、图片、图注、来源工具、置信度和所有候选值。
7. **验证与弃权**：缺页、空输出、乱码、HTML 非法、公式不可渲染、表格
   形状冲突、候选矛盾或置信度未校准时进入 `requires_review`。
8. **多格式渲染**：从同一文档图生成 HTML、Markdown、JSON、DOCX 和纯文本。
   HTML 的 block/span 必须可单独选择复制；公式提供 MathML/LaTeX fallback，
   图片使用本地资源和稳定引用。
9. **自然语言转录**：叙述文本是派生视图，不能替代精确文本、公式、表格、
   图片、坐标、样式和 provenance。

## 仍需进行的关键实验

1. 在已达到 176/191 的保守公式/表格修复上继续增加可校准规则；只有实际分数继续
   提升且没有原有通过项或类别级回退时才接受，不使用 oracle 作为成绩。
2. 针对源审计确认的 5 个纯或部分模型错误，优先增加古籍延续符、微小公式
   标记和字符身份保真规则；Gold 错标与目标冲突不得通过篡改输出“修复”。
3. 评估内存高效注意力、分块预填充、量化与不同像素预算；每种配置独立命名，
   完整重跑，禁止覆盖失败实验。
4. 在已完成 70/70 预测的 OmniDocBench 开发集上解除 Docker 评测权限阻塞，
   用固定官方镜像补齐文本、公式 CDM、表格 TEDS 与阅读顺序指标；不得自算替代。
5. 扩展已实现的文档图离线 HTML，继续验证真实图片资源、MathML/LaTeX
   渲染、分段复制、无障碍语义和截图差异。
6. 加入长文档性能：峰值 RAM/VRAM、p50/p95 延迟、崩溃恢复、分页连续性。
7. 路由和融合策略冻结后只运行一次 frozen holdout；若再调参，必须开启新一轮。

## 其他必须纳入验收的因素

- 生产推理完全离线，模型、代码、提示词和依赖均固定哈希；
- UTF-8 严格解码，禁止 U+FFFD、NUL、无效代理项和 mojibake；
- PDF 中的提示注入文本不得改变转换规则或触发网络/命令；
- 字体和模型许可证、个人隐私、敏感文档留存策略；
- 确定性与重复运行差异；
- 可访问性：标题语义、表头 scope、图片 alt、阅读顺序；
- 原始证据、候选值、修复规则、人工操作的完整 provenance；
- “像素相同”和“语义相同”分开度量。扫描 PDF 本身不包含原始可编辑语义，
  因而真正的 100% 原文件恢复在信息论上可能不可判定，只能对明确 Gold 门槛验收。

## 审计入口

- 完整比较：`benchmarks/reports/olmocr-dev-comparison-20260729.json`
- 页面路由探索：
  `benchmarks/reports/olmocr-dev-page-router-exploration-20260729.json`
- Infinity 正式报告：
  `benchmarks/reports/olmocr-dev-infinity-parser2-flash-cfddc4106b0a-transformers-doc2json-fp16-p8388608-20260729.json`
- PaddleOCR-VL 1.6 正式报告：
  `benchmarks/reports/olmocr-dev-paddleocr-vl-3.7.0-paddle-vl-vllm-20260730.json`
- 块级融合退化报告：
  `benchmarks/reports/olmocr-dev-falconest-fusion-1.0-infinity-primary-mineru-audit-20260730.json`
- 块级融合无损审计报告：
  `benchmarks/reports/olmocr-dev-falconest-fusion-1.0-infinity-primary-mineru-audit-lossless-v2-20260730.json`
- 当前块级融合 v5 报告：
  `benchmarks/reports/olmocr-dev-falconest-fusion-1.0-infinity-primary-mineru-audit-lossless-v5-20260730.json`
- 当前最佳保守公式修复报告：
  `benchmarks/reports/olmocr-dev-falconest-fusion-1.1-conservative-katex-syntax-repair-v2-20260730.json`
- 当前最佳保守公式/表格结构修复报告：
  `benchmarks/reports/olmocr-dev-falconest-fusion-1.2-conservative-katex-table-structure-repair-v2-allchecked-20260730.json`
- 剩余失败源文件—Gold 分歧审计：
  `benchmarks/reports/olmocr-dev-source-gold-disagreement-audit-20260730.json`
- GLM-OCR 整页本地实验分析：
  `benchmarks/reports/glm-ocr-local-whole-page-analysis-20260730.json`
- GLM-OCR 公式区域与古籍延续符修复探索：
  `benchmarks/reports/formula-continuation-repair-exploration-20260730.json`
- 公式修复接受/拒绝对照：
  `benchmarks/reports/olmocr-dev-formula-repair-comparison-20260730.json`
- 公式候选渲染审计：
  `benchmarks/reports/olmocr-dev-formula-candidate-renderability-20260730.json`
- 离线富文本与图片资产验收：
  `benchmarks/reports/olmocr-dev-fusion-richtext-audit-20260730.json`
- 当前最佳 v2 离线富文本验收：
  `benchmarks/reports/olmocr-dev-fusion-richtext-audit-v2-20260730.json`
- 逐页原貌层与富文本完整性审计：
  `benchmarks/reports/olmocr-dev-richtext-facsimile-audit-v1-20260730.json`
- OmniDocBench 70 页基线审计：
  `benchmarks/reports/omnidocbench-dev-mineru-baseline-analysis-20260730.md`
- OmniDocBench 官方评测器锁：
  `benchmarks/reports/omnidocbench-official-evaluator-lock-20260730.json`
- 样本覆盖定量缺口：
  `benchmarks/reports/pdf-sample-coverage-gap-20260730.json`
- 高像素失败报告：
  `benchmarks/reports/olmocr-dev-infinity-parser2-flash-cfddc4106b0a-transformers-doc2json-fp16-p16777216-partial-20260729.json`
- 实验协议：`benchmarks/research/EXPERIMENT_PROTOCOL.md`
- 样本扩展计划：`benchmarks/research/SAMPLE_EXPANSION.md`
