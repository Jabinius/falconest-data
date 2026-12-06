#!/usr/bin/env python3
"""Idempotently add the reviewed 4.17/4.18 entries to the minified HTML artifact."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HTML_PATH = ROOT / "doc" / "文档解析框架设计经验.html"

NAV_4_16 = (
    '<a class="l3" href="#4-16-完整同源评测推翻困难子集结论时-应以完整结果为准">'
    "4.16 完整同源评测推翻困难子集结论时，应以完整结果为准</a>"
)
NAV_ADDITION = (
    '<a class="l3" href="#4-17-区域-gold-要先于区域专家实验">'
    "4.17 区域 Gold 要先于区域专家实验</a>"
    '<a class="l3" href="#4-18-florence-2-图片语义探索-速度合格不代表内容合格">'
    "4.18 Florence-2 图片语义探索：速度合格不代表内容合格</a>"
)
NAV_4_18 = (
    '<a class="l3" href="#4-18-florence-2-图片语义探索-速度合格不代表内容合格">'
    "4.18 Florence-2 图片语义探索：速度合格不代表内容合格</a>"
)
NAV_4_19 = (
    '<a class="l3" href="#4-19-图片必须拆成文字层与语义层-glm-ocr-固定-5-图证据">'
    "4.19 图片必须拆成文字层与语义层：GLM-OCR 固定 5 图证据</a>"
)
NAV_4_20 = (
    '<a class="l3" href="#4-20-paddleocr-vl-固定-5-图-速度与非空率不能替代正确率">'
    "4.20 PaddleOCR-VL 固定 5 图：速度与非空率不能替代正确率</a>"
)
NAV_4_21 = (
    '<a class="l3" href="#4-21-整页强模型不一定是图片区域专家-infinity-profile-被拒绝">'
    "4.21 整页强模型不一定是图片区域专家：Infinity Profile 被拒绝</a>"
)
BODY_ANCHOR = '<h2 id="5-推荐框架结构">5. 推荐框架结构</h2>'
BODY_ADDITION = '''<h3 id="4-18-florence-2-图片语义探索-速度合格不代表内容合格">4.18 Florence-2 图片语义探索：速度合格不代表内容合格</h3>
<p>图片语义固定 5 区域使用 <code>microsoft/Florence-2-large-ft</code> 做了不可计分探索。旧提交
只有 pickle 权重，在当前沙箱中反序列化会申请约 1.54 GB 连续内存并失败；主线提交
<code>4a12a2b...</code> 新增 1,540,980,506 字节 safetensors，SHA-256 与官方公开值一致，解决
了权重映射问题。Transformers 5.14 与旧配置 API 不兼容，4.57.6 能加载但遇到 4.50+
空 KV-cache 变化，因此实验固定到上游未合并 PR #42 的
<code>7c0fd5647b7d9dc0670820f053197167946cc26f</code>。审计确认相对主线模型代码仅有 10 处空
缓存保护，权重不变。未合并补丁必须保留候选身份，不能写成官方稳定版本。</p>
<p>固定环境为 Torch 2.8.0+cu128、Transformers 4.57.6、timm 0.9.16、float16、eager
attention。当前报告中模型加载 1.180 秒，约占 1469.5 MiB GPU；5 图共 15 个任务
（MORE_DETAILED_CAPTION、OCR、DENSE_REGION_CAPTION）执行 6.783 秒，15/15 有原始
输出、Unicode 替换字符 0，但 Dense Region 仅 1/5 非空。这些是运行健康指标，不是
准确率。</p>
<p>逐图目视诊断发现 5/5 都有明显实质错误：数学图被误称为三角形且公式标签混乱；
M/m/N/n 书写练习产生“1 到 12 虚线”等幻觉；GDP 排名图误解坐标并重复国家；篮球
照片主体语义较接近，但人名、动作词和人物身份错误；“中国梦 / 我的梦”被漏读并
幻觉成公司文字。因此 Florence-2 可作为低成本 caption 候选或图片类型探针，不能
单独作为高保真数学图、图表、细粒度 OCR 或中文图文语义专家，更不能在双人 Gold
就绪前晋级融合策略。</p>
<p>这次实验还给出三条工程规则：优先 safetensors，避免 pickle 的安全和内存放大；
远程模型代码只能在沙箱内运行，沙箱外执行必须明确说明风险并获专门授权；模型加载、
非空输出和低耗时只证明“能运行”，必须与逐项语义 Gold 分离。</p>
'''
AUDIT_ADDITION = '''<p>本节审计入口：<code>benchmarks/reports/florence-2-picture-semantics-fixed5-20260803.json</code>、
<code>benchmarks/reports/florence-2-picture-semantics-fixed5-qualitative-audit-20260803.json</code> 与
<code>scripts/run_florence_picture_semantics_experiment.py</code>。</p>
'''
BODY_4_19 = '''<h3 id="4-19-图片必须拆成文字层与语义层-glm-ocr-固定-5-图证据">4.19 图片必须拆成文字层与语义层：GLM-OCR 固定 5 图证据</h3>
<p>同一 5 个图片区域又使用固定提交 <code>zai-org/GLM-OCR@ca5d8b3...</code> 的
<code>Text Recognition:</code> 提示采集输出。该模型由 Transformers 5.14.1 原生支持，不需要
<code>trust_remote_code</code>；2,650,579,464 字节 safetensors 的 SHA-256 已由下载清单验证。
当前报告中模型加载 1.353 秒，约占 2112.2 MiB GPU，5 图识别 3.938 秒，5/5 非空，
Unicode 替换字符 0。</p>
<p>开发者目视诊断显示：数学图的 x_2、x、x^T a、a、x_1 和教材的 M/m/N/n 基本正确；
图表恢复大多数国家、排名和年份；篮球图恢复 Coby White 与 dunks；中文格恢复全部
“中国梦 / 我的梦”字符。但 4/5 仍有明显转录缺陷，包括漏原点 0、IMF 误作 IME、
Wembanyama 拼错且句子截断、中文多插入空格。这仍不是双人 Gold 分数，也未证明任何
一项 exact match。</p>
<p>与 Florence 对照后，图片区域至少应拆成三份合同：GLM-OCR 一类模型负责可见文字；
图表/数学图结构专家负责轴、关系、趋势和符号身份；通用视觉语言模型负责自然语言
描述。OCR 输出不能冒充图片语义，caption 也不能替代逐字文本。当前 GLM 只进入正式
Gold 后的可见文字候选池，不直接晋级融合。</p>
<p>本节审计入口：<code>benchmarks/reports/glm-ocr-picture-regions-text-fixed5-20260803.json</code>、
<code>benchmarks/reports/glm-ocr-picture-regions-text-fixed5-qualitative-audit-20260803.json</code> 与
<code>scripts/run_glm_ocr_picture_regions_experiment.py</code>。</p>
'''
BODY_4_20 = '''<h3 id="4-20-paddleocr-vl-固定-5-图-速度与非空率不能替代正确率">4.20 PaddleOCR-VL 固定 5 图：速度与非空率不能替代正确率</h3>
<p>同一 5 个图片区域通过固定模型 <code>PaddlePaddle/PaddleOCR-VL-1.6@66317acc...</code>、
vLLM 0.12.0 候选服务运行。Docker Desktop 未把声明的 8118 端口发布到宿主机，但容器
内健康接口与模型列表均正常，因此使用容器内同一 OpenAI 兼容 HTTP 接口采集结果；
这只改变请求传输位置，没有改变模型、权重、图片、提示词或生成参数。5 图共执行 6 个
任务，耗时 5.398 秒，6/6 非空，Unicode 替换字符 0。</p>
<p>直接目视原图与输出后，5/5 均存在明显转录缺陷：线性代数图只输出 x_2 与 x_1，
漏掉 0、x、x^T a 和 a；M/m/N/n 书写图被误读为箭头和数字；图表专用提示虽产生表格
形状，但年份被截成 10、22、30†，数值不能视为精确数据；篮球照片只返回零碎广告或
球衣文字，既漏下方图注，也没有场景语义；中文图恢复全部字符和两行顺序，但逐字插入
空格并丢失阶梯网格。因此服务健康、非空、无乱码、速度快只说明可以运行，不能推导
图片文字、图表结构或图片语义正确。</p>
<p>三模型固定 5 图的非 Gold 证据支持一个明确的架构结论：Florence 类 caption、GLM
类可见文字 OCR、Paddle 的文档/图表提示各有不同偏置，任何一个都不能统管图片区域。
下一步必须先用双人 Gold 分别计量可见文字、必要事实、禁止事实、图表数据和结构，再
冻结按区域类型与置信冲突触发的路由。当前 Paddle 结果保持不可计分、未推广；Docker
端口发布异常登记为基础设施故障，不得记为模型失败，也不得因容器内调用而跳过样本。</p>
<p>本节审计入口：<code>benchmarks/reports/paddleocr-vl-picture-regions-fixed5-20260803.json</code>、
<code>benchmarks/reports/paddleocr-vl-picture-regions-fixed5-qualitative-audit-20260803.json</code> 与
<code>scripts/run_paddle_vllm_picture_regions_experiment.py</code>。</p>
<p>三个报告还被对齐为一个 5 图 × 3 提供者的候选束：按图片 SHA-256 强制同源，每个
候选保留模型 revision、任务角色、输出和耗时；<code>selection=null</code>，未读取 Gold
或审阅草稿，也不执行自动择优。它是后续 Gold 评分路由的输入接口，不是融合结果。
审计入口：<code>benchmarks/reports/picture-region-three-provider-candidate-bundle-fixed5-20260803.json</code>
与 <code>scripts/build_picture_region_candidate_bundle.py</code>。</p>
'''
BUNDLE_4_20 = '''<p>四个报告还被对齐为一个 5 图 × 4 提供者的候选束：按图片 SHA-256 强制同源，每个
候选保留模型 revision、任务角色、输出和耗时；<code>selection=null</code>，未读取 Gold
或审阅草稿，也不执行自动择优。它是后续 Gold 评分路由的输入接口，不是融合结果。
审计入口：<code>benchmarks/reports/picture-region-four-provider-candidate-bundle-fixed5-20260804.json</code>
与 <code>scripts/build_picture_region_candidate_bundle.py</code>。</p>
'''
BODY_4_21 = '''<h3 id="4-21-整页强模型不一定是图片区域专家-infinity-profile-被拒绝">4.21 整页强模型不一定是图片区域专家：Infinity Profile 被拒绝</h3>
<p>本地已固定的 <code>infly/Infinity-Parser2-Flash@cfddc410...</code> 在 14 页 olmOCR
开发集上曾达到 169/191，说明它是有价值的整页文档候选。为检验这种优势能否迁移到
图片区域，同样 5 图使用官方 <code>doc2json</code> 提示、FP16、4096 token、8M 像素
上限离线运行；没有读取图片 Gold、caption 或审阅草稿。</p>
<p>结果是 5/5 JSON 均可解析、Unicode 替换字符 0，但每张图都只输出一个
<code>figure</code>，且 <code>text</code> 为空，可用文字或图片语义为 0/5。这不是随机
退化：官方提示明确规定 figure 文本必须为空，因此该 profile 的合同本来就是定位图片，
而不是解释图片。把 JSON 有效率当准确率会产生最典型的虚假成功。</p>
<p>性能同样不适合高频区域路由：模型加载 14.667 秒，5 图推理 533.307 秒，平均每区域
106.661 秒；100 个同类区域线性外推约 10,666 秒。该外推不是 100 页转换耗时，不能
直接与 1,800 秒/100 页合同混算，但足以说明当前缺少快速线性注意力扩展的 Torch 回退
路径不应成为默认图片专家。结论只拒绝当前 doc2json 图片文字/语义 profile，不撤销
Infinity 的整页开发集证据。</p>
<p>这次反例确立了路由资格规则：工具必须按目标区域角色单独评测；整页总分、合法 JSON、
非空响应、版面框命中和 OCR/caption/语义能力不能互相替代。拒绝的候选仍进入证据束，
保留 revision、输出与耗时，但永远不能被无 Gold 自动选择。</p>
<p>审计入口：<code>benchmarks/reports/infinity-parser2-flash-picture-regions-fixed5-20260804.json</code>、
<code>benchmarks/reports/infinity-parser2-flash-picture-regions-fixed5-qualitative-audit-20260804.json</code>
与 <code>scripts/run_infinity_picture_regions_experiment.py</code>。</p>
'''
ENGINEERING_PERF = '''<li>运维聚合不能在每个 run 内重复递归扫描报告树。本次将 <code>run.json</code> 查找改为
单次索引，核心聚合由 8.487 秒降至 0.312 秒；实际 API/前端代理均约 0.51 秒。后台
性能指标与 PDF 转换耗时必须分开记录。</li>
'''
ENGINEERING_ANCHOR = '<h2 id="8-当前优先级">8. 当前优先级</h2>'
COVERAGE_ANCHOR = '<h3 id="4-7-样本是否足够">4.7 样本是否足够</h3>'
COVERAGE_V2_PREVIOUS = '''<p>截至 2026-08-04，正式可比开发证据已从 14 页扩展为两个口径分离的公开集合：
olmOCR 14 页/191 条事实，以及 OmniDocBench dev70 的官方整页指标；后者 MinerU
overall 86.7540、Docling 67.0546。另有 417 页确定性合成开发集，其中 17 页带语义
Gold、400 页只验证连续性/性能。公共冻结 holdout 仍为 57 页，未用于调参。</p>
<p>困难区域候选新增 formula5 与 region15（表格、阅读顺序、图片语义各 5），但 20/20
仍待两名独立审阅者，当前可计分项为 0。图片 fixed-5 已覆盖 Florence、GLM-OCR、
PaddleOCR-VL 与 Infinity 四类路径，并保留全部输出和失败诊断；由于图片语义 Gold
尚未完成，这只能证明方法偏置与失败模式足够多样，不能形成正式排名。</p>
<p>更新后的覆盖矩阵有 15 个关键轴，直接轴仅 5/10 达到预设数量；混合文字、繁体中文、
数学页、图片语义、跨页表格、真实长文档、表单/手写、真实 DOM 样式与跨平台复制仍
不足。当前样本足以否证“已普遍达到 100%”，也足以比较 dev70 上的整页工具，但不足
以证明通用 100%，不足以选择区域专家，更不足以解锁 holdout。审计入口：
<code>benchmarks/reports/pdf-evaluation-coverage-v2-20260804.json</code>。</p>
'''
COVERAGE_V2 = '''<p>截至 2026-08-04，正式可比开发证据已从 14 页扩展为两个口径分离的公开集合：
olmOCR 14 页/191 条事实，以及 OmniDocBench dev70 的官方整页指标；后者 MinerU
overall 86.7540、Docling 67.0546。另有 417 页确定性合成开发集，其中 17 页带语义
Gold、400 页只验证连续性/性能。公共冻结 holdout 仍为 57 页，未用于调参。</p>
<p>困难区域现在有 formula5、表格 5、阅读顺序 5，以及扩展后的图片语义 20 个候选；旧
region15 中的图片 fixed-5 是这 20 项的可复现子集，因此去重后共 35/35 项仍待两名
独立审阅者，当前可计分项为 0。20 个图片区域来自 19 页，覆盖 9 种来源、4 种语言
标签和 5 种版式；选择只使用 figure 类别、属性和几何面积，不读取 caption、模型输出
或失败分数。Florence、GLM-OCR、PaddleOCR-VL 与 Infinity 的 fixed-5 输出和失败诊断
仍完整保留；在图片语义 Gold 完成前，这些结果不能形成正式排名。</p>
<p>更新后的覆盖矩阵有 15 个关键轴，直接轴仅 5/10 达到预设数量；混合文字、繁体中文、
数学页、图片语义 Gold、跨页表格、真实长文档、表单/手写、真实 DOM 样式与跨平台复制仍
不足。当前样本足以否证“已普遍达到 100%”，也足以比较 dev70 上的整页工具，但不足
以证明通用 100%，不足以选择区域专家，更不足以解锁 holdout。审计入口：
<code>benchmarks/reports/pdf-evaluation-coverage-v2-20260804.json</code>、
<code>benchmarks/gold-candidates/image-semantics-candidates-20-20260804.json</code>。</p>
'''


def main() -> None:
    html = HTML_PATH.read_text(encoding="utf-8")
    if COVERAGE_V2_PREVIOUS in html:
        html = html.replace(COVERAGE_V2_PREVIOUS, COVERAGE_V2, 1)
    elif COVERAGE_V2 not in html:
        if html.count(COVERAGE_ANCHOR) != 1:
            raise RuntimeError("expected one section 4.7 anchor")
        html = html.replace(COVERAGE_ANCHOR, COVERAGE_ANCHOR + COVERAGE_V2, 1)
    if NAV_ADDITION not in html:
        if html.count(NAV_4_16) != 1:
            raise RuntimeError("expected one 4.16 navigation anchor")
        html = html.replace(NAV_4_16, NAV_4_16 + NAV_ADDITION, 1)
    if NAV_4_19 not in html:
        if html.count(NAV_4_18) != 1:
            raise RuntimeError("expected one 4.18 navigation anchor")
        html = html.replace(NAV_4_18, NAV_4_18 + NAV_4_19, 1)
    if NAV_4_20 not in html:
        if html.count(NAV_4_19) != 1:
            raise RuntimeError("expected one 4.19 navigation anchor")
        html = html.replace(NAV_4_19, NAV_4_19 + NAV_4_20, 1)
    if NAV_4_21 not in html:
        if html.count(NAV_4_20) != 1:
            raise RuntimeError("expected one 4.20 navigation anchor")
        html = html.replace(NAV_4_20, NAV_4_20 + NAV_4_21, 1)
    if 'id="4-18-florence-2-图片语义探索-速度合格不代表内容合格"' not in html:
        if html.count(BODY_ANCHOR) != 1:
            raise RuntimeError("expected one section 5 body anchor")
        html = html.replace(BODY_ANCHOR, BODY_ADDITION + BODY_ANCHOR, 1)
    if AUDIT_ADDITION not in html:
        if html.count(BODY_ANCHOR) != 1:
            raise RuntimeError("expected one section 5 body anchor")
        html = html.replace(BODY_ANCHOR, AUDIT_ADDITION + BODY_ANCHOR, 1)
    if 'id="4-19-图片必须拆成文字层与语义层-glm-ocr-固定-5-图证据"' not in html:
        if html.count(BODY_ANCHOR) != 1:
            raise RuntimeError("expected one section 5 body anchor")
        html = html.replace(BODY_ANCHOR, BODY_4_19 + BODY_ANCHOR, 1)
    if 'id="4-20-paddleocr-vl-固定-5-图-速度与非空率不能替代正确率"' not in html:
        if html.count(BODY_ANCHOR) != 1:
            raise RuntimeError("expected one section 5 body anchor")
        html = html.replace(BODY_ANCHOR, BODY_4_20 + BODY_ANCHOR, 1)
    if BUNDLE_4_20 not in html:
        if html.count(BODY_ANCHOR) != 1:
            raise RuntimeError("expected one section 5 body anchor")
        html = html.replace(BODY_ANCHOR, BUNDLE_4_20 + BODY_ANCHOR, 1)
    if 'id="4-21-整页强模型不一定是图片区域专家-infinity-profile-被拒绝"' not in html:
        if html.count(BODY_ANCHOR) != 1:
            raise RuntimeError("expected one section 5 body anchor")
        html = html.replace(BODY_ANCHOR, BODY_4_21 + BODY_ANCHOR, 1)
    html = html.replace(
        "三个报告还被对齐为一个 5 图 × 3 提供者的候选束",
        "四个报告还被对齐为一个 5 图 × 4 提供者的候选束",
    ).replace(
        "picture-region-three-provider-candidate-bundle-fixed5-20260803.json",
        "picture-region-four-provider-candidate-bundle-fixed5-20260804.json",
    )
    if ENGINEERING_PERF not in html:
        marker = "</ul>\n" + ENGINEERING_ANCHOR
        if html.count(marker) != 1:
            raise RuntimeError("expected one section 7 list terminator")
        html = html.replace(marker, ENGINEERING_PERF + "</ul>\n" + ENGINEERING_ANCHOR, 1)
    html = html.replace(
        "attention。模型加载 1.258 秒，约占 1469.5 MiB GPU；5 图共 15 个任务\n"
        "（MORE_DETAILED_CAPTION、OCR、DENSE_REGION_CAPTION）执行 7.367 秒",
        "attention。当前报告中模型加载 1.180 秒，约占 1469.5 MiB GPU；5 图共 15 个任务\n"
        "（MORE_DETAILED_CAPTION、OCR、DENSE_REGION_CAPTION）执行 6.783 秒",
    )
    HTML_PATH.write_text(html, encoding="utf-8", newline="\n")
    print(f"updated={HTML_PATH} bytes={HTML_PATH.stat().st_size}")


if __name__ == "__main__":
    main()
