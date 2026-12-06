FROM mineru:latest

RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --system "vllm==0.11.1"

ENV HF_HUB_OFFLINE=1
ENV TRANSFORMERS_OFFLINE=1
