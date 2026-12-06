FROM mcr.microsoft.com/playwright:v1.62.0-noble AS node-runtime

FROM mineru:latest
COPY --from=node-runtime /usr/bin/node /usr/local/bin/node
COPY OpenJDK21U-jre_x64_linux_hotspot_21.0.11_10.tar.gz /tmp/temurin-jre.tar.gz
RUN mkdir -p /opt/falconest/temurin-21-jre \
    && tar -xzf /tmp/temurin-jre.tar.gz --strip-components=1 -C /opt/falconest/temurin-21-jre \
    && rm /tmp/temurin-jre.tar.gz \
    && /opt/falconest/temurin-21-jre/bin/java -version
ENV PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONPATH=/workspace \
    FALCONEST_JAVA_HOME=/opt/falconest/temurin-21-jre
WORKDIR /workspace
ENTRYPOINT ["python3", "-m", "pipeline.cli", "platform-preflight"]
