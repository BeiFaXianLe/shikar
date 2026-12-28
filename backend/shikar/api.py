"""shikar 只读 HTTP API 层（纯 Python 标准库，零第三方依赖）。

本模块在既有数据层 ``shikar.storage`` 之上暴露一组只读 JSON 接口，供本地
网页前端调用。实现严格只使用标准库：``http.server`` / ``json`` /
``urllib.parse``，不引入 fastapi / flask / uvicorn 等第三方框架。

设计要点：

* **只读、只接 GET**：任何非 ``GET`` 请求返回 ``405`` 且响应体为 JSON。
* **注入连接**：``create_server`` 接收外部传入的 ``sqlite3.Connection``，本模块
  不持有全局连接，便于测试用 ``:memory:`` 库。
* **默认仅绑定回环地址**：默认 ``127.0.0.1``，不绑 ``0.0.0.0``；``port=0`` 时由
  系统分配空闲端口，便于测试。
* **统一 JSON**：所有成功与错误响应都是 JSON，``Content-Type`` 为
  ``application/json; charset=utf-8``，中文以 ``ensure_ascii=False`` 输出，
  不乱码、不转义成 ``\\uXXXX``。

路由：

* ``GET /api/health``                                  → ``{"status": "ok"}``
* ``GET /api/overview?city=&district=``                → 首页总览聚合（可选过滤）
* ``GET /api/districts?city=``                         → 「城市—区」列表（供筛选）
* ``GET /api/catalog?city=&district=&q=&page=&page_size=`` → 小区目录（分页 + 搜索）
* ``GET /api/xiaoqu?city=&district=``                  → 小区列表
* ``GET /api/xiaoqu/{id}``                             → 单条小区 / 404
* ``GET /api/xiaoqu/{id}/series?start_week=&end_week=``→ 周度指标（week 升序）
* ``GET /api/xiaoqu/{id}/signals``                     → 信号事件列表
* 未知路径                                             → 404
* 非 GET                                               → 405

静态文件服务（可选）：

当 ``create_server`` 传入 ``web_root`` 时，非 ``/api/`` 前缀的 GET 请求将作为
静态文件处理：``/`` 映射到 ``index.html``，按扩展名给出 ``Content-Type``，并做
**路径穿越防护**（规范化后必须仍位于 ``web_root`` 内，越界返回 404）。
``web_root`` 为 ``None`` 时非 ``/api`` 路径仍走原有 404 JSON 逻辑（保持旧测试）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from . import baidu, catalog, commute, overview, priceboard, storage, subway

__all__ = ["create_server", "make_handler"]

#: 静态文件扩展名到 ``Content-Type`` 的映射；未命中时用 ``application/octet-stream``。
_CONTENT_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css",
    ".js": "application/javascript",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def _content_type(path: str) -> str:
    """按文件扩展名返回静态文件 ``Content-Type``。

    :param path: 静态文件路径（或 URL 路径）。
    :return: 命中的 MIME 类型；未知扩展名返回 ``application/octet-stream``。
    """
    ext = os.path.splitext(path)[1].lower()
    return _CONTENT_TYPES.get(ext, "application/octet-stream")


def _resolve_static(web_root: str, url_path: str) -> Optional[str]:
    """把 URL 路径安全地解析为 ``web_root`` 内的绝对文件路径。

    做路径穿越防护：将 URL 路径解码、拼接后 ``realpath`` 规范化，若结果不在
    ``web_root`` 的真实路径之内则返回 ``None``（由调用方返回 404）。

    :param web_root: 静态根目录。
    :param url_path: 已 ``urlsplit`` 出的 URL 路径（如 ``/``、``/style.css``）。
    :return: 位于 ``web_root`` 内的绝对路径；越界或非法时返回 ``None``。
    """
    rel = unquote(url_path).lstrip("/")
    if rel == "" or url_path.endswith("/"):
        rel = (rel + "index.html") if rel else "index.html"
    root_abs = os.path.realpath(web_root)
    candidate = os.path.realpath(os.path.join(root_abs, rel))
    # 规范化后必须仍位于 web_root 内（含 root 自身边界，避免前缀误判）。
    if candidate != root_abs and not candidate.startswith(root_abs + os.sep):
        return None
    return candidate


# --------------------------------------------------------------------------- #
# 响应辅助
# --------------------------------------------------------------------------- #
def _json_payload(obj: object) -> bytes:
    """把任意可序列化对象编码为 UTF-8 JSON 字节串（中文不转义）。

    :param obj: 待编码对象。
    :return: ``ensure_ascii=False`` 编码后的 UTF-8 字节串。
    """
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def _first(qs: dict[str, list[str]], key: str) -> Optional[str]:
    """取查询字符串中某个键的首个值；缺失或空串时返回 ``None``。

    :param qs: ``parse_qs`` 解析出的映射。
    :param key: 查询参数名。
    :return: 首个非空字符串值，或 ``None``。
    """
    values = qs.get(key)
    if not values:
        return None
    value = values[0]
    return value if value != "" else None


def _first_int(qs: dict[str, list[str]], key: str) -> Optional[int]:
    """取查询字符串中某个键的首个值并转为整数；缺失/空串/非法时返回 ``None``。

    非法的整数字面量（如 ``abc``）按「未提供」处理，交由下游使用默认值，
    以避免把明显的坏参数放大成 500。

    :param qs: ``parse_qs`` 解析出的映射。
    :param key: 查询参数名。
    :return: 解析出的整数，或 ``None``。
    """
    raw = _first(qs, key)
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _first_float(qs: dict[str, list[str]], key: str) -> Optional[float]:
    """取查询字符串中某个键的首个值并转为浮点数；缺失/空串/非法时返回 ``None``。

    非法的浮点字面量（如 ``abc``）按「未提供」处理，交由下游使用默认值，避免
    把明显的坏参数放大成 500。

    :param qs: ``parse_qs`` 解析出的映射。
    :param key: 查询参数名。
    :return: 解析出的浮点数，或 ``None``。
    """
    raw = _first(qs, key)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _list(qs: dict[str, list[str]], key: str) -> Optional[list[str]]:
    """取查询字符串中某键的全部非空值（用于多选线路等）；全空时返回 ``None``。

    :param qs: ``parse_qs`` 解析出的映射。
    :param key: 查询参数名。
    :return: 非空字符串值列表，或 ``None``。
    """
    values = [v for v in (qs.get(key) or []) if v != ""]
    return values or None


def _strict_float(
    qs: dict[str, list[str]], key: str, label: str
) -> Optional[float]:
    """取某键首个值并严格转浮点；缺失/空串返回 ``None``，非法数字抛 ``ValueError``。

    与 :func:`_first_float`（非法按未提供处理）不同，本函数用于**用户明确传了但
    格式错误**的场景，须返回 400 而非静默忽略（见审核 P2-01）。

    :param qs: ``parse_qs`` 解析出的映射。
    :param key: 查询参数名。
    :param label: 中文标签，用于错误信息。
    :return: 浮点数或 ``None``。
    :raises ValueError: 值存在但不是合法数字。
    """
    raw = _first(qs, key)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label}必须是数字，收到非法值：{raw}")


#: 尚未实现（POI 分期）的目录筛选参数；出现即返回 400，不静默忽略（审核 P2-02）。
_UNSUPPORTED_CATALOG_PARAMS = (
    "hsr_enabled",
    "school_poi",
    "hospital_poi",
    "hsr_poi",
)


# --------------------------------------------------------------------------- #
# 路由处理
# --------------------------------------------------------------------------- #
#: 公交（百度按次计费）单次最多计算的候选数量（配额约束，P1-6）。
_COMMUTE_MAX_TRANSIT = 40
#: 驾车单次最多计算的候选数量（对 OSRM 免费但需控量）。
_COMMUTE_MAX_DRIVING = 200

#: 通勤错误 ``kind`` → HTTP 状态码映射（P1-5：区分错误类型）。
_COMMUTE_ERROR_STATUS = {
    "params": 400,
    "upstream": 502,
    "timeout": 504,
    "budget": 429,
    # 本地缓存写锁繁忙（短事务冲突）：让客户端重试，而不是裸 500。
    "busy": 503,
}


def _handle_commute(conn: sqlite3.Connection, qs: dict[str, list[str]]) -> tuple[int, object]:
    """处理 ``/api/commute``：地点解析 + 候选选取 + 通勤计算，返回结构化错误。

    要点（对应审核 P1-3/4/5/6）：

    * 候选选取先过滤有效坐标再按空间规则取有限候选，并在响应中报告
      ``candidates`` / ``with_coords`` / ``truncated``；
    * 地点解析与通勤计算都在**数据库锁之外**进行（此函数不持锁调用外部网络，
      见 ``make_handler`` 的锁边界）；数据库读写由内部短事务完成；
    * 明确区分参数错误(400)、上游失败(502)、超时(504)、预算耗尽(429)；预算
      耗尽时返回已计算部分的结果与 ``partial`` 统计，而非「成功空」。
    """
    from_a = _first(qs, "fromA")
    from_b = _first(qs, "fromB")
    mode = _first(qs, "mode") or "driving"
    has_coord_a = _first(qs, "latA") is not None and _first(qs, "lngA") is not None
    has_coord_b = _first(qs, "latB") is not None and _first(qs, "lngB") is not None
    if (not from_a and not has_coord_a) or (not from_b and not has_coord_b):
        return 400, {"error": "需要 fromA 与 fromB 两个地点"}
    if mode not in ("driving", "transit"):
        return 400, {"error": "mode 仅支持 driving / transit"}
    try:
        w = _strict_float(qs, "w", "权重")
        school_max = _strict_float(qs, "school_max", "学校距离")
        hospital_max = _strict_float(qs, "hospital_max", "医院距离")
        hsr_max = _strict_float(qs, "hsr_max", "高铁距离")
    except ValueError as exc:
        return 400, {"error": str(exc)}
    weight = 0.5 if w is None else max(0.0, min(1.0, w))
    limit = _first_int(qs, "limit") or 20
    limit = max(1, min(200, limit))
    city = _first(qs, "city")

    def _place(side: str) -> Optional[dict]:
        """优先用前端从下拉选中的坐标（BD09），否则回退到百度 suggestion 解析。"""
        text = _first(qs, "from" + side)
        lat = _first(qs, "lat" + side)
        lng = _first(qs, "lng" + side)
        if lat is not None and lng is not None:
            try:
                blat, blng = float(lat), float(lng)
            except (TypeError, ValueError):
                return None
            wlng, wlat = baidu.bd09_to_wgs84(blng, blat)
            return {"name": text or "选中地点", "lat": wlat, "lng": wlng}
        if not text:
            return None
        side_city = _first(qs, "city" + side) or city
        return commute.resolve_place(conn, text, side_city)

    # 地点解析（外部网络，不持 DB 锁）。
    try:
        a = _place("A")
        b = _place("B")
    except commute.CommuteError as exc:
        status = _COMMUTE_ERROR_STATUS.get(exc.kind, 502)
        return status, {"error": str(exc), "error_type": exc.kind}
    if not a or not b:
        return 400, {"error": "无法解析地点，请从下拉中选择或换个更具体的名称", "error_type": "params"}

    try:
        picked = catalog.select_commute_candidates(
            conn, a, b, city=city, district=_first(qs, "district"),
            stage=_first(qs, "stage"), school_max=school_max,
            grade=_first(qs, "grade"), hospital_max=hospital_max, hsr_max=hsr_max,
            max_candidates=_COMMUTE_MAX_TRANSIT if mode == "transit" else _COMMUTE_MAX_DRIVING,
        )
    except ValueError as exc:
        return 400, {"error": str(exc), "error_type": "params"}

    cand = picked["items"]
    meta = {it["id"]: it for it in cand}
    # 通勤计算（外部网络，不持 DB 锁；内部短事务写缓存）。
    try:
        cached, _key, stats = commute.commute_for(conn, a, b, cand, mode)
        err = None
    except commute.CommuteError as exc:
        cached = getattr(exc, "_cached", {}) or {}
        stats = exc.partial or {"total": len(cand), "computed": 0, "truncated": True}
        err = exc

    items = []
    for c in cand:
        ta, tb = cached.get(c["id"], (None, None))
        if ta is None or tb is None:
            continue
        it = meta.get(c["id"], {})
        items.append({
            "id": c["id"], "name": it.get("name"), "city": it.get("city"),
            "district": it.get("district"), "plate": it.get("plate"),
            "latest_price": it.get("latest_price"),
            "t_a": round(ta / 60.0, 1), "t_b": round(tb / 60.0, 1),
            "score": round((weight * ta + (1 - weight) * tb) / 60.0, 1),
        })
    items.sort(key=lambda x: x["score"])
    base = {
        "originA": a, "originB": b, "mode": mode, "weight": weight,
        "candidates": len(cand),
        "matched": picked["total_matched"],
        "with_coords": picked["with_coords"],
        "truncated": picked["truncated"],
        # 部分成功：有候选算不出来但整体仍可用（P1-2），与 truncated 分开口径。
        "partial": bool(stats.get("failed")),
        "stats": stats,
    }
    if err is not None:
        # 预算/上游/超时：返回已计算部分 + 明确错误类型。
        base.update({
            "error": str(err), "error_type": err.kind,
            "items": items[:limit],
        })
        return _COMMUTE_ERROR_STATUS.get(err.kind, 502), base
    items = items[:limit]
    base["items"] = items
    return 200, base


def _route(
    conn: sqlite3.Connection, raw_path: str
) -> tuple[int, object]:
    """根据请求路径与查询串返回 ``(状态码, 响应对象)``。

    纯函数式的路由核心：不触碰 socket，便于单独推理与测试。

    :param conn: 已打开的 SQLite 连接（只读使用）。
    :param raw_path: 含查询串的原始请求路径（如 ``/api/xiaoqu?city=北京``）。
    :return: 二元组 ``(HTTP 状态码, 将被 JSON 序列化的响应对象)``。
    """
    parts = urlsplit(raw_path)
    path = parts.path
    qs = parse_qs(parts.query, keep_blank_values=True)

    # /api/health
    if path == "/api/health":
        return 200, {"status": "ok"}

    # /api/overview  （首页总览聚合，可选 city / district 过滤）
    if path == "/api/overview":
        city = _first(qs, "city")
        district = _first(qs, "district")
        return 200, overview.compute_overview(conn, city=city, district=district)

    # /api/price-board  （房价看板：城市 + 最新有价周的单期截面）
    if path == "/api/price-board":
        city = _first(qs, "city")
        if city is None:
            return 400, {"error": "缺少必填参数: city"}
        district = _first(qs, "district")
        try:
            return 200, priceboard.compute_price_board(conn, city, district)
        except ValueError as exc:
            return 400, {"error": str(exc)}

    # /api/districts  （「城市—区」列表，供首页区下拉）
    if path == "/api/districts":
        city = _first(qs, "city")
        return 200, overview.list_districts(conn, city=city)

    # /api/subway/lines  （地铁线路与站点，供筛选下拉）
    if path == "/api/subway/lines":
        return 200, subway.list_lines(conn, city=_first(qs, "city"))

    # /api/schools  （学校明细：阶段 / 城市 / 区 / 搜索）
    if path == "/api/schools":
        return 200, {"items": storage.list_pois(
            conn, "school", subtype=_first(qs, "stage"), district=_first(qs, "district"),
            city=_first(qs, "city"), q=_first(qs, "q"))}

    # /api/hospitals  （医院明细：等级 / 性质 / 城市 / 区 / 搜索）
    if path == "/api/hospitals":
        return 200, {"items": storage.list_pois(
            conn, "hospital", grade=_first(qs, "grade"),
            ownership=_first(qs, "ownership"),
            district=_first(qs, "district"),
            city=_first(qs, "city"), q=_first(qs, "q"))}

    # /api/hsr  （高铁站明细 / 搜索）
    if path == "/api/hsr":
        return 200, {"items": storage.list_pois(
            conn, "hsr", city=_first(qs, "city"), q=_first(qs, "q"))}

    # /api/poi/{id}/communities  （某学校/医院/高铁站周边小区 Top N）
    if path.startswith("/api/poi/") and path.endswith("/communities"):
        pid = unquote(path[len("/api/poi/"):-len("/communities")].strip("/"))
        limit = _first_int(qs, "limit") or 20
        limit = max(1, min(50, limit))
        return 200, {"items": storage.top_communities_for_poi(conn, pid, limit)}

    # /api/xiaoqu  （列表 + 可选过滤）
    if path == "/api/xiaoqu":
        city = _first(qs, "city")
        district = _first(qs, "district")
        return 200, storage.list_xiaoqu(conn, city=city, district=district)

    # /api/suggest  （地点模糊搜索：百度 suggestion 联想，供通勤页下拉提示）
    if path == "/api/suggest":
        q = _first(qs, "q")
        if not q or not q.strip():
            return 200, {"items": []}
        region = _first(qs, "city") or "北京"
        limit = _first_int(qs, "limit") or 8
        limit = max(1, min(20, limit))
        try:
            raw = baidu.suggestion(q.strip(), region=region)
        except Exception as exc:  # 百度不可用不应打挂下拉，返回明确错误
            return 200, {"items": [], "error": f"联想服务不可用：{exc}"}
        items = []
        for r in raw[:limit]:
            city = (r.get("city") or "").strip()
            district = (r.get("district") or "").strip()
            name = r.get("name") or q
            display = f"{name}-{city}" if city else name
            items.append({
                "name": name,
                "city": city,
                "district": district,
                "lat": r.get("lat"),
                "lng": r.get("lng"),
                "display": display,
            })
        return 200, {"items": items}

    # /api/commute  （双点加权通勤：OSRM 驾车 + 缓存）
    if path == "/api/commute":
        return _handle_commute(conn, qs)

    # /api/catalog  （小区目录：城市 / 区 / 关键词 / 价格 / 地铁 + 分页 + 排序）
    if path == "/api/catalog":
        city = _first(qs, "city")
        district = _first(qs, "district")
        q = _first(qs, "q")
        page = _first_int(qs, "page")
        page_size = _first_int(qs, "page_size")
        # P2-02：学校/医院/高铁等 POI 参数尚未实现，出现即明确 400，不静默返回全部。
        unsupported = [k for k in _UNSUPPORTED_CATALOG_PARAMS if _first(qs, k) is not None]
        if unsupported:
            return 400, {
                "error": "以下参数暂不支持（POI 能力在后续分期实现）：" + "、".join(unsupported)
            }
        # P2-01：价格/地铁阈值等数值参数必须是合法数字，非法（如 abc）返回 400。
        try:
            price_min = _strict_float(qs, "price_min", "最低均价")
            price_max = _strict_float(qs, "price_max", "最高均价")
            subway_max = _strict_float(qs, "subway_max", "地铁距离")
            school_max = _strict_float(qs, "school_max", "学校距离")
            hospital_max = _strict_float(qs, "hospital_max", "医院距离")
            hsr_max = _strict_float(qs, "hsr_max", "高铁距离")
        except ValueError as exc:
            return 400, {"error": str(exc)}
        try:
            return 200, catalog.query_catalog(
                conn,
                city=city,
                district=district,
                q=q,
                page=page if page is not None else 1,
                page_size=page_size if page_size is not None else 50,
                price_min=price_min,
                price_max=price_max,
                price_week=_first(qs, "price_week"),
                lines=_list(qs, "line"),
                station=_first(qs, "station"),
                subway_mode=_first(qs, "subway_mode") or "station",
                subway_max=subway_max,
                stage=_first(qs, "stage"),
                school_max=school_max,
                grade=_first(qs, "grade"),
                hospital_max=hospital_max,
                hsr_max=hsr_max,
                sort=_first(qs, "sort") or "default",
            )
        except ValueError as exc:
            # 参数非法（含未导入地铁却请求地铁筛选）→ 400，附明确中文原因。
            return 400, {"error": str(exc)}

    # /api/xiaoqu/{id} 及其子资源
    prefix = "/api/xiaoqu/"
    if path.startswith(prefix):
        rest = path[len(prefix):]
        # 去掉尾部斜杠，避免 /api/xiaoqu/{id}/ 被误判
        rest = rest.rstrip("/")
        segments = rest.split("/") if rest else []

        if len(segments) == 1 and segments[0]:
            xiaoqu_id = unquote(segments[0])
            rows = storage.list_xiaoqu(conn)
            for row in rows:
                if row.get("id") == xiaoqu_id:
                    detail = dict(row)
                    # 期次口径：全库最新一期，供前端判定详情价格是否为当期；
                    # 与目录 price_is_current 同一口径（T-76 F-76-2）。
                    current_row = conn.execute(
                        "SELECT MAX(week) AS w FROM xiaoqu_metric_weekly"
                    ).fetchone()
                    detail["current_week"] = (
                        current_row["w"] if current_row is not None else None
                    )
                    # 同板块均价对比（文字展示用，不新增端点；单条只读聚合，无写事务）。
                    stats = storage.plate_price_stats(
                        conn, detail.get("city"), detail.get("plate")
                    )
                    if stats and stats.get("avg_price"):
                        price = storage.latest_price(conn, xiaoqu_id)
                        detail["plate_stats"] = {
                            "plate": detail.get("plate"),
                            "avg_price": stats["avg_price"],
                            "count": stats["count"],
                            "price": price,
                            "diff_pct": (
                                round(price / stats["avg_price"] - 1.0, 4)
                                if price is not None else None
                            ),
                        }
                    else:
                        detail["plate_stats"] = None
                    return 200, detail
            return 404, {"error": f"xiaoqu 不存在: {xiaoqu_id}"}

        if len(segments) == 2 and segments[0] and segments[1] == "series":
            xiaoqu_id = unquote(segments[0])
            start_week = _first(qs, "start_week")
            end_week = _first(qs, "end_week")
            return 200, storage.get_metric_series(
                conn, xiaoqu_id, start_week=start_week, end_week=end_week
            )

        if len(segments) == 2 and segments[0] and segments[1] == "signals":
            xiaoqu_id = unquote(segments[0])
            return 200, storage.list_signals(conn, xiaoqu_id)

    return 404, {"error": f"未知路径: {path}"}


def make_handler(
    conn: sqlite3.Connection,
    web_root: Optional[str] = None,
    connect: Optional[Callable[[], sqlite3.Connection]] = None,
) -> type[BaseHTTPRequestHandler]:
    """构造绑定到给定连接（及可选静态根目录）的处理器子类。

    以工厂方式而非全局状态把连接交给处理器，使多个 ``create_server`` 实例
    互不干扰。

    ``ThreadingHTTPServer`` 为每个请求派发到独立线程，因此传入的 ``conn`` 必须
    是线程安全的（例如以 ``check_same_thread=False`` 创建）。为避免并发请求在同
    一连接上交叉执行，这里另加一把进程内的互斥锁串行化所有数据库访问。

    ``/api/commute`` 例外：它会在处理期间发起慢速外部网络请求，不能持锁。给出
    ``connect`` 时该路径改用**请求级独立连接**（打开→用完关闭），既不持锁，也不
    与其它请求共用连接；``connect`` 为 ``None``（内存库）时退回共用连接加锁的旧行为。

    :param conn: 已打开的 SQLite 连接（须为线程安全连接）。
    :param web_root: 可选静态文件根目录；``None`` 时不提供静态服务。
    :param connect: 可选连接工厂，供 ``/api/commute`` 打开请求级连接。
    :return: 可作为 ``RequestHandlerClass`` 使用的处理器类。
    """
    db_lock = threading.Lock()

    class _Handler(BaseHTTPRequestHandler):
        """只读 JSON 请求处理器。"""

        #: 在访问日志中隐藏每个请求的默认输出噪声。
        def log_message(self, fmt: str, *args: object) -> None:  # noqa: D401
            """静默默认 stderr 访问日志，避免测试与本地运行时刷屏。"""
            return

        def _send_json(self, status: int, obj: object) -> None:
            """写入一条完整 JSON 响应。

            :param status: HTTP 状态码。
            :param obj: 将被序列化的响应对象。
            """
            body = _json_payload(obj)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(
            self, status: int, content_type: str, body: bytes
        ) -> None:
            """写入一条完整的任意类型响应。

            :param status: HTTP 状态码。
            :param content_type: 响应 ``Content-Type``。
            :param body: 原始响应体字节。
            """
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _serve_static(self, url_path: str) -> None:
            """按 ``web_root`` 提供静态文件；越界或不存在时返回 404 JSON。

            :param url_path: 已 ``urlsplit`` 出的 URL 路径。
            """
            if web_root is None:
                self._send_json(404, {"error": f"未知路径: {url_path}"})
                return
            target = _resolve_static(web_root, url_path)
            if target is None or not os.path.isfile(target):
                self._send_json(404, {"error": f"文件不存在: {url_path}"})
                return
            try:
                with open(target, "rb") as fh:
                    body = fh.read()
            except OSError as exc:
                self._send_json(404, {"error": f"文件不存在: {url_path} ({exc})"})
                return
            # 以实际的已解析文件路径（而非 URL）决定扩展名/MIME。
            self._send_bytes(200, _content_type(target), body)

        def do_GET(self) -> None:  # noqa: N802  （http.server 约定方法名）
            """处理 GET：``/api/`` 走路由输出 JSON，其余按静态文件服务。

            锁边界（P1-4）：``/api/commute`` 会发起慢速外部网络请求，不能持有
            全 API 共用锁，否则会阻塞 ``/api/health`` 等即时接口。因此该路径在
            锁外执行，并使用**请求级独立连接**（``connect``），避免与持锁线程共用
            同一连接导致事务交叉；其余接口只做本地 DB 读，继续在共用锁内串行。
            """
            path = urlsplit(self.path).path
            if path == "/api/research/status" and (self._private_research() or self._public_research()):
                return self._send_json(200, {"enabled": True})
            if not path.startswith("/api/"):
                self._serve_static(path)
                return
            try:
                if path == "/api/commute" and connect is not None:
                    req_conn = connect()
                    try:
                        status, obj = _route(req_conn, self.path)
                    finally:
                        req_conn.close()
                elif path == "/api/commute":
                    status, obj = _route(conn, self.path)
                else:
                    with db_lock:
                        status, obj = _route(conn, self.path)
            except Exception as exc:  # 防御：任何内部错误都返回 JSON 500
                self._send_json(500, {"error": f"内部错误: {exc}"})
                return
            self._send_json(status, obj)

        def _method_not_allowed(self) -> None:
            """对所有非 GET 方法统一返回 405 JSON。"""
            self._send_json(405, {"error": f"方法不允许: {self.command}"})

        # 显式覆盖常见写方法，均返回 405（而非 http.server 的 501 HTML）。
        def _private_research(self):
            # Require a dedicated loopback listener even if a reverse proxy
            # forwards requests to the public listener with a forged Host.
            host = f"127.0.0.1:{self.server.server_port}"
            return (os.getenv("SHIKAR_ENABLE_RESEARCH") == "1"
                    and self.server.server_address[0] == "127.0.0.1"
                    and self.client_address[0] == "127.0.0.1"
                    and self.headers.get_all("Host") == [host])

        def _public_research(self):
            host = os.getenv("SHIKAR_RESEARCH_HOST", "")
            return bool(host and self.headers.get_all("Host") == [host]
                        and self.server.server_address[0] == "0.0.0.0"
                        and host.endswith(f":{self.server.server_port}"))

        def do_POST(self):
            public = self._public_research()
            if self.path != "/api/research" or not (public or self._private_research()):
                return self._method_not_allowed()
            expected = "http://" + self.headers["Host"]
            if (self.headers.get_all("Origin") != [expected]
                    or self.headers.get_all("X-Shikar") != ["research"]
                    or self.headers.get_content_type() != "application/json"
                    or "Transfer-Encoding" in self.headers
                    or len(self.headers.get_all("Content-Length", [])) != 1):
                return self._send_json(403, {"error": "请求被拒绝"})
            from .research import RateLimited, research, validated
            try:
                self.connection.settimeout(10)
                length = int(self.headers["Content-Length"])
                if not 0 < length <= 2048:
                    raise ValueError()
                task = json.loads(self.rfile.read(length))
                validated(task)
            except (ValueError, RecursionError, OSError):
                return self._send_json(400, {"error": "请检查小区名称、购房条件和房价页地址"})
            try:
                if public:
                    report = research(task, address=self.client_address[0])
                else:
                    report = getattr(self.server, "research_handler", research)(task)
            except RateLimited:
                return self._send_json(429, {"error": "新分析限每个地址每小时 10 次，全站每天 100 次，间隔 4 秒。24 小时内的缓存仍可查询。"})
            except Exception:
                return self._send_json(503, {"error": "调研暂不可用，请稍后重试"})
            self._send_json(200, report)

        do_PUT = _method_not_allowed  # type: ignore[assignment]
        do_PATCH = _method_not_allowed  # type: ignore[assignment]
        do_DELETE = _method_not_allowed  # type: ignore[assignment]
        do_HEAD = _method_not_allowed  # type: ignore[assignment]
        do_OPTIONS = _method_not_allowed  # type: ignore[assignment]

    return _Handler


def _open_sqlite(path: str) -> sqlite3.Connection:
    """打开一条请求级 SQLite 连接：单线程使用，PRAGMA 与主连接一致。"""
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _db_file(conn: sqlite3.Connection) -> Optional[str]:
    """取主库文件路径；内存库返回 ``None``。"""
    for row in conn.execute("PRAGMA database_list").fetchall():
        if row[1] == "main" and row[2]:
            return str(row[2])
    return None


def create_server(
    conn: sqlite3.Connection,
    host: str = "127.0.0.1",
    port: int = 0,
    web_root: Optional[str] = None,
    connect: Optional[Callable[[], sqlite3.Connection]] = None,
) -> ThreadingHTTPServer:
    """创建只读 HTTP 服务实例（未启动，需调用方 ``serve_forever`` / ``serve``）。

    由于返回的 ``ThreadingHTTPServer`` 会用独立线程处理每个请求，``conn`` 必须是
    线程安全的连接（例如通过 ``sqlite3.connect(path, check_same_thread=False)``
    创建，之后再 ``init_db`` 建表）。处理器内部另加互斥锁串行化数据库访问，因此
    即便多个请求并发也不会在同一连接上交叉执行。

    ``/api/commute`` 在锁外执行（慢网络不能阻塞 ``/api/health``），它改用请求级
    独立连接；``connect`` 未给出时按 ``conn`` 的库文件路径自动推导（内存库推导不出，
    退回共用连接加锁的旧行为，仅测试会走到）。

    :param conn: 已打开的 SQLite 连接（须为线程安全连接），处理请求时只读使用。
    :param host: 绑定地址，默认 ``"127.0.0.1"``（仅回环，不回 ``0.0.0.0``）。
    :param port: 端口，默认 ``0`` 表示由系统分配空闲端口（测试友好）。
    :param web_root: 可选静态文件根目录；给出时提供静态文件服务，``None`` 时
        非 ``/api`` 路径返回 404 JSON（保持旧行为）。
    :param connect: 可选连接工厂；``None`` 时按库文件路径自动推导。
    :return: 配置好处理器的 ``ThreadingHTTPServer``，其 ``server_address`` 反映
        实际绑定地址与端口。
    """
    if connect is None:
        db_file = _db_file(conn)
        if db_file:
            def _connect() -> sqlite3.Connection:
                return _open_sqlite(db_file)

            connect = _connect
    handler_cls: Callable[..., BaseHTTPRequestHandler] = make_handler(conn, web_root, connect)
    server = ThreadingHTTPServer((host, port), handler_cls)
    return server
