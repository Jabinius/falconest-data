# 恢复说明

源码和锁文件保存在 GitHub 仓库。Python 虚拟环境、Node 包、CUDA Python 轮子、Java 运行时不随源码保存，按本目录的固定版本重新下载。

## 重建运行环境

从仓库根目录运行：

```powershell
pwsh -ExecutionPolicy Bypass -File .\recovery\restore.ps1 -Component core
pwsh -ExecutionPolicy Bypass -File .\recovery\restore.ps1 -Component docling-2.114.0
pwsh -ExecutionPolicy Bypass -File .\recovery\restore.ps1 -Component mineru-3.4.4
pwsh -ExecutionPolicy Bypass -File .\recovery\restore.ps1 -Component olmocr-evaluator
pwsh -ExecutionPolicy Bypass -File .\recovery\restore.ps1 -Component opendataloader
```

`restore.ps1` 固定使用 uv 0.11.31 和 CPython 3.12.13。每个组件的精确 Python 包版本在 `recovery/locks/`；核心项目声明在 `pyproject.toml`。CUDA 组件按锁文件安装 PyTorch cu128 轮子，显卡驱动需由系统保留。Web 后台依赖 `operations/web-admin/package.json` 和 `pnpm-lock.yaml`，恢复时使用 Node 24.14.0、pnpm 11.25.0，并运行 `pnpm install --frozen-lockfile`。Infinity-Parser2-Flash 与 Florence-2 的版本覆盖层先恢复 MinerU 基础环境，再运行 `recovery/restore-overlays.ps1 -Component infinity-parser2-flash` 或 `-Component florence-2`；对应锁文件在 `recovery/locks/`。

OpenDataLoader 的 Python 轮子从固定版本的 PyPI JSON 元数据下载，并按 SHA-256 校验；Java 21.0.11+10 从 Adoptium 下载到被 Git 忽略的 `.recovery-tools`，同样校验哈希。也可以向 `restore.ps1` 传入已有 Java 根目录：`-JavaHome <包含 bin\java.exe 的目录>`。

## 从 H 盘恢复模型和数据

H 盘归档采用原项目相对路径存放在 `payload/` 下。恢复到项目根目录：

```powershell
pwsh -ExecutionPolicy Bypass -File .\recovery\restore-data.ps1 -ArchiveRoot <H盘归档根目录>
```

归档根目录中有 `ARCHIVE-MANIFEST.json`，记录所含目录、文件总量以及排除项。模型来源、revision、版本和完整性文件见各框架 `manifest.json` / `model-integrity.json`。若 H 盘归档不可用，可按这些固定来源重新获取模型并核验哈希。

## 本机配置

`.env`、`config/worker.local.yaml`、`worker/config/worker.local.yaml` 和管理凭据不进 GitHub。它们保留在本机；在新机器上按 `*.example` 模板重建。`recovery/STATUS.md` 记载的是 2026-12-06 清理前的历史验证结果，不代表本机仍保留这些环境。
## H 盘中的额外缓存与第三方语料

`archive/2026-12-11/payload/benchmarks/tools/MMLongBench-Doc` 保存原有第三方 Git checkout（包括本地暂存删除状态）；`restore-data.ps1` 会按归档清单恢复它。`metadata/external-model-cache/huggingface-hub` 保存清理前 Hugging Face Hub 缓存，不含认证令牌。需要复用该缓存时，可将目录内容复制到 `%USERPROFILE%\.cache\huggingface\hub`，或把 `HF_HUB_CACHE` 指向该目录。`MODEL-SHA256.csv` 包含归档模型文件校验值。

## CUDA 与 GPU 驱动

保留 NVIDIA 显卡驱动；它是 GPU 硬件驱动，不属于可删除的项目缓存。Python 的 PyTorch cu128 轮子提供 CUDA 12.8 运行时。已验证的 MinerU hybrid-engine 流程使用过 CUDA Toolkit 12.8.93；若要复现该模式，需要安装 CUDA Toolkit 12.8.x，并让 CUDA_PATH 和 PATH 指向安装目录。Toolkit 可从 NVIDIA CUDA Toolkit Archive 下载：https://developer.nvidia.com/cuda-toolkit-archive 。仅使用 PyTorch cu128 推理时通常不需单独安装 Toolkit；需要本机编译 CUDA 扩展或复现上述 hybrid 流程时再安装。

## 手动恢复 Infinity-Parser2 上游源码

框架版本清单 pipeline/frameworks/infinity-parser2-flash/versions/cfddc4106b0a/manifest.json 固定了 infly-ai/INF-MLLM 的 commit 06e7a8b880379c5087fbc311048161007a832806。需要本地上游源码时，在项目根目录执行：

New-Item -ItemType Directory -Force .\pipeline\frameworks\infinity-parser2-flash\runtime | Out-Null
git clone https://github.com/infly-ai/INF-MLLM.git .\pipeline\frameworks\infinity-parser2-flash\runtime\upstream
git -C .\pipeline\frameworks\infinity-parser2-flash\runtime\upstream checkout --detach 06e7a8b880379c5087fbc311048161007a832806

## 手动恢复 olmOCR evaluator 上游源码

版本清单 pipeline/frameworks/olmocr-bench-evaluator/versions/f7cfe4c/manifest.json 固定了 allenai/olmocr 的 commit f7cfe4c22098b154c76b6ec950d1c0a464eecf8d，并记录官方源文件 SHA-256。需要重建本地上游目录时，在项目根目录执行：

    New-Item -ItemType Directory -Force .\pipeline\frameworks\olmocr-bench-evaluator\runtime | Out-Null
    git clone --filter=blob:none --no-checkout https://github.com/allenai/olmocr.git .\pipeline\frameworks\olmocr-bench-evaluator\runtime\upstream
    git -C .\pipeline\frameworks\olmocr-bench-evaluator\runtime\upstream sparse-checkout init --no-cone
    git -C .\pipeline\frameworks\olmocr-bench-evaluator\runtime\upstream sparse-checkout set 'olmocr/bench/**' 'olmocr/repeatdetect.py' 'pyproject.toml'
    git -C .\pipeline\frameworks\olmocr-bench-evaluator\runtime\upstream checkout --detach f7cfe4c22098b154c76b6ec950d1c0a464eecf8d
