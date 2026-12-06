FROM ccr-2vdh3abv-pub.cnc.bj.baidubce.com/paddlepaddle/paddleocr-vl:paddleocr3.4-nvidia-gpu-offline

RUN python -m pip install --no-cache-dir --upgrade "paddleocr[doc-parser]==3.7.0"

ENV PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True
ENV PATH="/home/paddleocr/.local/bin:${PATH}"
