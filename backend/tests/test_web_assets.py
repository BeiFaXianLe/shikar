"""shikar Web 前端静态资源测试（不依赖浏览器，仅做静态检查）。

本测试针对仓库根 ``web/`` 下三个前端文件：

* ``web/index.html`` / ``web/styles.css`` / ``web/app.js`` 必须存在；
* 三者均**不得**出现 ``http://`` 或 ``https://`` 外链（离线可用）；
* ``app.js`` 必须引用同源 API 路径 ``/api/overview`` 与 ``/api/xiaoqu/``。

路径解析相对于仓库根（``backend/tests`` 的上两级），因此不依赖 pytest 的
工作目录，也不需要第三方依赖。
"""

from __future__ import annotations

import os

#: 仓库根目录：本文件位于 ``<repo>/backend/tests/test_web_assets.py``。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: web 目录与三个前端文件。
_WEB_DIR = os.path.join(_REPO_ROOT, "web")
_WEB_FILES = ("index.html", "styles.css", "app.js")


def _web_path(name: str) -> str:
    """返回 ``web/`` 下某文件的绝对路径。"""
    return os.path.join(_WEB_DIR, name)


def _read(name: str) -> str:
    """以 UTF-8 读取 ``web/`` 下某文件的文本内容。"""
    with open(_web_path(name), "r", encoding="utf-8") as fh:
        return fh.read()


def test_web_files_exist() -> None:
    """三个前端文件都必须存在且非空。"""
    for name in _WEB_FILES:
        path = _web_path(name)
        assert os.path.isfile(path), f"缺少前端文件: {path}"
        assert os.path.getsize(path) > 0, f"前端文件为空: {path}"


def test_no_external_links() -> None:
    """三个文件都不得包含 ``http://`` 或 ``https://`` 外链资源。"""
    for name in _WEB_FILES:
        text = _read(name)
        if name == "app.js":
            # 仅允许这两个由用户点击的来源链接。外部脚本、样式、请求等仍禁止。
            for prefix in ('link("https://m.fang.com/fangjia/xiaoqu/"',
                           'link("https://cn.bing.com/search?q="'):
                text = text.replace(prefix, "", 1)
            assert 'rel: "noopener noreferrer"' in text
        assert "http://" not in text, f"{name} 含 http:// 外链"
        assert "https://" not in text, f"{name} 含 https:// 外链"


def test_app_js_references_api() -> None:
    """``app.js`` 必须引用同源 API：/api/overview 与 /api/xiaoqu/。"""
    js = _read("app.js")
    assert "/api/overview" in js, "app.js 未引用 /api/overview"
    assert "/api/xiaoqu/" in js, "app.js 未引用 /api/xiaoqu/"


def test_app_js_catalog() -> None:
    """``app.js`` 必须实现小区目录：引用 /api/catalog 与 #/catalog 路由。"""
    js = _read("app.js")
    assert "/api/catalog" in js, "app.js 未引用 /api/catalog"
    assert "#/catalog" in js, "app.js 未包含 #/catalog 入口/路由"
    assert '"/catalog"' in js or "'/catalog'" in js, "app.js 未解析 #/catalog 路由"
    assert "page_size" in js, "app.js 未在目录请求中携带 page_size"


def test_index_html_catalog_entry() -> None:
    """``index.html`` 页脚应提供「小区目录」入口链接。"""
    html = _read("index.html")
    assert "#/catalog" in html, "index.html 未提供小区目录入口"


def test_app_js_two_period_compare() -> None:
    """``app.js`` 详情页应包含两期对比，且文案标注跨源/样本有限。"""
    js = _read("app.js")
    assert "两期对比" in js, "app.js 未包含「两期对比」块"
    assert "样本有限" in js, "app.js 两期对比缺少「样本有限」提示"


def test_app_js_district_filter() -> None:
    """``app.js`` 必须实现按区筛选：引用 /api/districts 与 district 查询。"""
    js = _read("app.js")
    assert "/api/districts" in js, "app.js 未引用 /api/districts"
    assert "district" in js, "app.js 未包含 district 过滤逻辑"
    # 筛选后的总览应带上 district 查询参数（buildQuery 拼接 district）。
    assert '"district"' in js or "'district'" in js or "district:" in js, (
        "app.js 未把 district 作为查询参数传给 /api/overview"
    )


def test_index_html_links_assets() -> None:
    """``index.html`` 应通过相对路径引用本站样式与脚本。"""
    html = _read("index.html")
    assert "styles.css" in html, "index.html 未引用 styles.css"
    assert "app.js" in html, "index.html 未引用 app.js"
    assert "shikar" in html, "index.html 缺少品牌标题"


def test_signals_empty_state_explains_missing_volume_data() -> None:
    """信号功能推迟：空状态必须说明缺成交量数据，不能写成「暂无信号」。"""
    js = _read("app.js")
    assert "信号功能需成交量数据，当前数据源未提供，暂不展示" in js
    assert "暂无信号" not in js
