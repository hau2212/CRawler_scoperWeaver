# MythCrawl image: `mythcrawl serve` (MCP + per-role egress ports), `burp-bridge`, `sw-bootstrap`, `lab-serve`.
# Base = official Playwright image (Ubuntu + Chromium + system deps) pinned to the same Playwright version.
FROM mcr.microsoft.com/playwright/python:v1.65.2-noble

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_BREAK_SYSTEM_PACKAGES=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY mythcrawl ./mythcrawl
COPY weaver_gateway ./weaver_gateway
# Single-purpose image: install into the image's Python (pinned Playwright = the browsers shipped in the base)
RUN python3 -m pip install --ignore-installed "playwright==1.65.2" ".[serve]" \
    && mythcrawl --help >/dev/null

ENV MYTHCRAWL_CONFIG=/config/config.yaml \
    MYTHCRAWL_WORKDIR=/data \
    MYTHCRAWL_HOST=0.0.0.0 \
    MYTHCRAWL_PORT=8765 \
    MYTHCRAWL_EGRESS_BIND=0.0.0.0 \
    MYTHCRAWL_PORT_BASE=8081
VOLUME ["/data", "/config"]
EXPOSE 8765 8081-8090 9877
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s CMD python3 -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('MYTHCRAWL_PORT','8765')+'/health',timeout=4)" || exit 1
CMD ["mythcrawl", "serve"]
