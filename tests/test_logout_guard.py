"""Logout guard must catch real-world logout links (ASP.NET / Vietnamese portals) and nothing harmless."""

import pytest

from mythcrawl.browser.driver import is_logout_element
from mythcrawl.models import ElementInfo


def el(label: str = "", href: str = "") -> ElementInfo:
    return ElementInfo(signature="x", label=label, href=href)


@pytest.mark.parametrize("label,href", [
    ("Đăng xuất", ""), ("", "/DangXuat"), ("", "/DangXuat.aspx"), ("", "/Account/Logout.aspx"),
    ("", "Default.aspx?action=logout"), ("", "/sinhvien/dang-xuat"), ("Logout", ""), ("Log off", ""),
    ("", "/Account/LogOff"), ("Sign out", ""), ("Thoát tài khoản", ""), ("", "/thoat-tai-khoan"),
])
def test_logout_links_are_blocked(label: str, href: str) -> None:
    assert is_logout_element(el(label, href))


@pytest.mark.parametrize("label,href", [
    ("Trang chủ", "/"), ("Đăng ký học phần", "/DangKy.aspx"), ("Lịch học", "/LichHoc"),
    ("Xem điểm", "/Diem?logo=1"), ("Catalog", "/catalogue"), ("Login history", "/login-history"),
])
def test_normal_links_are_not_blocked(label: str, href: str) -> None:
    assert not is_logout_element(el(label, href))
