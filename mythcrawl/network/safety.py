"""Multilingual safety brake & heuristic element classifier (Phase A6)."""

from __future__ import annotations

import re

from mythcrawl.browser.driver import is_logout_element
from mythcrawl.models import DangerDecision, ElementInfo

# Vietnamese + English destructive / high-risk keywords (A6)
DANGEROUS_KEYWORDS_RE = re.compile(
    r"(^|[\s\-_/\"'(])("
    r"xóa|xoá|delete|remove|hủy|huỷ|cancel\s+order|thanh\s*toán|pay|checkout|"
    r"đăng\s*xuất|logout|log\s*out|sign\s*out|"
    r"đổi\s*mật\s*khẩu|change\s*password|reset|deactivate|wipe|destroy|purge|"
    r"revoke|terminate|ban|block\s*user|chuyển\s*tiền|transfer|withdraw|refund"
    r")($|[\s\-_/\"').,!])",
    re.IGNORECASE,
)

# Clear safe read/navigation/UI verbs (VI + EN)
SAFE_KEYWORDS_RE = re.compile(
    r"(^|[\s\-_/\"'(])("
    r"home|trang\s*chủ|dashboard|bảng\s*điều\s*khiển|view|xem|chi\s*tiết|detail|details|"
    r"list|danh\s*sách|search|tìm\s*kiếm|filter|lọc|bộ\s*lọc|sort|sắp\s*xếp|"
    r"next|prev|previous|tiếp|trước|trang\s*sau|trang\s*trước|page|"
    r"close|đóng|back|quay\s*lại|open|mở|show|hiện|hide|ẩn|more|xem\s*thêm|"
    r"menu|tab|profile|hồ\s*sơ|account|tài\s*khoản|settings|cài\s*đặt|"
    r"products|sản\s*phẩm|orders|đơn\s*hàng|users|người\s*dùng|admin|quản\s*trị|"
    r"reports|báo\s*cáo|analytics|thống\s*kê|about|giới\s*thiệu|contact|liên\s*hệ|help|trợ\s*giúp|"
    r"cart|giỏ\s*hàng|basket|catalog|danh\s*mục|notifications|thông\s*báo|refresh|làm\s*mới|"
    r"edit|sửa|create|tạo|add|thêm|thêm\s*mới|new|save|lưu|update|cập\s*nhật|submit|gửi|confirm|xác\s*nhận|apply|áp\s*dụng"
    r")($|[\s\-_/\"').,!])",
    re.IGNORECASE,
)

DESTRUCTIVE_URL_PATH_RE = re.compile(
    r"/(delete|remove|destroy|wipe|purge|logout|signout|deactivate|reset-password)(/|$|\?)",
    re.IGNORECASE,
)


def classify_element_heuristic(el: ElementInfo) -> DangerDecision:
    """Deterministic safety classifier (A6).

    Returns:
      - DANGEROUS: matches logout or destructive multilingual keywords.
      - SAFE: matches known safe navigation / UI / standard CRUD labels (note: write_mode=capture_only
        safely intercepts non-GET mutations with Virtual 200 OK).
      - UNKNOWN: ambiguous label -> eligible for Phase B1 LLM slot (fallback = DANGEROUS).
    """
    if is_logout_element(el):
        return DangerDecision.DANGEROUS

    haystack = " ".join([el.label, el.aria_label, el.title]).strip()
    if DANGEROUS_KEYWORDS_RE.search(haystack):
        return DangerDecision.DANGEROUS

    if el.kind in ("tab", "search", "accordion") or el.is_pagination or el.is_modal_close:
        return DangerDecision.SAFE

    if el.href and (el.href.startswith("#") or el.href.startswith("/")):
        if not DESTRUCTIVE_URL_PATH_RE.search(el.href):
            return DangerDecision.SAFE

    if haystack and SAFE_KEYWORDS_RE.search(haystack):
        return DangerDecision.SAFE

    if el.kind == "select" and el.label:
        return DangerDecision.SAFE

    return DangerDecision.UNKNOWN


def is_destructive_get_url(url: str) -> bool:
    """Extra guard against broken apps performing destructive mutations via GET."""
    return bool(DESTRUCTIVE_URL_PATH_RE.search(url))
