"""shikar 温度 / 阶段 / 信号 纯函数算法模块。

实现来源：``docs/03-PRD.md`` 第 6 节「指标与算法定义」。本模块严格保持为
**纯函数**：无 IO、无网络、无全局可变状态，输入到输出可确定、可回测。
不包含任何硬编码的城市 / 小区数据。

关键公式引用：

* §6.1 基础指标定义（price / mom4 / supply / vol30 / absorb / bargain / heat）。
* §6.2 归一化：每个指标在城市范围内做 52 周滚动百分位，映射到 0–100。
* §6.3 温度：``0.40*n(mom4) + 0.25*n(absorb) + 0.20*(100-n(bargain)) + 0.15*n(heat)``。
* §6.4 趋势阶段（温度水位 × 动量方向）。
* §6.5 右侧信号（买入 / 风险）。
"""

from __future__ import annotations

from typing import Mapping, Sequence

__all__ = [
    "percentile_normalize",
    "compute_temperature",
    "classify_stage",
    "detect_signals",
]

# 分项名称（与 storage 列名、compute_temperature 的入参键一致）。
_SUBSCORE_NAMES: tuple[str, ...] = ("mom4", "absorb", "bargain", "heat")

# §6.3 默认温度权重（可在配置中覆盖）。
DEFAULT_WEIGHTS: dict[str, float] = {
    "mom4": 0.40,
    "absorb": 0.25,
    "bargain": 0.20,
    "heat": 0.15,
}

# §6.2 历史样本量下限：低于该值时无法估计分位，返回中性值 50.0。
MIN_HISTORY_SAMPLES = 4


def percentile_normalize(value: float, history: Sequence[float]) -> float:
    """把 ``value`` 在 ``history`` 历史样本中的分位映射到 0–100。

    采用「中位秩」（mid-rank）百分位，避免对并列值产生偏置：

    * ``below`` 为严格小于 ``value`` 的样本数；
    * ``equal`` 为与 ``value`` 相等的样本数；
    * 返回 ``(below + 0.5 * equal) / len(history) * 100``。

    因此当 ``value`` 小于全部历史样本时返回 ``0.0``，大于全部样本时返回
    ``100.0``，处于样本中位数附近时约返回 ``50.0``。

    历史样本不足（``len(history) < MIN_HISTORY_SAMPLES``，即 < 4）时无法可靠
    估计分位，按 PRD §6.2 的「样本不足即中性」精神返回 ``50.0``。

    :param value: 待归一化的指标值。
    :param history: 该指标的历史样本序列（例如最近 52 周），可为空。
    :return: 0–100 的分位值。
    """
    n = len(history)
    if n < MIN_HISTORY_SAMPLES:
        return 50.0

    below = 0
    equal = 0
    for sample in history:
        if sample < value:
            below += 1
        elif sample == value:
            equal += 1

    return (below + 0.5 * equal) / n * 100.0


def compute_temperature(
    metrics: Mapping[str, float | None],
    weights: Mapping[str, float] | None = None,
    *,
    renormalize: bool = False,
) -> float | None:
    """按 PRD §6.3 加权求和计算 0–100 的温度值。

    公式（权重来源：PRD §6.3，可在配置中覆盖）::

        temperature = 0.40*n(mom4) + 0.25*n(absorb)
                      + 0.20*(100 - n(bargain)) + 0.15*n(heat)

    其中 ``n()`` 为 :func:`percentile_normalize`。

    设计约定（匹配 §6.3 分解，纯函数、无隐式状态）：``metrics`` 为指标名到
    数值的映射，其四项分项 ``n(mom4)`` / ``n(absorb)`` / ``n(bargain)`` /
    ``n(heat)`` 由调用方先经 :func:`percentile_normalize` 计算后以 0–100 的
    **已归一化值** 填入键 ``"mom4"`` / ``"absorb"`` / ``"bargain"`` /
    ``"heat"``，本函数只做加权求和并裁剪到 ``[0, 100]``。

    **缺失分项的处理**（``renormalize`` 开关）：

    * ``renormalize=False``（默认，向后兼容）：缺失分项按中性值 ``50.0``
      参与加权——``bargain`` 缺失时贡献 ``0.20*(100-50)=10``，四项全缺时
      结果为 ``50.0``。
    * ``renormalize=True``：只对**非缺失**（值不为 ``None``）的分项求和，
      并把权重按可用分项重新归一化（``w_i / Σw_available``）。某项缺失不再
      把温度往中性 50 拽，温度仍能铺满 0–100。

    为什么需要 ``renormalize``：生产数据长期只有 ``mom4`` 一项可用
    （``vol30``/``bargain``/``heat`` 无数据源，``absorb`` 因此恒空）。按默认
    口径温度恒等于 ``0.40*n(mom4) + 37.5``，实际全落在 50——看起来「有温度」
    其实是编造的中性值。开启后温度 = ``n(mom4)``，至少有真实分布。

    :param metrics: 归一化后的分项值（0–100）映射；``None`` 表示该分项缺失。
    :param weights: 可选权重覆盖，缺省用 :data:`DEFAULT_WEIGHTS`。
    :param renormalize: 是否按可用分项重新归一化权重，默认 ``False``。
    :return: 裁剪到 0–100 的温度；``renormalize=True`` 且四项全缺时返回 ``None``
        （表示「无数据」，区别于「中性 50」）。
    """
    w = dict(DEFAULT_WEIGHTS)
    if weights is not None:
        w.update(weights)

    if not metrics:
        return 50.0

    if not renormalize:
        def _norm(name: str) -> float:
            # 取已归一化分项值，缺省按中性 50.0。
            value = metrics.get(name)
            return 50.0 if value is None else float(value)

        temperature = (
            w["mom4"] * _norm("mom4")
            + w["absorb"] * _norm("absorb")
            + w["bargain"] * (100.0 - _norm("bargain"))
            + w["heat"] * _norm("heat")
        )
        return max(0.0, min(100.0, temperature))

    # renormalize=True：只聚合可用分项，权重按可用部分重新归一化。
    # bargain 是「越低越热」，用 100-n 参与；其余直接用 n。
    total_weight = 0.0
    weighted_sum = 0.0
    for name in _SUBSCORE_NAMES:
        value = metrics.get(name)
        if value is None:
            continue
        component = (100.0 - float(value)) if name == "bargain" else float(value)
        total_weight += w[name]
        weighted_sum += w[name] * component

    if total_weight <= 0.0:
        # 四项全缺：没有任何可依据的信息。返回 None 而不是 50——
        # 50 是「中性」的意思，会被当成真实读数展示，等于编造（docs/45 P0-1）。
        return None  # type: ignore[return-value]

    return max(0.0, min(100.0, weighted_sum / total_weight))


def classify_stage(temperature: float, mom4: float) -> str:
    """按 PRD §6.4 依据温度水位与动量方向判定趋势阶段。

    阶段规则（边界 25 / 55 / 80，条件取自 PRD §6.4）::

        | 阶段 | 条件                                   |
        |------|----------------------------------------|
        | 冰点 | 温度 < 25 且 mom4 <= 0                 |
        | 回暖 | 温度 < 25 且 mom4 > 0                  |
        | 温和 | 25 <= 温度 < 55 且 mom4 >= 0           |
        | 下行 | 25 <= 温度 < 55 且 mom4 < 0            |
        | 升温 | 55 <= 温度 < 80 且 mom4 > 0            |
        | 降温 | 55 <= 温度 < 80 且 mom4 < 0            |
        | 过热 | 温度 >= 80                             |

    ``mom4 == 0`` 视为「无正动量」：低温区归 冰点，中温区归 温和，55–80 区间
    既不升温也不降温，按「温和」处理（缺乏上行 momentum 时不标记升温）；温度
    >= 80 时无论动量方向均为 过热。

    :param temperature: 温度值（0–100）。
    :param mom4: 4 周价格动量。
    :return: 阶段中文名。
    """
    if temperature >= 80.0:
        return "过热"

    if temperature >= 55.0:
        # 55 <= 温度 < 80
        if mom4 < 0:
            return "降温"
        if mom4 > 0:
            return "升温"
        return "温和"

    if temperature >= 25.0:
        # 25 <= 温度 < 55
        if mom4 < 0:
            return "下行"
        return "温和"

    # 温度 < 25
    if mom4 > 0:
        return "回暖"
    return "冰点"


def _mean(values: Sequence[float]) -> float:
    """返回 ``values`` 的算术平均；空序列返回 0.0。"""
    if not values:
        return 0.0
    return sum(values) / len(values)


def detect_signals(series: Sequence[Mapping[str, float]]) -> list[dict]:
    """按 PRD §6.5 检测「买入 / 风险」右侧信号事件。

    输入 ``series`` 是按时间升序排列的每周指标快照序列，每项至少含：
    ``price`` / ``vol30`` / ``bargain`` / ``supply`` / ``absorb``。

    规则（PRD §6.5）::

        * 买入信号：price 站上 13 周均线 且 vol30 > 近 13 周 vol30 均值 * 1.2
                   且 bargain 连续 2 周收窄。
        * 风险信号：price 跌破 13 周均线 且 supply 环比 +15%
                   且 absorb 连续 2 周下降。

    实现说明：

    * 「13 周均线」取含当周在内的最近 13 个 ``price`` 的均值（不足 13 周时用
      现有全部样本，样本不足 2 周则不判定）；
    * 「bargain 连续 2 周收窄」指 ``bargain[t] < bargain[t-1] < bargain[t-2]``，
      即连续两周环比下降（议价空间收窄）；
    * 「absorb 连续 2 周下降」指 ``absorb[t] < absorb[t-1] < absorb[t-2]``；
    * 「supply 环比 +15%」指 ``supply[t] >= supply[t-1] * 1.15``；
    * 每个事件记录触发时的指标快照（price / vol30 / bargain / supply / absorb），
      保证可解释。返回值按时间升序，每条形如
      ``{"index": int, "type": "买入"|"风险", "reason": {...快照...}}``。

    :param series: 按时间升序的每周指标快照序列。
    :return: 触发的事件列表（可能为空）。
    """
    events: list[dict] = []
    n = len(series)
    if n < 3:
        return events

    prices = [float(row.get("price", 0.0)) for row in series]
    vols = [float(row.get("vol30", 0.0)) for row in series]
    bargains = [float(row.get("bargain", 0.0)) for row in series]
    supplies = [float(row.get("supply", 0.0)) for row in series]
    absorbs = [float(row.get("absorb", 0.0)) for row in series]

    for i in range(2, n):
        window_start = max(0, i - 12)  # 含当周的最近 13 周
        price_ma13 = _mean(prices[window_start : i + 1])
        vol_ma13 = _mean(vols[window_start : i + 1])

        snapshot = {
            "price": prices[i],
            "vol30": vols[i],
            "bargain": bargains[i],
            "supply": supplies[i],
            "absorb": absorbs[i],
        }

        # 买入信号：站上均线 且 放量 且 bargain 连续 2 周收窄。
        bargain_narrowing = bargains[i] < bargains[i - 1] < bargains[i - 2]
        if (
            prices[i] > price_ma13
            and vol_ma13 > 0.0
            and vols[i] > vol_ma13 * 1.2
            and bargain_narrowing
        ):
            events.append(
                {
                    "index": i,
                    "type": "买入",
                    "reason": dict(snapshot),
                }
            )

        # 风险信号：跌破均线 且 supply 环比 +15% 且 absorb 连续 2 周下降。
        supply_jump = supplies[i - 1] > 0.0 and supplies[i] >= supplies[i - 1] * 1.15
        absorb_falling = absorbs[i] < absorbs[i - 1] < absorbs[i - 2]
        if prices[i] < price_ma13 and supply_jump and absorb_falling:
            events.append(
                {
                    "index": i,
                    "type": "风险",
                    "reason": dict(snapshot),
                }
            )

    return events
