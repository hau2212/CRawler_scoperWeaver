---
status: todo
owner:
branch:
depends_on: []
touches: [mythcrawl/weaver/, weaver_gateway/app.py, README.md]
---
# T-10 — Không gửi DOM ra LLM ngoài theo mặc định

## Việc cần làm
1. Trong README/CLI ghi rõ: target thật → `--no-llm` hoặc LLM tự host (`LLM_BASE_URL` trỏ Ollama/vLLM nội bộ).
2. Gateway: cảnh báo khi `LLM_BASE_URL` là dịch vụ công cộng; cắt bớt nội dung nhạy cảm (email, token) trước khi gửi.

## Nhật ký
