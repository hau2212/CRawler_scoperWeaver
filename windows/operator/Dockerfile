# ARTEX V7 operator runtime: crawler-poc proxy manager + registration, in Linux.
# Built from the repository root (compose build context "."), so it uses the
# crawler-poc and crawlscope sources of this checkout.

# Same Go toolchain as the ARTEX image (Dockerfile, build stage).
FROM golang:1.26.11-bookworm@sha256:dc40a13b61304647ed7e5d581d246b86413dfc29d63c6d018310feb93cd98fc0 AS scope
WORKDIR /src
COPY go.mod go.sum ./
# go.mod replaces go-mitmproxy with this local copy; module loading needs its go.mod.
COPY third_party/go-mitmproxy ./third_party/go-mitmproxy
COPY internal/crawlscope ./internal/crawlscope
COPY cmd/crawlscope-check ./cmd/crawlscope-check
RUN CGO_ENABLED=0 go build -trimpath -o /out/crawlscope-check ./cmd/crawlscope-check

FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY crawler-poc/requirements.txt /tmp/requirements.txt
# proxy_manager.py runs <crawler-poc>/.venv/bin/mitmdump, so keep that layout.
RUN python -m venv /opt/crawler-poc/.venv \
    && /opt/crawler-poc/.venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && /opt/crawler-poc/.venv/bin/mitmdump --version
COPY --from=scope /out/crawlscope-check /usr/local/bin/crawlscope-check
COPY crawler-poc/manager /opt/crawler-poc/manager
COPY crawler-poc/proxy /opt/crawler-poc/proxy
COPY windows/operator/opctl.py /opt/operator/opctl.py
# Volume mount points keep their 0700 mode when Docker seeds a new volume.
RUN mkdir -p /opt/crawler-poc/configs/sessions /opt/crawler-poc/configs/port-ledger \
        /opt/crawler-poc/logs /artex-data \
    && chmod 0700 /opt/crawler-poc/configs/sessions /opt/crawler-poc/configs/port-ledger \
        /opt/crawler-poc/logs \
    && ln -s /opt/crawler-poc/.venv/bin/python /usr/local/bin/oppy
WORKDIR /opt/crawler-poc
ENTRYPOINT ["/opt/crawler-poc/.venv/bin/python", "/opt/operator/opctl.py"]
CMD ["serve"]
