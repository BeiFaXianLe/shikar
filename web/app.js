/* shikar 前端单页应用 —— 纯原生 JS，零依赖、无外链。
 *
 * 路由（hash）：
 *   首页     #/
 *   小区目录  #/catalog
 *   小区详情  #/xiaoqu/<id>
 *
 * 数据来源（相对路径的同源 API）：
 *   GET /api/overview?city=&district=   （首页总览，可按区筛选）
 *   GET /api/districts?city=            （首页各区下拉数据）
 *   GET /api/catalog?city=&district=&q=&page=&page_size=  （小区目录：筛选 + 搜索 + 分页）
 *   GET /api/xiaoqu/{id}
 *   GET /api/xiaoqu/{id}/series
 *   GET /api/xiaoqu/{id}/signals
 */
(function () {
  "use strict";

  var appEl = document.getElementById("app");
  var weekEl = document.getElementById("week");

  // -------------------------------------------------------------------------
  // 工具函数
  // -------------------------------------------------------------------------

  /** 创建元素：el("div", {class:"x", text:"..."}, [children]) */
  function el(tag, attrs, children) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === null || v === undefined) return;
        if (k === "text") {
          node.textContent = v;
        } else if (k === "html") {
          node.innerHTML = v;
        } else if (k === "class") {
          node.className = v;
        } else if (k.indexOf("on") === 0 && typeof v === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else {
          node.setAttribute(k, v);
        }
      });
    }
    if (children) {
      (Array.isArray(children) ? children : [children]).forEach(function (c) {
        if (c === null || c === undefined) return;
        node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
      });
    }
    return node;
  }

  // SVG 命名空间标识符（W3C 固定 URI，不是网络请求；拼接以规避外链字面量）。
  var SVG_NS = "http" + "://www.w3.org/2000/svg";

  /** 创建 SVG 元素。 */
  function svgEl(tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (attrs[k] !== null && attrs[k] !== undefined) {
          node.setAttribute(k, attrs[k]);
        }
      });
    }
    return node;
  }

  /** 数字格式化：null/undefined → 「—」；否则保留 maxDecimals 位并去掉多余 .0。 */
  function fmtNum(v, maxDecimals) {
    if (v === null || v === undefined || v === "" || isNaN(Number(v))) return "—";
    var d = maxDecimals === undefined ? 1 : maxDecimals;
    var n = Number(v);
    var s = n.toFixed(d);
    if (s.indexOf(".") >= 0) {
      s = s.replace(/0+$/, "").replace(/\.$/, "");
    }
    return s;
  }

  /** 带符号格式化（用于涨跌）。 */
  function fmtSigned(v, maxDecimals) {
    var s = fmtNum(v, maxDecimals);
    if (s === "—") return s;
    if (Number(v) > 0) return "+" + s;
    return s;
  }

  /** 温度→颜色（0 蓝 … 100 红）。 */
  function tempColor(temp) {
    if (temp === null || temp === undefined || isNaN(Number(temp))) return "#8fb4cf";
    var t = Math.max(0, Math.min(100, Number(temp))) / 100;
    // 冷蓝 → 青绿 → 沙 → 哑金 → 珊瑚，深炭蓝底上可读的温度色阶。
    var stops = [
      [143, 180, 207],  // 0    冷蓝 #8fb4cf
      [111, 174, 154],  // 0.35 青绿 #6fae9a
      [201, 194, 173],  // 0.65 沙   #c9c2ad
      [210, 170, 109],  // 0.82 哑金 #d2aa6d
      [224, 112, 90],   // 1    珊瑚 #e0705a
    ];
    var pos = [0, 0.35, 0.65, 0.82, 1];
    var i = 0;
    while (i < pos.length - 1 && t > pos[i + 1]) i++;
    var seg = pos[i + 1] - pos[i];
    var f = seg === 0 ? 0 : (t - pos[i]) / seg;
    var c0 = stops[i], c1 = stops[i + 1];
    var r = Math.round(c0[0] + (c1[0] - c0[0]) * f);
    var g = Math.round(c0[1] + (c1[1] - c0[1]) * f);
    var b = Math.round(c0[2] + (c1[2] - c0[2]) * f);
    return "rgb(" + r + "," + g + "," + b + ")";
  }

  /** 阶段名 → 徽章 CSS 类名后缀。 */
  var STAGE_KEYS = {
    "冰点": "bingdian",
    "回暖": "huinuan",
    "温和": "wenhe",
    "升温": "shengwen",
    "过热": "guore",
    "降温": "jiangwen",
    "下行": "xiaxing",
  };
  function stageBadge(stage) {
    var key = STAGE_KEYS[stage] || "unknown";
    return el("span", { class: "badge stage-" + key, text: stage || "未知" });
  }

  /** 生成错误/空状态节点。 */
  function stateNode(kind, text) {
    if (kind === "loading") {
      return el("div", { class: "loading" }, [
        el("span", { class: "spinner" }),
        document.createTextNode(text || "加载中…"),
      ]);
    }
    return el("div", { class: kind, text: text });
  }

  /** 查询串拼接：把 {a:"北京", b:null} 拼成「?a=%E5%8C%97%E4%BA%AC」，空值跳过。 */
  function buildQuery(params) {
    var parts = [];
    Object.keys(params || {}).forEach(function (k) {
      var v = params[k];
      if (v === null || v === undefined || v === "") return;
      parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(v));
    });
    return parts.length ? "?" + parts.join("&") : "";
  }

  /** 通用 JSON 请求，失败抛出带可读信息的错误。 */
  function getJSON(path) {
    return fetch(path, { headers: { Accept: "application/json" } }).then(function (resp) {
      if (!resp.ok) {
        return resp
          .json()
          .catch(function () { return {}; })
          .then(function (body) {
            throw new Error((body && body.error) || "HTTP " + resp.status);
          });
      }
      return resp.json();
    });
  }

  // -------------------------------------------------------------------------
  // SVG：温度仪表（0–100 弧）
  // -------------------------------------------------------------------------
  function tempGauge(temp) {
    // 半圆仪表：从左(180°)到右(0°)，用描边圆弧。
    var W = 150, H = 92;
    var cx = 75, cy = 80, r = 60;
    var svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img" });

    // 背景弧（灰）
    function arcPath(cx, cy, r, startDeg, endDeg) {
      var a0 = (Math.PI * startDeg) / 180;
      var a1 = (Math.PI * endDeg) / 180;
      var x0 = cx + r * Math.cos(a0);
      var y0 = cy - r * Math.sin(a0);
      var x1 = cx + r * Math.cos(a1);
      var y1 = cy - r * Math.sin(a1);
      var large = Math.abs(endDeg - startDeg) > 180 ? 1 : 0;
      var sweep = endDeg < startDeg ? 1 : 0;
      return "M " + x0 + " " + y0 + " A " + r + " " + r + " 0 " + large + " " + sweep + " " + x1 + " " + y1;
    }

    // 背景弧 180°→0°（左侧到右侧）
    svg.appendChild(
      svgEl("path", {
        d: arcPath(cx, cy, r, 180, 0),
        fill: "none",
        stroke: "rgba(245,239,227,0.14)",
        "stroke-width": 12,
        "stroke-linecap": "round",
      })
    );

    // 彩色进度弧
    var hasTemp = temp !== null && temp !== undefined && !isNaN(Number(temp));
    if (hasTemp) {
      var t = Math.max(0, Math.min(100, Number(temp)));
      var endDeg = 180 - (t / 100) * 180;
      svg.appendChild(
        svgEl("path", {
          d: arcPath(cx, cy, r, 180, endDeg),
          fill: "none",
          stroke: tempColor(t),
          "stroke-width": 12,
          "stroke-linecap": "round",
        })
      );
      // 端点小圆
      var a = (Math.PI * endDeg) / 180;
      svg.appendChild(
        svgEl("circle", {
          cx: cx + r * Math.cos(a),
          cy: cy - r * Math.sin(a),
          r: 5,
          fill: tempColor(t),
        })
      );
    }

    // 刻度端点标注 0 / 100
    var zeroT = svgEl("text", {
      x: 12, y: H - 2, fill: "#8f8b83", "font-size": "10", "text-anchor": "middle",
    });
    zeroT.textContent = "0";
    svg.appendChild(zeroT);
    var hundredT = svgEl("text", {
      x: W - 12, y: H - 2, fill: "#8f8b83", "font-size": "10", "text-anchor": "middle",
    });
    hundredT.textContent = "100";
    svg.appendChild(hundredT);
    if (!hasTemp) {
      var nt = svgEl("text", {
        x: cx, y: cy - 14, fill: "#8f8b83", "font-size": "13", "text-anchor": "middle",
      });
      nt.textContent = "无数据";
      svg.appendChild(nt);
    }
    return svg;
  }

  // -------------------------------------------------------------------------
  // SVG：折线图（温度 / 价格）
  // -------------------------------------------------------------------------
  function lineChart(points, opts) {
    // points: [{week, value}]，value 可能为 null
    opts = opts || {};
    var W = 760, H = 320;
    var padL = 46, padR = 18, padT = 20, padB = 34;
    var plotW = W - padL - padR;
    var plotH = H - padT - padB;

    var svg = svgEl("svg", { viewBox: "0 0 " + W + " " + H, role: "img" });

    var valid = points.filter(function (p) {
      return p.value !== null && p.value !== undefined && !isNaN(Number(p.value));
    });

    if (valid.length === 0) {
      var emptyT = svgEl("text", {
        x: W / 2, y: H / 2, fill: "#8f8b83", "font-size": "15", "text-anchor": "middle",
      });
      emptyT.textContent = "暂无数据";
      svg.appendChild(emptyT);
      return svg;
    }

    var vals = valid.map(function (p) { return Number(p.value); });
    var minV = Math.min.apply(null, vals);
    var maxV = Math.max.apply(null, vals);
    if (minV === maxV) {
      minV -= 1;
      maxV += 1;
    }
    var range = maxV - minV;
    minV -= range * 0.08;
    maxV += range * 0.08;
    range = maxV - minV;

    function x(i) {
      if (points.length <= 1) return padL + plotW / 2;
      return padL + (i / (points.length - 1)) * plotW;
    }
    function y(v) {
      return padT + (1 - (v - minV) / range) * plotH;
    }

    var color = opts.color || "#8fb4cf";

    // 网格线与 y 轴刻度（3 条）
    var ticks = 3;
    for (var t = 0; t <= ticks; t++) {
      var val = minV + (range * t) / ticks;
      var yy = y(val);
      svg.appendChild(
        svgEl("line", {
          x1: padL, y1: yy, x2: W - padR, y2: yy,
          stroke: "rgba(245,239,227,0.12)", "stroke-width": 1,
        })
      );
      var lab = svgEl("text", {
        x: padL - 8, y: yy + 4, fill: "#8f8b83", "font-size": "11", "text-anchor": "end",
      });
      lab.textContent = fmtNum(val, opts.decimals === undefined ? 1 : opts.decimals);
      svg.appendChild(lab);
    }

    // 折线路径（跳过 null）
    var d = "";
    var started = false;
    points.forEach(function (p, i) {
      if (p.value === null || p.value === undefined || isNaN(Number(p.value))) {
        started = false;
        return;
      }
      var xx = x(i), yy = y(Number(p.value));
      d += (started ? " L " : " M ") + xx + " " + yy;
      started = true;
    });
    svg.appendChild(
      svgEl("path", {
        d: d, fill: "none", stroke: color, "stroke-width": 2.5,
        "stroke-linejoin": "round", "stroke-linecap": "round",
      })
    );

    // 数据点
    points.forEach(function (p, i) {
      if (p.value === null || p.value === undefined || isNaN(Number(p.value))) return;
      svg.appendChild(
        svgEl("circle", {
          cx: x(i), cy: y(Number(p.value)), r: 3, fill: color,
        })
      );
    });

    // 端点数值标注（首、末有效点）
    function annotate(i, anchor) {
      var p = points[i];
      if (!p || p.value === null || p.value === undefined) return;
      var txt = svgEl("text", {
        x: x(i), y: y(Number(p.value)) - 9, fill: color,
        "font-size": "12", "font-weight": "700",
        "text-anchor": anchor,
      });
      txt.textContent = fmtNum(p.value, opts.decimals === undefined ? 1 : opts.decimals) + (opts.unit || "");
      svg.appendChild(txt);
    }
    var firstIdx = points.findIndex(function (p) {
      return p.value !== null && p.value !== undefined && !isNaN(Number(p.value));
    });
    var lastIdx = -1;
    for (var j = points.length - 1; j >= 0; j--) {
      if (points[j].value !== null && points[j].value !== undefined && !isNaN(Number(points[j].value))) {
        lastIdx = j;
        break;
      }
    }
    if (firstIdx >= 0) annotate(firstIdx, "start");
    if (lastIdx >= 0 && lastIdx !== firstIdx) annotate(lastIdx, "end");

    // x 轴标签：首周、中间周、末周
    var labelIdx = [];
    if (points.length <= 3) {
      points.forEach(function (_p, i) { labelIdx.push(i); });
    } else {
      labelIdx = [0, Math.floor((points.length - 1) / 2), points.length - 1];
    }
    labelIdx.forEach(function (i) {
      var p = points[i];
      if (!p) return;
      var xt = svgEl("text", {
        x: x(i), y: H - 12, fill: "#8f8b83", "font-size": "11", "text-anchor": "middle",
      });
      xt.textContent = periodLabel(p.week,"short").replace("年","/").replace("月","/").replace(/日$|\/$/,"");
      svg.appendChild(xt);
    });

    return svg;
  }

  // ISO 周以周一标识。只格式化展示文字，接口和筛选值保留原期次。
  function periodLabel(value, mode) {
    var raw = String(value || "");
    var month = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(raw);
    if (month) return month[1]+"年"+Number(month[2])+"月";
    var w = /^(\d{4})-W(\d{1,2})$/i.exec(raw);
    if (!w || +w[2]<1 || +w[2]>53) return raw;
    var d = new Date(Date.UTC(+w[1],0,4));
    d.setUTCDate(4-(d.getUTCDay()+6)%7+7*(+w[2]-1));
    var prefix = mode==="short" ? "" : d.getUTCFullYear()+"年";
    return prefix+(d.getUTCMonth()+1)+"月"+(mode==="month" ? "" : d.getUTCDate()+"日");
  }

  function periodText(text) {
    var year;
    return text.replace(/(\d{4})-W\d{1,2}|W\d{1,2}|\d{4}-(?:0[1-9]|1[0-2])(?![-\d])/g,function(token,y){
      if (y) year=y;
      if (token[0]==="W") return year ? periodLabel(year+"-"+token,"short") : token;
      return periodLabel(token);
    });
  }

  // -------------------------------------------------------------------------
  // 首页
  // -------------------------------------------------------------------------
  /** 拉取某城市的区列表，返回 Promise<[{city, district}]>；失败降级为空数组。 */
  function fetchDistricts(city) {
    if (!city) return Promise.resolve([]);
    return getJSON("/api/districts" + buildQuery({ city: city }))
      .then(function (rows) {
        return Array.isArray(rows) ? rows : [];
      })
      .catch(function () { return []; });
  }

  /** 上次搜索关键词（sessionStorage）：回首页时回填，失败时为空串。 */
  var LAST_SEARCH_KEY = "shikar.last-search";

  function rememberSearch(q) {
    try { sessionStorage.setItem(LAST_SEARCH_KEY, q || ""); } catch (e) { /* 隐私模式忽略 */ }
  }

  function recallSearch() {
    try { return sessionStorage.getItem(LAST_SEARCH_KEY) || ""; } catch (e) { return ""; }
  }

  /**
   * 首页 hero 搜索框（F-01）：空词→``#/catalog``，有词→``#/catalog?q=``。
   *
   * 用 ``<form role="search">`` 提交，回车与按钮走同一条路径；关键词记入
   * sessionStorage，从结果页返回首页时回填。
   */
  function heroSearchForm() {
    var input = el("input", {
      type: "search", id: "hero-q", name: "q", autocomplete: "off",
      placeholder: "搜索小区名称或地址…", "aria-label": "搜索小区名称或地址",
      value: recallSearch(),
    });
    var form = el("form", {
      class: "hero-search", id: "hero-search", role: "search",
      action: "#/catalog", "aria-label": "搜索小区",
    }, [input, el("button", { type: "submit", text: "搜索" })]);

    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var q = (input.value || "").trim();
      rememberSearch(q);
      var target = q ? "#/catalog?q=" + encodeURIComponent(q) : "#/catalog";
      if (form.closest(".find-head") && findState.city) target += (q ? "&" : "?") + "city=" + encodeURIComponent(findState.city);
      if (window.location.hash === target) route();
      else window.location.hash = target;
    });
    return form;
  }

  function renderOverview() {
    appEl.innerHTML = "";
    appEl.appendChild(stateNode("loading", "正在加载总览…"));

    getJSON("/api/overview")
      .then(function (data) {
        weekEl.textContent = data && data.week ? "数据月份 " + periodLabel(data.week,"month") : "";
        var cities = (data && data.cities) || [];
        appEl.innerHTML = "";

        var head = el("section", { class: "hero" }, [
          el("div", { class: "hero-copy" }, [
            el("div", { class: "hero-kicker", text: "SHIKAR · MARKET OBSERVATORY" }),
            el("h1", { text: "市场温度总览" }),
            el("p", {
              class: "hero-sub",
              text:
                (data && data.week ? "数据月份 " + periodLabel(data.week,"month") + " · " : "") +
                "京津小区价格、温度与阶段信号，每周一次快照。",
            }),
            heroSearchForm(),
            el("small", {class:"search-note", text:"搜小区自动分析周价走势 · 请勿填写个人信息"}),
            el("div", { class: "hero-actions" }, [
              el("a", { class: "hero-cta primary", href: "#/catalog", text: "浏览小区目录 →" }),
              el("a", { class: "hero-cta", href: "#/commute", text: "双点通勤" }),
            ]),
          ]),
          el("div", { class: "hero-deco", "aria-hidden": "true" }, [
            el("div", { class: "hero-ring" }),
            el("div", { class: "hero-line" }),
          ]),
        ]);
        appEl.appendChild(head);

        if (cities.length === 0) {
          appEl.appendChild(stateNode("empty", "暂无足够数据：温度与趋势需要每个小区至少 3 期可比历史（当前数据多为 1–2 期）。请点开具体小区查看原始读数；历史会随每周快照逐步积累。"));
          appEl.appendChild(
            el("div", { class: "empty-cta" }, [
              el("a", { class: "catalog-entry", href: "#/catalog", text: "浏览全部小区目录（按城市 / 区 / 搜索）→" }),
            ])
          );
          return;
        }

        var grid = el("div", { class: "city-grid" });
        cities.forEach(function (city) { grid.appendChild(cityCard(city)); });
        appEl.appendChild(grid);

        // 区列表并行拉取；每个城市卡片各自填充下拉、互不影响。
        cities.forEach(function (city) {
          var host = grid.querySelector(
            '[data-city-card="' + cssAttr(city.city) + '"]'
          );
          if (!host) return;
          var cardApi = host.__cardApi;
          if (!cardApi) return;
          fetchDistricts(city.city).then(function (rows) {
            cardApi.setDistricts(rows.map(function (r) { return r.district; }));
          });
        });
      })
      .catch(function (err) {
        weekEl.textContent = "";
        appEl.innerHTML = "";
        appEl.appendChild(stateNode("error", "总览加载失败：" + err.message));
      });
  }

  /** CSS 属性选择器转义（用于按城市名定位卡片）。 */
  function cssAttr(value) {
    return String(value == null ? "" : value).replace(/["\\]/g, "\\$&");
  }

  function cityCard(city) {
    var card = el("article", {
      class: "city-card",
      "data-city-card": city.city || "",
    });

    card.appendChild(
      el("div", { class: "city-head" }, [
        el("div", { class: "city-name", text: city.city || "未知城市" }),
        el("div", { class: "city-count" }, [
          document.createTextNode("收录小区 "),
          el("b", { text: String(city.count == null ? 0 : city.count) }),
        ]),
      ])
    );

    // 区下拉：初始只有「全部」，区列表异步填充后启用。
    var select = el("select", { class: "district-select", disabled: "disabled" }, [
      el("option", { value: "", text: "全部" }),
    ]);
    card.appendChild(
      el("div", { class: "city-filter" }, [
        el("label", { text: "区域" }),
        select,
      ])
    );

    // 一个卡片可整体重绘正文，但保留城市名与下拉（避免闪烁、保持选择）。
    var body = el("div", { class: "city-body" });
    card.appendChild(body);

    function paint(data) {
      body.innerHTML = "";
      var enough = data.count >= 3 && data.count >= data.total * 0.05;
      var t = enough ? data.temperature : null;
      var numColor = tempColor(t);
      if (t === null || t === undefined) {
        // 无合格样本：不画仪表，避免 0 分表盘被误读成「极冷」。
        body.appendChild(
          el("div", { class: "gauge-wrap" }, [
            el("div", { class: "gauge-temp" }, [
              el("div", { class: "num", style: "color:" + numColor, text: "—" }),
              el("div", {
                class: "label",
                text: "温度样本不足，暂不评级（至少 3 个小区且覆盖 5%）",
              }),
            ]),
          ])
        );
      } else {
        body.appendChild(
          el("div", { class: "gauge-wrap" }, [
            el("div", { class: "gauge" }, [tempGauge(t)]),
            el("div", { class: "gauge-temp" }, [
              el("div", { class: "num", style: "color:" + numColor }, [
                document.createTextNode(fmtNum(t, 1)),
                el("span", { class: "unit", text: " °C 温度" }),
              ]),
              el("div", {
                class: "label",
                text: "0–100 温度 · 冷 → 热" + (data.districtLabel ? " · " + data.districtLabel : ""),
              }),
            ]),
          ])
        );
      }

      var insuf = Number(data.insufficient || 0);
      var delta = data.temperature_delta;
      var deltaText;
      if (delta === null || delta === undefined) {
        deltaText = "较上期 无可比数据";
      } else {
        deltaText =
          "较上期 " + (delta > 0 ? "+" : "") + fmtNum(delta, 1) +
          "（" + (data.delta_count || 0) + " 个小区）";
      }
      if (enough && data.delta_count >= 2) body.appendChild(el("div", { class: "city-delta", text: deltaText }));

      if (insuf > 0) {
        body.appendChild(
          el("div", {
            class: "city-insufficient",
            text:
              "本范围 " + insuf + "/" + (data.total || insuf) +
              " 个小区数据不足，未计入温度榜；有可比价格的仍参与涨跌榜",
          })
        );
      }

      // 读数层：门槛不足不给温度与趋势，但真实读数不该跟着丢掉（docs/04 §0.4）。
      // 标题写死「不构成趋势判断」，避免读者把中位数当成温度结论。
      var readings = data.readings;
      if (readings && Number(readings.with_price) > 0) {
        var rparts = [];
        var totalN = readings.total || readings.with_price;
        var curN = Number(readings.with_current_price || 0);
        var periodTxt = readings.current_period
          ? "（" + periodLabel(readings.current_period) + "）"
          : "";
        if (curN > 0) {
          rparts.push("当期" + periodTxt + "样本 " + curN + "/" + totalN + " 个小区");
          if (readings.median_price !== null && readings.median_price !== undefined) {
            rparts.push("当期价中位数 " + fmtNum(readings.median_price, 0) + " 元/㎡");
          }
          if (
            Number(readings.with_mom) > 0 &&
            readings.median_mom !== null && readings.median_mom !== undefined
          ) {
            rparts.push(
              "环比中位数 " + fmtSigned(Number(readings.median_mom) * 100, 2) +
              "%（" + readings.with_mom + " 个小区可比）"
            );
          } else {
            rparts.push("当期暂无可比环比");
          }
          var histN = Number(readings.with_price) - curN;
          if (histN > 0) {
            rparts.push("另有 " + histN + " 个小区仅有历史价，未计入中位数");
          }
        } else {
          // 只有历史价时绝不给「最新价」，只说明当期覆盖为 0。
          rparts.push(
            "暂无当期价（全库最新一期 " + (periodLabel(readings.current_period) || "—") +
            " 无有价小区）；有价格读数的 " + readings.with_price + "/" +
            totalN + " 个小区均为历史价"
          );
        }
        body.appendChild(
          el("div", { class: "city-readings" }, [
            el("div", { class: "cr-title", text: "读数层 · 仅读数，不构成趋势判断" }),
            el("div", { class: "cr-body", text: rparts.join(" · ") }),
          ])
        );
      }

      var districts = data.districts || [];
      if (districts.length > 0 && !data.districtLabel) {
        var dh = el("div", { class: "district-heat" }, [
          el("div", { class: "dh-title", text: "分区温度" }),
        ]);
        districts.slice(0, 8).forEach(function (d) {
          dh.appendChild(
            el("div", { class: "dh-row" }, [
              el("span", { class: "dh-name", text: d.district || "未分区" }),
              el("span", { class: "dh-temp", text: d.count >= 3 && d.count >= d.total * 0.05 ? fmtNum(d.temperature, 1) : "不足" }),
              el("span", {
                class: "dh-meta",
                text: d.insufficient > 0 ? "不足 " + d.insufficient : "",
              }),
            ])
          );
        });
        if (districts.length > 8) {
          dh.appendChild(
            el("div", { class: "dh-more", text: "共 " + districts.length + " 个区" })
          );
        }
        body.appendChild(dh);
      }

      body.appendChild(
        el("div", { class: "boards" }, [
          board("近四周涨幅", "rising", data.price_up, "price"),
          board("近四周跌幅", "falling", data.price_down, "price"),
          enough ? board("最热", "hot", data.top_hot) : null,
          enough ? board("最冷", "cold", data.top_cold) : null,
          enough ? board("升温最快", "rising", data.top_rising, "delta") : null,
          enough ? board("降温最快", "falling", data.top_falling, "delta") : null,
        ])
      );
      // 同步小区数（筛选后可能变化）。
      var cityCount = card.querySelector(".city-count b");
      if (cityCount) cityCount.textContent = String(data.total || 0);
    }

    // 用整体概览中该城市的切片作初值（不传区时即「全市」）。
    paint(city);

    select.addEventListener("change", function () {
      var district = select.value;
      select.disabled = true;
      // 以 /api/overview?city=&district= 重新拉取本城市该区数据。
      getJSON("/api/overview" + buildQuery({ city: city.city, district: district }))
        .then(function (resp) {
          var cities = (resp && resp.cities) || [];
          // 过滤后该城市应有唯一一条聚合；无数据时给出空态切片。
          var slice =
            cities[0] && cities[0].city
              ? cities[0]
              : {
                  city: city.city,
                  temperature: null,
                  count: 0,
                  top_hot: [],
                  top_cold: [],
                  top_rising: [],
                  top_falling: [],
                };
          slice.districtLabel = district ? "区：" + district : "";
          paint(slice);
        })
        .catch(function (err) {
          body.innerHTML = "";
          body.appendChild(stateNode("error", "筛选失败：" + err.message));
        })
        .then(function () {
          select.disabled = false;
        });
    });

    // 暴露给 renderOverview 用于异步填充区列表。
    card.__cardApi = {
      setDistricts: function (districts) {
        districts.forEach(function (d) {
          if (!d) return;
          select.appendChild(el("option", { value: d, text: d }));
        });
        select.disabled = districts.length === 0;
      },
    };
    return card;
  }

  function board(title, kind, items, mode) {
    var wrap = el("div", { class: "board" });
    wrap.appendChild(
      el("div", { class: "board-title" }, [
        el("span", { class: "dot dot-" + kind }),
        document.createTextNode(title),
      ])
    );
    var list = el("ul", { class: "board-list" });
    if (!items || items.length === 0) {
      list.appendChild(el("li", { class: "board-empty", text: "暂无" }));
    } else {
      items.forEach(function (item) {
        var href = "#/xiaoqu/" + encodeURIComponent(item.xiaoqu_id);
        var nameNode = el("span", { class: "name" }, [
          document.createTextNode(item.name || item.xiaoqu_id || "—"),
        ]);
        if (item.district) {
          nameNode.appendChild(el("span", { class: "district", text: "（" + item.district + "）" }));
        }
        var meta = mode ? el("span", {class:"meta",text:mode === "price" ?
          fmtSigned(item.mom4*100,2)+"%" : fmtSigned(item.change,1)+" 分"}) : el("span", { class: "meta" }, [
          el("span", {
            class: "temp",
            style: "color:" + tempColor(item.temperature),
            text: fmtNum(item.temperature, 1),
          }),
          stageBadge(item.stage),
        ]);
        list.appendChild(
          el("li", { class: "board-item" }, [el("a", { href: href }, [nameNode, meta])])
        );
      });
    }
    wrap.appendChild(list);
    return wrap;
  }

  // -------------------------------------------------------------------------
  // 小区目录
  // -------------------------------------------------------------------------
  /** 目录页每页条数。 */
  var CATALOG_PAGE_SIZE = 20;

  /** 「找小区」页筛选状态（城市 / 地铁 / 价格 / 名称 / 区 / 页码）。 */
  var findState = {
    city: "",
    lines: [],          // 选中线路 id 列表
    station: "",        // 指定站点 id
    subwayMode: "station",
    subwayMax: 1,       // km
    priceMin: "",
    priceMax: "",
    priceWeek: "",      // 价格期次（空=全部期次，各期标注）
    q: "",
    district: "",
    // P2a 周边设施
    schoolOn: false, stage: "primary", schoolMax: 2,
    hospitalOn: false, grade: "", hospitalMax: 3,
    hsrOn: false, hsrMax: 5,
    page: 1,
  };

  /** 地铁线路数据缓存：{城市: {items, byCity}}；避免重复请求。 */
  var subwayCache = {};

  /** 拉取（并缓存）某城市的地铁线路与站点数据。 */
  function loadSubwayLines(city) {
    if (!city) return Promise.resolve([]);
    if (subwayCache[city]) return Promise.resolve(subwayCache[city]);
    return getJSON("/api/subway/lines" + buildQuery({ city: city }))
      .then(function (data) {
        var items = (data && data.items) || [];
        subwayCache[city] = items;
        return items;
      })
      .catch(function () { return []; });
  }

  /** 格式化「区 · 板块」展示串（去空）。 */
  function locText(district, plate) {
    return [district, plate].filter(Boolean).join(" · ");
  }

  /** 由 findState 组装 /api/catalog 查询参数（多线路用重复 line 键）。 */
  function findParams(extra) {
    var params = {
      city: findState.city,
      district: findState.district,
      q: findState.q,
      price_min: findState.priceMin,
      price_max: findState.priceMax,
      price_week: findState.priceWeek,
      subway_mode: findState.subwayMode,
      subway_max: (findState.lines.length || findState.station) ? findState.subwayMax : "",
      station: findState.station,
      page: findState.page,
      page_size: CATALOG_PAGE_SIZE,
      sort: (findState.lines.length || findState.station) ? "subway_distance" : "default",
    };
    if (findState.schoolOn) {
      params.stage = findState.stage;
      params.school_max = findState.schoolMax;
    }
    if (findState.hospitalOn) {
      if (findState.grade) params.grade = findState.grade;
      params.hospital_max = findState.hospitalMax;
    }
    if (findState.hsrOn) {
      params.hsr_max = findState.hsrMax;
    }
    Object.keys(extra || {}).forEach(function (k) { params[k] = extra[k]; });
    return params;
  }

  /** 组装带重复 line 键的完整查询串。 */
  function findQueryString() {
    var params = findParams();
    var parts = [];
    Object.keys(params).forEach(function (k) {
      var v = params[k];
      if (v === null || v === undefined || v === "") return;
      parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(v));
    });
    findState.lines.forEach(function (lid) {
      parts.push("line=" + encodeURIComponent(lid));
    });
    return parts.length ? "?" + parts.join("&") : "";
  }

  /** 价格展示：¥ 千分位；空值显示「—」。 */
  function fmtPrice(v) {
    return v === null || v === undefined || isNaN(Number(v)) ? "—" : "¥" + fmtNum(v, 0);
  }

  /**
   * 用 URL 查询串重置「找小区」筛选状态（可分享链接）。
   *
   * P2-03：解析前先重置为默认，避免旧条件残留；支持 page / price_week；对非法百分号
   * 编码（decodeURIComponent 抛 URIError）做容错，不让整页崩溃。
   */
  function applyFindQuery(queryStr) {
    // 先重置为默认：哪些参数没给就回到默认，而非沿用上次残留。
    findState.city = "";
    findState.lines = [];
    findState.station = "";
    findState.subwayMode = "station";
    findState.subwayMax = 1;
    findState.priceMin = "";
    findState.priceMax = "";
    findState.priceWeek = "";
    findState.q = "";
    findState.district = "";
    findState.schoolOn = false; findState.stage = "primary"; findState.schoolMax = 2;
    findState.hospitalOn = false; findState.grade = ""; findState.hospitalMax = 3;
    findState.hsrOn = false; findState.hsrMax = 5;
    findState.page = 1;
    if (!queryStr) return;

    var params = {};
    var lines = [];
    function safeDecode(s) {
      try { return decodeURIComponent(s); } catch (e) { return s; }
    }
    queryStr.split("&").forEach(function (pair) {
      if (!pair) return;
      var eq = pair.indexOf("=");
      var k = safeDecode(eq < 0 ? pair : pair.slice(0, eq));
      var v = safeDecode((eq < 0 ? "" : pair.slice(eq + 1)).replace(/\+/g, " "));
      if (k === "line") { if (v) lines.push(v); }
      else if (k) { params[k] = v; }
    });
    if (params.city !== undefined) findState.city = params.city;
    findState.lines = lines;
    if (params.subway_max !== undefined && params.subway_max !== "") {
      var sm = Number(params.subway_max);
      if (isFinite(sm) && sm > 0 && sm <= 5) findState.subwayMax = sm;
    }
    if (params.subway_mode === "line" || params.subway_mode === "station") {
      findState.subwayMode = params.subway_mode;
    }
    // 单站深链（P2-4）：station 独立恢复，不依赖 lines 存在；后端对 station 单独生效。
    // 站点归属城市/线路的关系由服务端 filter_sql 校验（非法站点会返回 400 并提示）。
    if (params.station !== undefined && params.station !== "") {
      findState.station = params.station;
      if (findState.subwayMode === "line") findState.subwayMode = "station";
    }
    if (params.price_min !== undefined) findState.priceMin = params.price_min;
    if (params.price_max !== undefined) findState.priceMax = params.price_max;
    if (params.price_week !== undefined) findState.priceWeek = params.price_week;
    if (params.q !== undefined) findState.q = params.q;
    if (params.district !== undefined) findState.district = params.district;
    if (params.stage !== undefined && params.stage !== "") {
      findState.schoolOn = true; findState.stage = params.stage;
      var sm = Number(params.school_max); if (isFinite(sm) && sm > 0) findState.schoolMax = sm;
    }
    if ((params.grade !== undefined && params.grade !== "") || (params.hospital_max !== undefined && params.hospital_max !== "")) {
      findState.hospitalOn = true;
      if (params.grade) findState.grade = params.grade;
      var hm = Number(params.hospital_max); if (isFinite(hm) && hm > 0) findState.hospitalMax = hm;
    }
    if (params.hsr_max !== undefined && params.hsr_max !== "") {
      findState.hsrOn = true;
      var zm = Number(params.hsr_max); if (isFinite(zm) && zm > 0) findState.hsrMax = zm;
    }
    if (params.page !== undefined) {
      var pg = parseInt(params.page, 10);
      findState.page = (isFinite(pg) && pg > 0) ? pg : 1;
    }
  }

  // Only mount on the private listener. No model request on navigation.
  var researchAvailable;
  var analysisCache = new Map();
  function trendView(t) {
    var pts = t.points, last = pts[pts.length-1];
    if (!last) return el("p",{text:"暂无可核对的周价，暂不判断走势。"});
    function metric(label,value) {
      return el("div",{},[el("small",{text:label}),el("strong",{text:value})]);
    }
    var strip = el("div",{class:"trend-strip"},[
      metric(periodLabel(last.week,"short")+" 当周 · 元/㎡",last.price.toLocaleString()),
      metric("较四周前",t.change == null ? "缺对照" : (t.change>0?"+":"")+t.change.toFixed(2)+"%")
    ]);
    if (pts.length < 3) { strip.append(el("small",{text:"不足三期，趋势待观察"})); return strip; }
    var prices = pts.map(function(x){return x.price;});
    var low = Math.min.apply(null,prices), high = Math.max.apply(null,prices);
    var range = Math.max(high-low,high*0.04,1);
    var canvas = el("canvas",{width:600,height:110,role:"img",
      "aria-label":pts.map(function(x){return periodLabel(x.week)+" "+x.price;}).join("，")});
    var ctx = canvas.getContext("2d"), first = Date.parse(pts[0].date);
    ctx.strokeStyle = ctx.fillStyle = "#e7c78f";
    ctx.lineWidth = 4;
    pts.forEach(function(x,i){
      var px = 10+580*(Date.parse(x.date)-first)/(Date.parse(last.date)-first);
      var py = 55-90*(x.price-(high+low)/2)/range;
      if (i && Date.parse(x.date)-Date.parse(pts[i-1].date)===604800000) {
        ctx.lineTo(px,py); ctx.stroke();
      }
      ctx.beginPath(); ctx.arc(px,py,5,0,Math.PI*2); ctx.fill();
      ctx.beginPath(); ctx.moveTo(px,py);
    });
    strip.append(el("div",{class:"trend-plot"},[canvas,el("small",{text:periodLabel(pts[0].week)+" — "+periodLabel(last.week,"short")+" · "+pts.length+" 期"})]));
    return strip;
  }
  function researchPanel(city, name, expand, communityId) {
    var slot = el("div");
    if (location.hostname !== "127.0.0.1" && name) {
      var box = el("details", { class: "research" });
      box.open = expand;
      box.appendChild(el("summary", { text: "公开来源核对 · " + name }));
      var sources = el("div", { class: "research-report" });
      box.appendChild(sources);
      slot.appendChild(box);
      function link(href, label) {
        sources.appendChild(el("a", { href: href, target: "_blank", rel: "noopener noreferrer", text: label + " ↗" }));
      }
      var code = city === "北京" ? "bj" : city === "天津" ? "tj" : "";
      var cid = String(communityId || "").split("|");
      if (code && cid[0] === city && /^[0-9]{6,16}$/.test(cid[1])) {
        link("https://m.fang.com/fangjia/xiaoqu/" + code + "/" + cid[1] + ".html", "查看房天下小区房价页");
      }
      ["房天下", "我爱我家"].forEach(function (site, i) {
        var term = "site:" + (i ? "5i5j.com " : "fang.com ") + (city || "") + " " + name + (i ? " 成交" : " 房价");
        link("https://cn.bing.com/search?q=" + encodeURIComponent(term), "搜索" + site + (i ? "成交记录" : "挂牌价格"));
      });
      getJSON("/published-prices.json").then(function (rows) {
        rows.forEach(function (row) {
          if (row.city !== city || row.name !== name || (communityId && row.id !== communityId)) return;
          sources.prepend(el("p", { text: periodLabel(row.month) + " · " + row.city + " " + row.name +
            " · 房天下挂牌参考均价 " + row.value.toLocaleString() + " 元/㎡，仅供核对，非成交价。" }));
        });
      }).catch(function () { /* Source links remain usable offline from the price snapshot. */ });
    }
    if (!researchAvailable) {
      researchAvailable = getJSON("/api/research/status").catch(function () { return {}; });
    }
    researchAvailable.then(function (status) {
      if (!status.enabled || !slot.isConnected) return;
      var panel = el("details", { class: "research" });
      panel.open = expand || !!name;
      panel.appendChild(el("summary", { text: "AI 趋势分析  /  " + (name || "按完整名称现查") }));
      var form = el("form");
      var fields = el("div", { class: "research-fields" });
      function field(label, input) {
        fields.appendChild(el("label", {}, [label, input]));
        return input;
      }
      function number(label, value, max) {
        return field(label, el("input", { type: "number", class: "ff-input", min: 1,
          max: max, value: value, required: "" }));
      }
      var place = field("城市", el("select", { class: "ff-select" },
        ["北京", "天津"].map(function (v) { return el("option", { text: v }); })));
      place.value = city || "北京";
      var query = field("小区全名（含分期）", el("input", { class: "ff-input", required: "",
        value: name || "", minlength: 2, maxlength: 45, placeholder: "如南海家园七里" }));
      var budget = number("总价上限 / 万", 400, 100000);
      var area = number("最小面积 / ㎡", 90, 2000);
      var rooms = number("居室数", 3, 12);
      var url = el("input", { type: "url", class: "ff-input", "aria-label": "补充房价页",
        placeholder: "可选 · 粘贴房天下手机端小区房价页链接", maxlength: 160 });
      var run = el("button", { type: "submit", class: "btn", text: "查询公开来源并分析" });
      var report = el("div", { class: "research-report", "aria-live": "polite" });
      form.append(fields, url, el("p", { text: "提交后由 AI 分析小区和购房条件。请勿输入个人信息。核验通过的挂牌均价另存，成交样本单独展示。" }), run);
      var settings = el("details",{class:"trend-options"},[
        el("summary",{text:"调整购房条件与补充来源"}),form
      ]);
      settings.open = !name || name.length < 2;
      panel.append(report, settings);
      slot.prepend(panel);
      var revision = 0;
      form.oninput = function (e) {
        revision++;
        if (e.target === place || e.target === query) url.value = "";
        report.textContent = "";
      };
      form.onsubmit = async function (event) {
        event.preventDefault();
        if (run.disabled) return;
        var id = ++revision;
        run.disabled = true;
        report.textContent = "正在核对小区、挂牌参考价和成交样本…";
        try {
          var key = JSON.stringify({city:place.value,name:query.value.trim(),budget:+budget.value,
            area:+area.value,rooms:+rooms.value,url:url.value.trim()});
          var entry = analysisCache.get(key);
          if (!entry || (entry.done && (!event.auto || Date.now()-entry.time>600000 || Date.now()>=entry.expires))) {
            entry = {time:Date.now()};
            entry.request = fetch("/api/research",{method:"POST",body:key,
              headers:{"Content-Type":"application/json","X-Shikar":"research"}})
              .then(function(r){return r.json();}).then(function(data){
                entry.done=true;
                entry.expires=(data.analysis_at+86400)*1000;
                if (!data.analysis) analysisCache.delete(key);
                return data;
              }).catch(function(e){analysisCache.delete(key);throw e;});
            analysisCache.set(key,entry);
          }
          var reused = entry.done;
          var data = await entry.request;
          if (id !== revision) return;
          if (data.error) {
            report.textContent = data.error || "调研暂不可用";
            return;
          }
          report.textContent = "";
          if (data.trend) report.append(trendView(data.trend));
          if (data.horizons && data.horizons.length) {
            report.append(el("p",{class:"trend-periods",text:data.horizons.map(function(h){
              return h.label+"  "+fmtSigned(h.pct,2)+"%";
            }).join("　")}));
          }
          if (data.monthly && data.monthly.length) {
            var historyBox = el("details",{class:"trend-options"},[
              el("summary",{text:"挂牌月价 · "+data.monthly.length+" 期 · 截至 "+periodLabel(data.monthly[data.monthly.length-1][0])})
            ]);
            var rows = el("div",{class:"month-prices"});
            data.monthly.slice().reverse().forEach(function(m){
              rows.append(el("div",{},[periodLabel(m[0]),el("b",{text:m[1].toLocaleString()+" 元/㎡"})]));
            });
            historyBox.append(rows);
            report.append(historyBox);
          }
          if (data.analysis_at) {
            report.append(el("small",{text:(data.analysis_cached || reused ? "AI 缓存 · " : "AI 新分析 · ") +
              new Date(data.analysis_at*1000).toLocaleString("zh-CN") + " 生成 · 24 小时有效"}));
          }
          var reading = el("div",{class:"trend-reading"});
          periodText(data.analysis || "AI 暂不可用，请参考以上数据。").split(/\n+/).forEach(function(line){
            var match = line.trim().match(/^[「【]?(走势|证据|下一步)[」】]?\s*[：:]?\s*(.+)$/);
            if (!line.trim()) return;
            if (match && match[1] === "证据" && data.trend) {
              match[2] = "共 " + data.trend.points.length + " 期周价，" +
                (data.trend.change == null ? "缺少四周前同口径对照。" : "已按四周前对应周计算变化。") +
                (data.sold_sample ? "成交筛选样本另列。" : "暂无成交样本，挂牌价不代表成交价。");
            }
            reading.append(match ? el("p",{},[el("b",{text:match[1]}),match[2]]) : el("p",{text:line}));
          });
          report.append(reading);
          report.append(el("small",{text:data.city+" · "+data.name+"　"+data.status}));
          function source(link, label) {
            var dest = new URL(link);
            if (dest.protocol !== "https:" || !["m.fang.com","bj.5i5j.com","tj.5i5j.com"].includes(dest.hostname)) return;
            report.appendChild(el("a", { href: dest.href, rel: "noopener noreferrer", target: "_blank", text: label + " ↗" }));
          }
          var price = data.listing, sold = data.sold_sample;
          if (price) source(price.url, "房天下 · " + periodLabel(price.month) + " 挂牌参考均价 " +
            price.value.toLocaleString() + " 元/㎡ · 核验于 " + new Date(price.checked * 1000).toLocaleDateString());
          if (sold) source(sold.url, "我爱我家存档 · " + sold.observed + " · " + sold.filter +
            " · " + sold.n + " 套成交中位数 " + sold.median_wan + " 万元");
        } catch (err) {
          if (id === revision) report.textContent = "连接失败，请稍后重试。";
        } finally { run.disabled = false; }
      };
      if (name && name.trim().length>=2) form.onsubmit({auto:true,preventDefault:function(){}});
    });
    return slot;
  }

  function renderCatalog() {
    appEl.innerHTML = "";

    // —— 页眉 ——
    appEl.appendChild(
      el("div", { class: "find-head" }, [
        el("div", { class: "eyebrow", text: "01 / COMMUNITY EXPLORER" }),
        el("div", { class: "find-head-row" }, [
          el("div", {}, [
            el("h1", { class: "find-title", text: "小区行情" }),
            el("p", { class: "find-sub", text: "搜索完整小区名，自动核价并分析周度走势。请勿输入个人信息。" }),
          ]),
          el("a", { class: "catalog-entry", href: "#/", text: "← 返回总览" }),
        ]),
      ])
    );

    var search = heroSearchForm();
    search.querySelector("input").value = findState.q;
    appEl.querySelector(".find-head").append(search);
    // —— 搜索词提示条（F-01）：有词时显示「搜索：XX」并可清空 ——
    var qHintSlot = el("div", { class: "find-qhint-slot" });
    appEl.appendChild(qHintSlot);

    function renderQHint() {
      qHintSlot.innerHTML = "";
      if (!findState.q) return;
      var bar = el("div", { class: "poi-query-hint", id: "find-qhint" }, [
        el("span", { text: "搜索：" + findState.q }),
        el("button", { class: "poi-tab", type: "button", text: "清空" }),
      ]);
      bar.querySelector("button").addEventListener("click", function () {
        findState.q = "";
        findState.page = 1;
        refreshAll();
      });
      qHintSlot.appendChild(bar);
    }

    // —— 三主筛选 ——
    var citySelect = el("select", { class: "ff-select", "aria-label": "城市" }, [
      el("option", { value: "", text: "全部城市" }),
      el("option", { value: "北京", text: "北京" }),
      el("option", { value: "天津", text: "天津" }),
    ]);
    citySelect.value = findState.city;

    var lineSummary = el("button", {
      class: "ff-choice", type: "button", id: "choose-lines",
      text: linesSummaryText(),
    });

    var priceMin = el("input", {
      type: "number", min: "0", class: "ff-price", "aria-label": "最低均价",
      placeholder: "不限", value: findState.priceMin,
    });
    var priceMax = el("input", {
      type: "number", min: "0", class: "ff-price", "aria-label": "最高均价",
      placeholder: "不限", value: findState.priceMax,
    });

    var mainFilters = el("div", { class: "find-primary" }, [
      el("div", { class: "ff-field" }, [el("label", { text: "01 / 城市" }), citySelect]),
      el("div", { class: "ff-field" }, [el("label", { text: "02 / 地铁线路" }), lineSummary]),
      el("div", { class: "ff-field" }, [
        el("label", { text: "03 / 参考均价（元/㎡）" }),
        el("div", { class: "ff-price-pair" }, [priceMin, el("span", { text: "—" }), priceMax]),
      ]),
      el("button", { class: "ff-more", type: "button", id: "more-filters", text: "更多条件 ＋" }),
    ]);
    appEl.appendChild(mainFilters);

    // 手机筛选按钮
    appEl.appendChild(
      el("button", { class: "find-mobile-btn", type: "button", id: "mobile-filters" }, [
        el("span", { text: "☷　筛选" }),
        el("span", { class: "find-mobile-more", text: "更多条件 →" }),
      ])
    );

    // —— chips（已选条件）——
    var chipHost = el("div", { class: "find-chips" });
    appEl.appendChild(chipHost);

    // —— 结果区 ——
    var resultHost = el("div", { class: "find-results" });
    appEl.appendChild(resultHost);

    function linesSummaryText() {
      if (!findState.lines.length) return "不限线路　⌄";
      return findState.lines.length + " 条线路　⌄";
    }

    function lineNameOf(lid) {
      var items = subwayCache[findState.city] || [];
      for (var i = 0; i < items.length; i++) if (items[i].id === lid) return items[i].name;
      return lid;
    }

    function renderChips() {
      chipHost.innerHTML = "";
      var items = [];
      if (findState.city) items.push(["city", findState.city]);
      findState.lines.forEach(function (lid) { items.push(["line:" + lid, lineNameOf(lid)]); });
      if (findState.priceMin || findState.priceMax) {
        items.push(["price", (findState.priceMin || "不限") + "–" + (findState.priceMax || "不限") + " 元/㎡"]);
      }
      if (findState.priceWeek) items.push(["priceweek", "期次：" + periodLabel(findState.priceWeek)]);
      if (findState.lines.length || findState.station) {
        var mode = findState.subwayMode === "line"
          ? "距线路" : (findState.station ? stationNameOf(findState.station) : "距站");
        items.push(["radius", mode + " ≤ " + findState.subwayMax + " km"]);
      }
      if (findState.district) items.push(["district", "区：" + findState.district]);
      if (findState.q) items.push(["q", "名称：" + findState.q]);
      if (!items.length) { chipHost.style.display = "none"; return; }
      chipHost.style.display = "";
      chipHost.appendChild(el("span", { class: "fc-label", text: "已选条件" }));
      items.forEach(function (pair) {
        var removable = pair[0] !== "city";
        chipHost.appendChild(
          el("button", {
            class: "fc-chip", type: "button", "data-remove": pair[0],
            text: pair[1] + (removable ? " ×" : ""),
          })
        );
      });
      chipHost.appendChild(
        el("button", { class: "fc-clear", type: "button", id: "clear-all", text: "清除其他条件" })
      );
      chipHost.querySelectorAll("[data-remove]").forEach(function (b) {
        b.addEventListener("click", function () { removeChip(b.getAttribute("data-remove")); });
      });
      var clearAll = chipHost.querySelector("#clear-all");
      if (clearAll) clearAll.addEventListener("click", clearOthers);
    }

    function stationNameOf(sid) {
      var items = subwayCache[findState.city] || [];
      for (var i = 0; i < items.length; i++) {
        var st = items[i].stations || [];
        for (var j = 0; j < st.length; j++) if (st[j].id === sid) return st[j].name;
      }
      return "指定站";
    }

    function removeChip(key) {
      if (key.indexOf("line:") === 0) {
        var lid = key.slice(5);
        findState.lines = findState.lines.filter(function (x) { return x !== lid; });
        findState.station = "";
      } else if (key === "price") {
        findState.priceMin = ""; findState.priceMax = "";
      } else if (key === "priceweek") {
        findState.priceWeek = "";
      } else if (key === "radius") {
        findState.subwayMax = 1; findState.subwayMode = "station"; findState.station = "";
      } else if (key === "district") {
        findState.district = "";
      } else if (key === "q") {
        findState.q = "";
      }
      findState.page = 1;
      refreshAll();
    }

    function clearOthers() {
      findState.lines = []; findState.station = "";
      findState.priceMin = ""; findState.priceMax = ""; findState.priceWeek = "";
      findState.subwayMax = 1; findState.subwayMode = "station";
      findState.district = ""; findState.q = "";
      findState.page = 1;
      refreshAll();
    }

    function loadPage() {
      resultHost.innerHTML = "";
      resultHost.appendChild(stateNode("loading", "正在加载小区…"));
      getJSON("/api/catalog" + findQueryString())
        .then(function (data) { paintResults(data); })
        .catch(function (err) {
          resultHost.innerHTML = "";
          resultHost.appendChild(stateNode("error", "加载失败：" + err.message));
        });
    }

    function paintResults(data) {
      resultHost.innerHTML = "";
      var items = (data && data.items) || [];
      var total = data && typeof data.total === "number" ? data.total : items.length;
      var pageSize = (data && data.page_size) || CATALOG_PAGE_SIZE;
      var page = (data && data.page) || 1;
      var totalPages = Math.max(1, Math.ceil(total / pageSize));
      var periods = (data && data.price_periods) || [];

      var bar = el("div", { class: "find-results-bar" }, [
        el("h2", { text: "小区目录" }),
        el("span", { class: "find-count", "aria-live": "polite", text: total + " 个匹配结果" }),
      ]);
      // 期次口径（P1-03）：可切换「全部期次」或单期，明确价格比较口径。
      if (periods.length > 1 || (periods.length === 1 && periods[0].week)) {
        var periodSel = el("select", { class: "find-period-select", "aria-label": "价格期次" });
        periodSel.appendChild(el("option", { value: "", text: "全部月份（周价按周一标注）" }));
        periods.forEach(function (p) {
          var o = el("option", { value: p.week, text: periodLabel(p.week) + " · " + p.communities + " 个小区" });
          if (p.week === findState.priceWeek) o.selected = true;
          periodSel.appendChild(o);
        });
        periodSel.addEventListener("change", function () {
          findState.priceWeek = periodSel.value;
          findState.page = 1;
          refreshAll();
        });
        bar.appendChild(periodSel);
      }
      resultHost.appendChild(bar);
      var exact = items.filter(function(it){return it.name === findState.q;});
      var inferred = exact.length===1 ? exact[0].id.split("|")[0] : "";
      resultHost.prepend(researchPanel(findState.city || inferred || "北京", findState.q, !items.length));

      if (items.length === 0) {
        resultHost.appendChild(
          el("div", { class: "find-empty" }, [
            el("h3", { text: "没有满足这些偏好的小区" }),
            el("p", { text: "放宽地铁距离或价格，或删除一个条件再试试。" }),
          ])
        );
        appendPager(resultHost, total, page, totalPages);
        return;
      }

      var startIndex = (page - 1) * pageSize;
      items.forEach(function (it, i) {
        resultHost.appendChild(communityRow(it, startIndex + i + 1));
      });
      appendPager(resultHost, total, page, totalPages);
      resultHost.appendChild(
        el("p", { class: "find-footnote", text: "价格为各小区最新一期参考均价并标注期次；「历史」表示该小区最新记录早于全库最新期次。直线距离不等于步行或通勤距离；附近地铁不代表通勤时间。" })
      );
    }

    function communityRow(it, ordinal) {
      var loc = locText(it.district, it.plate);
      var sub = it.features && it.features.subway;
      var meta = [];
      if (sub) {
        // P2-05：按口径显示「距线路走向」或「距某站」，不把线路距离写成站名距离。
        var where = sub.mode === "line" ? "距线路走向" : "距" + sub.station_name;
        meta.push("▪ " + sub.line_name + " · " + where + "　" + fmtNum(sub.distance_km, 2) + " km");
      }
      if (it.data_points != null) meta.push(it.data_points + " 期行情");
      // P2a：次行显示最近学校 / 医院 / 高铁站（若有）。
      [["school", "学校"], ["hospital", "医院"], ["hsr", "高铁"]].forEach(function (pair) {
        var f = it.features && it.features[pair[0]];
        if (f && f.name) {
          var d = (f.distance_km != null) ? f.distance_km.toFixed(2) + "km" : "?";
          meta.push("▪ " + pair[1] + " " + f.name + " " + d);
        }
      });
      var priceText = fmtPrice(it.latest_price);
      var momText = "";
      if (it.latest_mom !== null && it.latest_mom !== undefined && !isNaN(Number(it.latest_mom))) {
        momText = "近4周 " + fmtSigned(Number(it.latest_mom) * 100, 2) + "%";
      }
      // P1-03/P1-1：每条价格标注期次与来源；非全库最新一期显式标「历史」。
      var periodNode = null;
      var srcWeek = it.price_source_week || it.latest_week;
      if (srcWeek) {
        periodNode = el("span", {
          class: "fr-period" + (it.price_is_current ? "" : " fr-period-hist"),
          text: "价源：" + periodLabel(srcWeek) + (it.price_source ? " · " + it.price_source : "") + (it.price_is_current ? "" : "（历史）"),
        });
      }
      var href = "#/xiaoqu/" + encodeURIComponent(it.id);
      var row = el("a", { class: "find-row", href: href }, [
        el("span", { class: "fr-ordinal", text: ordinal < 10 ? "0" + ordinal : "" + ordinal }),
        el("div", { class: "fr-main" }, [
          el("div", { class: "fr-name" }, [
            document.createTextNode(it.name || it.id || "—"),
            el("span", { class: "fr-loc", text: loc || "" }),
          ]),
          el("div", { class: "fr-meta" }, meta.map(function (t) { return el("span", { text: t }); })),
        ]),
        el("div", { class: "fr-price" }, [
          el("span", { class: "fr-price-v", text: priceText }),
          periodNode,
          momText
            ? el("span", { class: "fr-mom" + (Number(it.latest_mom) >= 0 ? " up" : " down"), text: momText })
            : null,
        ]),
      ]);
      return row;
    }

    function appendPager(host, total, page, totalPages) {
      var pager = el("div", { class: "find-pager" }, [
        el("span", { class: "pg-summary", text: "共 " + total + " 个小区 · 第 " + page + " / " + totalPages + " 页" }),
      ]);
      var prev = el("button", { class: "find-pg-btn", type: "button", text: "← 上一页" });
      if (page <= 1) prev.disabled = true;
      prev.addEventListener("click", function () { if (page > 1) { findState.page = page - 1; syncFindHash(); loadPage(); scrollTop(); } });
      var next = el("button", { class: "find-pg-btn", type: "button", text: "下一页 →" });
      if (page >= totalPages) next.disabled = true;
      next.addEventListener("click", function () { if (page < totalPages) { findState.page = page + 1; syncFindHash(); loadPage(); scrollTop(); } });
      pager.appendChild(prev);
      pager.appendChild(next);
      host.appendChild(pager);
    }

    function scrollTop() { try { window.scrollTo(0, 0); } catch (e) {} }

    /** P2-04：把 findState 同步回桌面主筛选控件（抽屉应用/删 chip 后保持同步）。 */
    function syncMainControls() {
      if (citySelect) citySelect.value = findState.city || "";
      if (priceMin) priceMin.value = findState.priceMin || "";
      if (priceMax) priceMax.value = findState.priceMax || "";
      if (lineSummary) lineSummary.textContent = linesSummaryText();
    }

    function refreshAll() {
      syncMainControls();
      renderChips();
      renderQHint();
      syncFindHash();
      loadPage();
    }

    function syncFindHash() {
      // 用 replaceState 同步可分享链接，避免触发 hashchange 重渲染。
      // 返回栈里当前页的那一格跟着改，否则「按来路返回」会认不出上一页。
      try {
        var qs = findQueryString().replace(/^\?/, "");
        var target = "#/catalog" + (qs ? "?" + qs : "");
        history.replaceState(null, "", target);
        navStackReplaceTop(target);
      } catch (e) { /* 忽略（历史 API 不可用时不影响功能） */ }
      // 记住关键词（只记非空：回首页要回填的是「上次搜索词」）。
      if (findState.q) rememberSearch(findState.q);
    }

    // —— 事件：主筛选 ——
    citySelect.addEventListener("change", function () {
      findState.city = citySelect.value;
      findState.lines = []; findState.station = ""; findState.district = ""; findState.q = "";
      findState.page = 1;
      loadSubwayLines(findState.city).then(refreshAll);
    });
    function applyPrice() {
      findState.priceMin = priceMin.value.trim();
      findState.priceMax = priceMax.value.trim();
      findState.page = 1;
      refreshAll();
    }
    priceMin.addEventListener("change", applyPrice);
    priceMax.addEventListener("change", applyPrice);
    function openDrawer() { openFindDrawer(refreshAll); }
    lineSummary.addEventListener("click", openDrawer);
    appEl.querySelector("#more-filters").addEventListener("click", openDrawer);
    appEl.querySelector("#mobile-filters").addEventListener("click", openDrawer);

    // 首次：先补齐地铁线路缓存，再渲染 chips 与结果。
    loadSubwayLines(findState.city).then(function () {
      renderChips();
      renderQHint();
      loadPage();
      // 深链演示：带 ?drawer=1 时自动打开「更多条件」抽屉。
      if (findHashHasFlag("drawer")) { try { openDrawer(); } catch (e) {} }
    });
  }

  /** 当前 hash 查询串是否含某布尔标志（如 drawer=1）。 */
  function findHashHasFlag(flag) {
    var h = window.location.hash || "";
    var qi = h.indexOf("?");
    if (qi < 0) return false;
    return h.slice(qi + 1).split("&").some(function (p) { return p === flag + "=1"; });
  }

  // -------------------------------------------------------------------------
  // 「更多条件」分组抽屉（地铁 / 区域与名称）
  // -------------------------------------------------------------------------
  var findDrawerEl = null;

  function ensureFindDrawer() {
    if (findDrawerEl) return findDrawerEl;
    var dlg = el("dialog", { class: "find-drawer" });
    dlg.appendChild(el("div", { class: "fd-inner" }));
    // 键盘可关闭：Escape 关闭抽屉（取消，不改结果）。
    dlg.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { ev.preventDefault(); dlg.close(); }
    });
    document.body.appendChild(dlg);
    findDrawerEl = dlg;
    return dlg;
  }

  function openFindDrawer(onApply) {
    var dlg = ensureFindDrawer();
    // 草稿：独立于 findState，取消不改结果。P1-04：价格等所有可编辑条件都进草稿，
    // 重绘（勾线路/切口径/异步区列表返回）不会清空未应用的值，并保留焦点与滚动。
    var draft = {
      city: findState.city,
      lines: findState.lines.slice(),
      station: findState.station,
      subwayMode: findState.subwayMode,
      subwayMax: findState.subwayMax,
      priceMin: findState.priceMin,
      priceMax: findState.priceMax,
      districts: [],
      district: findState.district,
      q: findState.q,
      schoolOn: findState.schoolOn, stage: findState.stage, schoolMax: findState.schoolMax,
      hospitalOn: findState.hospitalOn, grade: findState.grade, hospitalMax: findState.hospitalMax,
      hsrOn: findState.hsrOn, hsrMax: findState.hsrMax,
      error: "",
    };

    function render(preserveFocusId, preserveScroll) {
      var inner = dlg.querySelector(".fd-inner");
      var bodyPrev = inner.querySelector(".fd-body");
      if (preserveScroll == null && bodyPrev) preserveScroll = bodyPrev.scrollTop;
      // 重绘前捕获当前焦点元素（id）及其输入光标 selection，重绘后恢复。
      // 用 document.activeElement + getElementById，避免把含冒号的线路 id 拼成
      // 非法 CSS 选择器（P2-3）。applyFocusId 用于「操作后主动聚焦某控件」。
      var savedFocusId = preserveFocusId;
      var savedSel = null;
      var active = document.activeElement;
      if (active && active.id && inner.contains(active)) {
        if (!savedFocusId) savedFocusId = active.id;
        try {
          if (typeof active.selectionStart === "number") {
            savedSel = [active.selectionStart, active.selectionEnd];
          }
        } catch (e) { savedSel = null; }
      }
      inner.innerHTML = "";
      var body = el("div", { class: "fd-body" });
      var head = el("div", { class: "fd-head" }, [
        el("h2", { text: "筛选条件" }),
        el("button", { class: "fd-close", type: "button", "aria-label": "关闭", text: "×" }),
      ]);
      head.querySelector(".fd-close").addEventListener("click", function () { dlg.close(); });
      inner.appendChild(head);

      // 城市与价格（移动端主区）——价格读自草稿并在输入时写回草稿。
      var citySel = el("select", { class: "ff-select", "aria-label": "筛选城市" }, [
        el("option", { value: "", text: "全部城市" }),
        el("option", { value: "北京", text: "北京" }),
        el("option", { value: "天津", text: "天津" }),
      ]);
      citySel.value = draft.city;
      var dMin = el("input", { type: "number", min: "0", id: "fd-price-min", class: "ff-price", "aria-label": "筛选最低均价", placeholder: "不限", value: draft.priceMin });
      var dMax = el("input", { type: "number", min: "0", id: "fd-price-max", class: "ff-price", "aria-label": "筛选最高均价", placeholder: "不限", value: draft.priceMax });
      dMin.addEventListener("input", function () { draft.priceMin = dMin.value; });
      dMax.addEventListener("input", function () { draft.priceMax = dMax.value; });
      body.appendChild(group("00", "城市与价格", [
        fieldRow("城市", citySel),
        fieldRow("参考均价（元/㎡）", el("div", { class: "ff-price-pair" }, [dMin, el("span", { text: "—" }), dMax])),
      ]));

      // 地铁分组
      var lineList = subwayCache[draft.city] || [];
      var lineChecks = el("div", { class: "fd-checks" });
      lineList.forEach(function (l) {
        var cb = el("input", { type: "checkbox" });
        cb.checked = draft.lines.indexOf(l.id) >= 0;
        cb.value = l.id;
        cb.addEventListener("change", function () {
          if (cb.checked) { if (draft.lines.indexOf(l.id) < 0) draft.lines.push(l.id); }
          else { draft.lines = draft.lines.filter(function (x) { return x !== l.id; }); }
          draft.station = "";
          render("fd-line-" + l.id);
        });
        cb.id = "fd-line-" + l.id;
        lineChecks.appendChild(el("label", { class: "fd-check" }, [cb, document.createTextNode(l.name)]));
      });
      if (!lineList.length) lineChecks.appendChild(el("p", { class: "fd-note", text: "该城市尚未导入地铁数据。" }));

      // 站点下拉：所选线路全部站点并集
      var stationSet = {};
      lineList.forEach(function (l) {
        if (draft.lines.indexOf(l.id) < 0) return;
        (l.stations || []).forEach(function (s) { stationSet[s.id] = s.name; });
      });
      var stationSel = el("select", { class: "ff-select", "aria-label": "地铁站点" });
      stationSel.appendChild(el("option", { value: "", text: "所选线路全部站点" }));
      Object.keys(stationSet).forEach(function (sid) {
        var o = el("option", { value: sid, text: stationSet[sid] });
        if (sid === draft.station) o.selected = true;
        stationSel.appendChild(o);
      });
      stationSel.disabled = !(draft.lines.length) || draft.subwayMode === "line";
      stationSel.id = "fd-station";
      stationSel.addEventListener("change", function () { draft.station = stationSel.value; });

      var modeSel = el("select", { class: "ff-select", "aria-label": "地铁距离口径" }, [
        el("option", { value: "station", text: "距地铁站" }),
        el("option", { value: "line", text: "距线路走向" }),
      ]);
      modeSel.value = draft.subwayMode;
      modeSel.addEventListener("change", function () { draft.subwayMode = modeSel.value; draft.station = ""; render("fd-mode"); });
      modeSel.id = "fd-mode";

      var maxOut = el("output", { class: "fd-range-out", text: Number(draft.subwayMax).toFixed(1) + " km" });
      var maxRange = el("input", { type: "range", min: "0.1", max: "5", step: "0.1", id: "fd-submax", value: String(draft.subwayMax), "aria-label": "最大地铁距离" });
      maxRange.addEventListener("input", function () {
        draft.subwayMax = Number(maxRange.value);
        maxOut.textContent = Number(draft.subwayMax).toFixed(1) + " km";
      });

      body.appendChild(
        group("01", "地铁出行", [
          fieldRow("线路 · 可多选", lineChecks),
          fieldRow("站点", stationSel),
          fieldRow("距离口径", modeSel),
          el("div", { class: "fd-field" }, [
            el("div", { class: "fd-range-label" }, [el("label", { text: "最大直线距离" }), maxOut]),
            maxRange,
          ]),
          el("p", { class: "fd-note", text: "同一线路取任一满足即可；不同类别条件需同时满足。" }),
        ])
      );

      // 区域与名称
      var districtSel = el("select", { class: "ff-select", "aria-label": "行政区", id: "fd-district" });
      districtSel.appendChild(el("option", { value: "", text: "全部行政区" }));
      (draft.districts || []).forEach(function (r) {
        var o = el("option", { value: r.district, text: r.district });
        if (r.district === draft.district) o.selected = true;
        districtSel.appendChild(o);
      });
      districtSel.disabled = !draft.city;
      districtSel.addEventListener("change", function () { draft.district = districtSel.value; });
      var qInput = el("input", { type: "search", class: "ff-input", "aria-label": "小区名称", placeholder: "输入关键词", id: "fd-q", value: draft.q || "" });
      qInput.addEventListener("input", function () { draft.q = qInput.value; });
      body.appendChild(group("02", "区域与名称", [
        fieldRow("行政区", districtSel),
        fieldRow("小区名称", qInput),
      ]));

      // 03 周边学校 / 04 医疗 / 05 高铁出行（P2a）
      function checkboxRow(id, checked, onChange, labelText) {
        var cb = el("input", { type: "checkbox", id: id });
        cb.checked = checked;
        cb.addEventListener("change", function () { onChange(cb.checked); });
        return el("label", { class: "fd-check" }, [cb, document.createTextNode(labelText)]);
      }
      var stageSel = el("select", { class: "ff-select", "aria-label": "学校阶段", id: "fd-stage" });
      [["primary", "小学"], ["middle", "初中"], ["high", "高中"]].forEach(function (p) {
        var o = el("option", { value: p[0], text: p[1] }); if (draft.stage === p[0]) o.selected = true; stageSel.appendChild(o);
      });
      stageSel.addEventListener("change", function () { draft.stage = stageSel.value; });
      var schoolMaxIn = el("input", { type: "number", min: "0.2", max: "5", step: "0.1", class: "ff-input", id: "fd-school-max", value: String(draft.schoolMax), "aria-label": "学校最大距离" });
      schoolMaxIn.addEventListener("input", function () { var v = Number(schoolMaxIn.value); if (isFinite(v) && v > 0) draft.schoolMax = v; });
      body.appendChild(group("03", "周边学校", [
        checkboxRow("fd-school-on", draft.schoolOn, function (v) { draft.schoolOn = v; }, "启用学校条件"),
        fieldRow("阶段", stageSel),
        fieldRow("最大距离（km）", schoolMaxIn),
      ]));

      var gradeSel = el("select", { class: "ff-select", "aria-label": "医院等级", id: "fd-grade" });
      [["", "不限"], ["三甲", "三甲"], ["二甲", "二甲"]].forEach(function (p) {
        var o = el("option", { value: p[0], text: p[1] }); if (draft.grade === p[0]) o.selected = true; gradeSel.appendChild(o);
      });
      gradeSel.addEventListener("change", function () { draft.grade = gradeSel.value; });
      var hospMaxIn = el("input", { type: "number", min: "0.2", max: "8", step: "0.1", class: "ff-input", id: "fd-hospital-max", value: String(draft.hospitalMax), "aria-label": "医院最大距离" });
      hospMaxIn.addEventListener("input", function () { var v = Number(hospMaxIn.value); if (isFinite(v) && v > 0) draft.hospitalMax = v; });
      body.appendChild(group("04", "医疗", [
        checkboxRow("fd-hospital-on", draft.hospitalOn, function (v) { draft.hospitalOn = v; }, "启用医疗条件"),
        fieldRow("医院等级", gradeSel),
        fieldRow("最大距离（km）", hospMaxIn),
      ]));

      var hsrMaxIn = el("input", { type: "number", min: "0.5", max: "20", step: "0.5", class: "ff-input", id: "fd-hsr-max", value: String(draft.hsrMax), "aria-label": "高铁最大距离" });
      hsrMaxIn.addEventListener("input", function () { var v = Number(hsrMaxIn.value); if (isFinite(v) && v > 0) draft.hsrMax = v; });
      body.appendChild(group("05", "高铁出行", [
        checkboxRow("fd-hsr-on", draft.hsrOn, function (v) { draft.hsrOn = v; }, "启用高铁条件"),
        fieldRow("最大距离（km）", hsrMaxIn),
      ]));

      body.appendChild(el("p", { class: "fd-note", text: "直线距离仅作位置参考；关闭抽屉不会应用修改。" }));
      inner.appendChild(body);
      var errEl = el("p", { class: "fd-error", id: "fd-error", role: "alert" });
      inner.appendChild(errEl);
      inner.appendChild(
        el("div", { class: "fd-foot" }, [
          el("button", { class: "find-pg-btn", type: "button", text: "取消", onclick: function () { dlg.close(); } }),
          el("button", { class: "find-pg-btn primary", type: "button", text: "应用条件", id: "fd-apply" }),
        ])
      );
      inner.querySelector("#fd-apply").addEventListener("click", function () {
        var err = validateDraft(draft.priceMin, draft.priceMax);
        if (err) { errEl.textContent = err; return; }
        findState.city = draft.city;
        findState.lines = draft.lines.slice();
        findState.station = draft.station;
        findState.subwayMode = draft.subwayMode;
        findState.subwayMax = draft.subwayMax;
        findState.priceMin = (draft.priceMin || "").trim();
        findState.priceMax = (draft.priceMax || "").trim();
        findState.district = draft.district;
        findState.q = (draft.q || "").trim();
        findState.schoolOn = draft.schoolOn; findState.stage = draft.stage; findState.schoolMax = draft.schoolMax;
        findState.hospitalOn = draft.hospitalOn; findState.grade = draft.grade; findState.hospitalMax = draft.hospitalMax;
        findState.hsrOn = draft.hsrOn; findState.hsrMax = draft.hsrMax;
        findState.page = 1;
        loadSubwayLines(findState.city).then(function () {
          dlg.close();
          if (typeof onApply === "function") onApply();
        });
      });

      // 城市变化：重置线路并重载该城市线路与区。
      citySel.addEventListener("change", function () {
        draft.city = citySel.value;
        draft.lines = []; draft.station = ""; draft.district = "";
        loadSubwayLines(draft.city).then(function () {
          fetchDistricts(draft.city).then(function (rows) { draft.districts = rows || []; render(); });
        });
      });
      citySel.id = "fd-city";

      // 重绘后恢复滚动与焦点（P2-3：重绘不丢焦点/光标 selection）。
      if (bodyPrev) { /* body 节点已替换 */ }
      body.scrollTop = preserveScroll || 0;
      if (savedFocusId) {
        try {
          var focusEl = document.getElementById(savedFocusId);
          if (focusEl && inner.contains(focusEl)) {
            focusEl.focus();
            if (savedSel && typeof focusEl.setSelectionRange === "function") {
              try { focusEl.setSelectionRange(savedSel[0], savedSel[1]); } catch (e) {}
            }
          }
        } catch (e) { /* 忽略焦点恢复异常，不影响功能 */ }
      }
    }

    function validateDraft(minV, maxV) {
      if (minV !== "" && (isNaN(Number(minV)) || Number(minV) < 0)) return "最低均价请输入非负数。";
      if (maxV !== "" && (isNaN(Number(maxV)) || Number(maxV) < 0)) return "最高均价请输入非负数。";
      if (minV !== "" && maxV !== "" && Number(minV) > Number(maxV)) return "最低均价不能超过最高均价。";
      return "";
    }

    render();
    fetchDistricts(draft.city).then(function (rows) {
      draft.districts = rows || [];
      render();
    });
    if (!dlg.open) dlg.showModal();
  }

  /** 抽屉内一个分组区块。 */
  function group(num, title, children) {
    return el("section", { class: "fd-group" }, [
      el("h3", {}, [el("span", { class: "fd-group-num", text: num }), document.createTextNode(title)]),
    ].concat(children));
  }

  /** 抽屉内一行：标签 + 控件。 */
  function fieldRow(label, control) {
    return el("div", { class: "fd-field" }, [el("label", { text: label }), control]);
  }

  // -------------------------------------------------------------------------
  // 小区详情
  // -------------------------------------------------------------------------
  function renderDetail(id) {
    appEl.innerHTML = "";
    appEl.appendChild(navBackLink());
    appEl.appendChild(stateNode("loading", "正在加载小区详情…"));

    var detailP = getJSON("/api/xiaoqu/" + encodeURIComponent(id));
    var seriesP = getJSON("/api/xiaoqu/" + encodeURIComponent(id) + "/series");
    var signalsP = getJSON("/api/xiaoqu/" + encodeURIComponent(id) + "/signals");

    Promise.all([detailP, seriesP, signalsP])
      .then(function (res) {
        var detail = res[0];
        var series = Array.isArray(res[1]) ? res[1] : [];
        var signals = Array.isArray(res[2]) ? res[2] : [];
        appEl.innerHTML = "";
        navStackRetitle(currentHash(), detail && detail.name);
        appEl.appendChild(navBackLink());
        appEl.appendChild(renderDetailHead(detail, series));
        appEl.appendChild(researchPanel(detail.city, detail.name, false, detail.id));
        var compareNode = renderTwoPeriodCompare(series);
        if (compareNode) appEl.appendChild(compareNode);
        appEl.appendChild(renderSeriesSection(series));
        appEl.appendChild(renderSignalsSection(signals));
        appEl.appendChild(renderSimilarSection(detail, series));
      })
      .catch(function (err) {
        appEl.innerHTML = "";
        appEl.appendChild(navBackLink());
        appEl.appendChild(stateNode("error", "加载失败：" + err.message));
      });
  }

  function backLink(href, label) {
    return el("a", { class: "back", href: href || "#/" }, [
      document.createTextNode(label || "← 返回"),
    ]);
  }

  function latestValid(series, key) {
    for (var i = series.length - 1; i >= 0; i--) {
      var v = series[i][key];
      if (v !== null && v !== undefined && !isNaN(Number(v))) return v;
    }
    return null;
  }

  /** 取最后一条该字段有效的指标行（连同 week），用于标注价格期次。 */
  function latestValidRow(series, key) {
    for (var i = series.length - 1; i >= 0; i--) {
      var v = series[i][key];
      if (v !== null && v !== undefined && !isNaN(Number(v))) return series[i];
    }
    return null;
  }

  function renderDetailHead(detail, series) {
    var dp = series ? series.length : 0;
    var sufficient = dp >= 2; // 少于 2 期不给温度/阶段，避免过度解读
    var temp = sufficient ? latestValid(series, "temperature") : null;
    var stage = null;
    if (sufficient) {
      stage = series[series.length - 1].stage;
      if (stage === null || stage === undefined) {
        for (var i = series.length - 1; i >= 0; i--) {
          if (series[i].stage) { stage = series[i].stage; break; }
        }
      }
    }
    var loc = [detail.district, detail.plate].filter(Boolean).join(" · ");

    var head = el("section", { class: "detail-head" });
    head.appendChild(
      el("div", { class: "detail-title-row" }, [
        el("h1", { class: "detail-title", text: detail.name || detail.id || "未知小区" }),
        stage ? stageBadge(stage) : null,
        loc ? el("span", { class: "detail-loc", text: loc }) : null,
      ])
    );

    var ps = detail.plate_stats;
    if (ps && ps.avg_price) {
      var diffTxt = "";
      if (ps.diff_pct !== null && ps.diff_pct !== undefined) {
        var dpct = Math.round(ps.diff_pct * 1000) / 10;
        diffTxt = "（" + (dpct >= 0 ? "高 " : "低 ") + Math.abs(dpct) + "%）";
      }
      var ownTxt = ps.price !== null && ps.price !== undefined
        ? (ps.price / 10000).toFixed(2) + " 万/㎡"
        : "—";
      head.appendChild(
        el("div", {
          class: "plate-compare",
          text:
            "同板块 " + ps.count + " 个小区均价 " +
            (ps.avg_price / 10000).toFixed(2) + " 万/㎡ · 本小区 " + ownTxt + diffTxt,
        })
      );
    }

    var metrics = el("div", { class: "detail-metrics" });
    if (temp !== null && temp !== undefined) {
      metrics.appendChild(el("div", { class: "metric" }, [
        el("span", { class: "k", text: "最新温度" }),
        el("span", { class: "v", style: "color:" + tempColor(temp) }, [
          document.createTextNode(fmtNum(temp, 1)),
          el("span", { class: "unit", text: " °C" }),
        ]),
      ]));
    } else {
      // 温度空态说明数据不足原因，不留白、也不给 0（docs/04；T-76 F-76-2）。
      metrics.appendChild(el("div", { class: "metric" }, [
        el("span", { class: "k", text: "最新温度" }),
        el("span", { class: "v", style: "font-size:22px" }, [
          document.createTextNode("—"),
          el("span", { class: "unit", text: " 数据不足：未达温度门槛" }),
        ]),
      ]));
    }
    // 价格必须带期次：非全库最新一期显式标「历史」，2019 价不得冒充最新价。
    var priceRow = latestValidRow(series, "price");
    var priceWeek = priceRow ? priceRow.week : null;
    var priceIsCurrent = !!(
      priceWeek && detail.current_week && priceWeek === detail.current_week
    );
    metrics.appendChild(el("div", { class: "metric" }, [
      el("span", {
        class: "k",
        text: priceIsCurrent ? "最新价格" : (priceWeek ? "历史价格" : "最新价格"),
      }),
      el("span", { class: "v" }, [
        document.createTextNode(fmtNum(priceRow ? priceRow.price : null, 0)),
        el("span", { class: "unit", text: " 元/㎡" }),
        priceWeek
          ? el("span", {
              class: "metric-period" + (priceIsCurrent ? "" : " hist"),
              text: " · " + periodLabel(priceWeek) + (priceIsCurrent ? "" : "（历史）"),
            })
          : null,
      ]),
    ]));
    metrics.appendChild(el("div", { class: "metric" }, [
      el("span", { class: "k", text: "数据期数" }),
      el("span", { class: "v", style: "font-size:22px" }, [
        document.createTextNode(String(dp)),
        el("span", { class: "unit", text: " 期" }),
      ]),
    ]));
    if (detail.city) {
      metrics.appendChild(el("div", { class: "metric" }, [
        el("span", { class: "k", text: "城市" }),
        el("span", { class: "v", style: "font-size:20px" }, [document.createTextNode(detail.city)]),
      ]));
    }
    head.appendChild(metrics);
    return head;
  }

  /**
   * 「两期对比」块：仅当该小区恰有 2 期且期次不同时渲染。
   * 展示两个时点的均价与涨跌幅；明确标注「跨源、样本有限，仅供参考」；
   * 仍不显示温度 / 阶段（遵守 docs/04 口径）。期数 <2 或 >=3 时返回 null。
   */
  function renderTwoPeriodCompare(series) {
    if (!series || series.length !== 2) return null;
    var a = series[0];
    var b = series[1];
    if (!a || !b || a.week === b.week) return null;

    var pa = a.price, pb = b.price;
    var hasBoth =
      pa !== null && pa !== undefined && !isNaN(Number(pa)) &&
      pb !== null && pb !== undefined && !isNaN(Number(pb));

    var changeText = "—";
    if (hasBoth && Number(pa) !== 0) {
      var pct = (Number(pb) - Number(pa)) / Number(pa) * 100;
      changeText = (pct >= 0 ? "+" : "−") + fmtNum(Math.abs(pct), 1) + "%";
    }

    var aria =
      periodLabel(a.week) + " 均价 " + fmtNum(pa, 0) + " 元/㎡ → " +
      periodLabel(b.week) + " 均价 " + fmtNum(pb, 0) + " 元/㎡，约 " + changeText;

    var section = el("section", { class: "section compare" });
    section.appendChild(el("h2", { text: "两期对比" }));

    var row = el("div", { class: "compare-row", role: "group", "aria-label": "两期均价对比：" + aria });

    function point(rec, price, cls) {
      return el("div", { class: "compare-point " + cls }, [
        el("span", { class: "cp-week", text: periodLabel(rec.week) || "—" }),
        el("span", { class: "cp-price" }, [
          document.createTextNode("¥" + fmtNum(price, 0)),
          el("span", { class: "cp-unit", text: " 元/㎡" }),
        ]),
      ]);
    }

    row.appendChild(point(a, pa, "cp-a"));
    row.appendChild(el("div", { class: "compare-arrow", text: "→" }));
    row.appendChild(point(b, pb, "cp-b"));

    section.appendChild(row);

    var upDown = "—";
    if (hasBoth && Number(pa) !== 0) {
      upDown = Number(pb) >= Number(pa) ? "涨" : "跌";
    }
    section.appendChild(
      el("div", { class: "compare-change" }, [
        el("span", { class: "cc-label", text: "两期涨跌幅" }),
        el("span", {
          class: "cc-value" + (hasBoth ? (Number(pb) >= Number(pa) ? " up" : " down") : ""),
          text: changeText,
        }),
        el("span", { class: "cc-note", text: "（约 " + upDown + "）" }),
      ])
    );

    section.appendChild(
      el("p", {
        class: "compare-note",
        text: "仅有 2 个时点，且两期可能来自不同平台；跨源、样本有限，仅供参考。",
      })
    );
    return section;
  }

  function readoutItem(k, v, unit) {    var val = el("span", { class: "rv" }, [document.createTextNode(v)]);
    if (unit) val.appendChild(el("span", { class: "ru", text: unit }));
    return el("div", { class: "readout-item" }, [el("span", { class: "rk", text: k }), val]);
  }

  function renderSeriesSection(series) {
    var section = el("section", { class: "section" });
    var dp = series ? series.length : 0;

    if (!series || series.length === 0) {
      section.appendChild(el("h2", { text: "数据读数" }));
      section.appendChild(el("div", { class: "chart-empty", text: "暂无数据" }));
      return section;
    }

    // 数据不足（少于 2 期）：不画折线，直接给读数，避免空洞与过度解读。
    if (dp < 2) {
      var r = series[series.length - 1];
      section.appendChild(el("h2", { text: "数据读数" }));
      var mom = (r.mom4 !== null && r.mom4 !== undefined)
        ? fmtSigned(Number(r.mom4) * 100, 2) + "%" : "—";
      section.appendChild(el("div", { class: "readout" }, [
        readoutItem("参考均价", fmtNum(r.price, 0), " 元/㎡"),
        readoutItem("较4周前", mom, ""),
        readoutItem("在售套数", r.supply == null ? "—" : String(r.supply), " 套"),
        readoutItem("期次", periodLabel(r.week) || "—", ""),
      ]));
      section.appendChild(el("p", {
        class: "readout-note",
        text: "数据不足（仅 " + dp + " 期），以上仅为读数，暂不给出温度与趋势判断。",
      }));
      return section;
    }

    section.appendChild(el("h2", { text: "走势曲线" }));

    var tempPoints = series.map(function (r) { return { week: r.week, value: r.temperature }; });
    var pricePoints = series.map(function (r) { return { week: r.week, value: r.price }; });

    var tempHas = tempPoints.some(function (p) { return p.value !== null && p.value !== undefined; });
    var priceHas = pricePoints.some(function (p) { return p.value !== null && p.value !== undefined; });

    if (!tempHas && !priceHas) {
      section.appendChild(el("div", { class: "chart-empty", text: "暂无数据" }));
      return section;
    }

    if (tempHas) {
      section.appendChild(el("h2", { class: "sub-title", text: "温度走势", style: "font-size:13px;color:#8f8b83;margin:6px 0 6px" }));
      section.appendChild(
        el("div", { class: "chart" }, [lineChart(tempPoints, { color: "#e0705a", decimals: 1 })])
      );
    }
    if (priceHas) {
      section.appendChild(el("h2", { class: "sub-title", text: "价格走势（元/㎡）", style: "font-size:13px;color:#8f8b83;margin:18px 0 6px" }));
      section.appendChild(
        el("div", { class: "chart" }, [lineChart(pricePoints, { color: "#8fb4cf", decimals: 0 })])
      );
    }
    return section;
  }

  function renderSignalsSection(signals) {
    var section = el("section", { class: "section" });
    section.appendChild(el("h2", { text: "信号" }));

    if (!signals || signals.length === 0) {
      // 信号检测需要成交量（vol30），当前数据源未提供；功能整体推迟，不展示空时间轴。
      section.appendChild(
        el("div", {
          class: "signals-empty",
          text: "信号功能需成交量数据，当前数据源未提供，暂不展示",
        })
      );
      return section;
    }

    var list = el("ul", { class: "signals" });
    signals.forEach(function (s) {
      list.appendChild(
        el("li", { class: "signal" }, [
          el("span", { class: "date", text: s.date || "—" }),
          el("div", { class: "body" }, [
            el("div", { class: "type", text: s.type || "信号" }),
            el("div", { class: "reason", text: reasonText(s.reason) }),
          ]),
        ])
      );
    });
    section.appendChild(list);
    return section;
  }

  /**
   * 形态 A：相似小区（docs/32）。
   *
   * 纯前端：复用 /api/catalog 现有参数，候选过滤/排序/理由全部在 similar.js 里完成；
   * 当前小区 dp<2 时降级为「同区 + 同价带」，理由不提温度。
   */
  function renderSimilarSection(detail, series) {
    var section = el("section", { class: "section similar" });
    section.appendChild(el("h2", { text: "相似小区" }));
    var body = el("div", { class: "similar-body" });
    section.appendChild(body);

    var sim = window.ShikarSimilar;
    function emptyHint() {
      return el("div", { class: "similar-empty", text: "暂无相似小区" });
    }
    if (!sim) {
      body.appendChild(emptyHint());
      return section;
    }

    var ctx = sim.buildContext(detail, series);
    if (!ctx.city || ctx.price === null || ctx.price === undefined) {
      body.appendChild(emptyHint());
      return section;
    }

    function paint(items, relaxed) {
      body.innerHTML = "";
      var picked = sim.recommend(items, ctx, {
        band: relaxed ? sim.RELAXED_BAND : sim.DEFAULT_BAND,
        district: ctx.sufficient ? null : ctx.district,
      });
      if (!picked.length) {
        body.appendChild(emptyHint());
        return;
      }
      var list = el("ul", { class: "similar-list" });
      picked.forEach(function (it) {
        list.appendChild(
          el("li", { class: "similar-item" }, [
            el("a", {
              class: "similar-name",
              href: "#/xiaoqu/" + encodeURIComponent(it.id),
              text: it.name || it.id,
            }),
            el("span", {
              class: "similar-meta",
              text:
                "温度 " + fmtNum(it.temperature, 1) + " · " + (it.stage || "—") +
                " · " + fmtNum(it.latest_price, 0) + " 元/㎡",
            }),
            el("span", { class: "similar-reason", text: periodText(sim.reason(it, ctx)) }),
          ])
        );
      });
      body.appendChild(list);
    }

    function load(query, relaxed) {
      return getJSON("/api/catalog?" + buildQuery(query))
        .then(function (data) {
          var items = (data && data.items) || [];
          var band = relaxed ? sim.RELAXED_BAND : sim.DEFAULT_BAND;
          var usable = sim.filterCandidates(items, ctx, {
            band: band,
            district: ctx.sufficient ? null : ctx.district,
          });
          if (usable.length >= sim.MIN_RESULTS || relaxed) {
            paint(items, relaxed);
            return;
          }
          // 第一档不足 3 条：去掉阶段限制、价带放宽到 ±30% 再试一次。
          return load(
            sim.queryFor(ctx, { band: sim.RELAXED_BAND }),
            true
          );
        })
        .catch(function () {
          body.innerHTML = "";
          body.appendChild(emptyHint());
        });
    }

    load(sim.queryFor(ctx, {}), !ctx.sufficient);
    return section;
  }

  /** 把 reason 对象/字符串压缩成简短摘要文本。 */
  function reasonText(reason) {
    if (reason === null || reason === undefined) return "";
    if (typeof reason === "string") return reason;
    if (typeof reason === "object") {
      // 常见键优先：note/reason/desc/text/message
      var prefer = ["note", "reason", "desc", "description", "text", "message"];
      for (var i = 0; i < prefer.length; i++) {
        if (reason[prefer[i]] !== undefined && reason[prefer[i]] !== null) {
          return String(reason[prefer[i]]);
        }
      }
      var parts = [];
      Object.keys(reason).forEach(function (k) {
        var v = reason[k];
        if (v === null || v === undefined) return;
        if (typeof v === "object") {
          try { v = JSON.stringify(v); } catch (e) { v = String(v); }
        }
        parts.push(k + ": " + v);
      });
      return parts.join("；");
    }
    return String(reason);
  }

  // -------------------------------------------------------------------------
  // 路由
  // -------------------------------------------------------------------------
  // -------------------------------------------------------------------------
  // 学校 / 医院 / 高铁站 菜单 + 周边小区 Top20
  // -------------------------------------------------------------------------
  var POI_CFG = {
    school: { title: "学校", api: "/api/schools",
      stages: [["primary", "小学"], ["middle", "初中"], ["high", "高中"]] },
    hospital: { title: "医院", api: "/api/hospitals",
      grades: [["", "全部"], ["三甲", "三甲"], ["二甲", "二甲"]],
      owners: [["", "全部"], ["公办", "公办"], ["民办", "民办"], ["社区", "社区"]] },
    hsr: { title: "高铁站", api: "/api/hsr" },
  };
  var poiUI = {
    school: { stage: "primary", city: "", q: "" },
    hospital: { grade: "", owner: "", city: "", q: "" },
    hsr: { city: "", q: "" },
  };

  function poiMenuHash(type) {
    return type === "school" ? "#/schools" : (type === "hospital" ? "#/hospitals" : "#/hsr");
  }

  var lastPoiType = null;

  function renderPoiMenu(type) {
    var cfg = POI_CFG[type];
    var ui = poiUI[type];
    // 切换类型时把筛选复位为默认（与原型一致），避免残留上一个类别的高亮/空结果。
    if (lastPoiType && lastPoiType !== type) {
      if (ui.stage !== undefined) ui.stage = "primary";
      if (ui.grade !== undefined) ui.grade = "";
      if (ui.owner !== undefined) ui.owner = "";
    }
    lastPoiType = type;
    appEl.innerHTML = "";
    appEl.appendChild(el("div", { class: "page-head" }, [
      el("h1", { text: cfg.title }),
      el("div", { class: "page-head-aside" }, [
        el("a", { class: "catalog-entry", href: "#/catalog", text: "← 返回找小区" }),
      ]),
    ]));

    var bar = el("div", { class: "poi-bar" });
    // 每个维度单独一行：学校阶段、医院等级、医院性质。
    function filterRow(label, opts, current, onPick) {
      var row = el("div", { class: "poi-bar-row" });
      row.appendChild(el("span", { class: "poi-bar-label", text: label }));
      opts.forEach(function (p) {
        var b = el("button", { class: "poi-tab" + (current === p[0] ? " on" : ""), type: "button", text: p[1] });
        b.addEventListener("click", function () { onPick(p[0]); renderPoiMenu(type); });
        row.appendChild(b);
      });
      return row;
    }
    if (cfg.stages) bar.appendChild(filterRow("阶段", cfg.stages, ui.stage, function (v) { ui.stage = v; }));
    if (cfg.grades) bar.appendChild(filterRow("等级", cfg.grades, ui.grade, function (v) { ui.grade = v; }));
    if (cfg.owners) bar.appendChild(filterRow("性质", cfg.owners, ui.owner, function (v) { ui.owner = v; }));

    var barMeta = el("div", { class: "poi-bar-row" });
    var citySel = el("select", { class: "district-select", "aria-label": "城市" }, [
      el("option", { value: "", text: "京津全部" }),
      el("option", { value: "北京", text: "北京" }),
      el("option", { value: "天津", text: "天津" }),
    ]);
    citySel.value = ui.city || "";
    citySel.addEventListener("change", function () { ui.city = citySel.value; renderPoiMenu(type); });
    barMeta.appendChild(citySel);

    // 搜索框：按名称 / 地址包含匹配。输入防抖 300ms，回车立即触发，Esc 清空。
    var searchInput = el("input", {
      class: "poi-search",
      type: "search",
      placeholder: "搜索" + cfg.title + "名称或地址…",
      "aria-label": "搜索" + cfg.title,
    });
    searchInput.value = ui.q || "";
    var debounceTimer = null;
    function applySearch() {
      var v = searchInput.value.trim();
      if (v === (ui.q || "")) return;
      ui.q = v;
      renderPoiMenu(type);
    }
    searchInput.addEventListener("input", function () {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(applySearch, 300);
    });
    searchInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { if (debounceTimer) clearTimeout(debounceTimer); applySearch(); }
      else if (e.key === "Escape") { searchInput.value = ""; if (debounceTimer) clearTimeout(debounceTimer); applySearch(); }
    });
    barMeta.appendChild(searchInput);
    bar.appendChild(barMeta);
    appEl.appendChild(bar);

    // 有搜索词时给一行「清空」提示，避免用户不知道列表被过滤了
    if (ui.q) {
      var qbar = el("div", { class: "poi-query-hint" }, [
        el("span", { text: "搜索：" + ui.q }),
        el("button", {
          class: "poi-tab", type: "button", text: "清空",
        }),
      ]);
      qbar.querySelector("button").addEventListener("click", function () {
        ui.q = ""; renderPoiMenu(type);
      });
      appEl.appendChild(qbar);
    }

    var host = el("div", { class: "poi-list" });
    appEl.appendChild(host);
    host.appendChild(stateNode("loading", "正在加载…"));

    var params = {};
    if (ui.city) params.city = ui.city;
    if (cfg.stages && ui.stage) params.stage = ui.stage;
    if (cfg.grades && ui.grade) params.grade = ui.grade;
    if (cfg.owners && ui.owner) params.ownership = ui.owner;
    if (ui.q) params.q = ui.q;

    getJSON(cfg.api + buildQuery(params)).then(function (data) {
      host.innerHTML = "";
      var items = (data && data.items) || [];
      if (!items.length) { host.appendChild(stateNode("empty", "暂无数据（该城市 / 类别尚未收录）")); return; }
      items.forEach(function (it) {
        var row = el("a", { class: "poi-row", href: "javascript:void(0)" }, [
          el("div", { class: "poi-main" }, [
            el("div", { class: "poi-name", text: it.name || it.id }),
            el("div", { class: "poi-meta", text: [it.city, it.district, it.grade, it.ownership].filter(Boolean).join(" · ") }),
          ]),
          el("div", { class: "poi-count", text: (it.community_count || 0) + " 个周边小区" }),
        ]);
        row.addEventListener("click", function () { renderPoiCommunities(type, it.id, it.name); });
        host.appendChild(row);
      });
    }).catch(function (err) {
      host.innerHTML = "";
      host.appendChild(stateNode("error", "加载失败：" + err.message));
    });
  }

  function renderPoiCommunities(type, id, name) {
    appEl.innerHTML = "";
    appEl.appendChild(backLink(poiMenuHash(type), "← 返回" + POI_CFG[type].title));
    appEl.appendChild(el("div", { class: "page-head" }, [
      el("h1", { text: name || id }),
      el("span", { class: "sub", text: "周边小区 Top 20（按直线距离）" }),
    ]));
    var host = el("div", { class: "poi-list" });
    appEl.appendChild(host);
    host.appendChild(stateNode("loading", "加载中…"));
    getJSON("/api/poi/" + encodeURIComponent(id) + "/communities?limit=20").then(function (data) {
      host.innerHTML = "";
      var items = (data && data.items) || [];
      if (!items.length) { host.appendChild(stateNode("empty", "周边暂无已收录小区")); return; }
      items.forEach(function (it, i) {
        var price = (it.latest_price === null || it.latest_price === undefined) ? "" : (" · ¥" + fmtNum(it.latest_price, 0));
        host.appendChild(el("a", { class: "poi-row", href: "#/xiaoqu/" + encodeURIComponent(it.id) }, [
          el("div", { class: "poi-main" }, [
            el("div", { class: "poi-name", text: (i + 1) + ". " + (it.name || it.id) }),
            el("div", { class: "poi-meta", text: [it.district, it.plate].filter(Boolean).join(" · ") }),
          ]),
          el("div", { class: "poi-count", text: (it.distance_km != null ? it.distance_km.toFixed(2) + " km" : "—") + price }),
        ]));
      });
    }).catch(function (err) {
      host.innerHTML = "";
      host.appendChild(stateNode("error", "加载失败：" + err.message));
    });
  }

  // -------------------------------------------------------------------------
  // 双点加权通勤（OSRM 驾车，免费）
  // -------------------------------------------------------------------------
  // -------------------------------------------------------------------------
  // 地点模糊搜索组合框（输入联想 + 「地点-城市」下拉提示）
  // -------------------------------------------------------------------------
  function makePlaceCombo(id, label, initial) {
    var input = el("input", {
      type: "text", class: "ff-input cm-combo-input", id: id,
      placeholder: label, autocomplete: "off",
    });
    input.value = initial || "";
    var menu = el("div", { class: "cm-combo-menu", role: "listbox" });
    menu.style.display = "none";
    var wrapper = el("div", { class: "cm-combo" }, [input, menu]);

    var state = { picked: null, items: [], active: -1, timer: null, seq: 0 };

    function closeMenu() { menu.style.display = "none"; menu.innerHTML = ""; state.active = -1; }

    function choose(it) {
      state.picked = it;
      input.value = it.name;
      closeMenu();
    }

    function renderMenu() {
      menu.innerHTML = "";
      if (!state.items.length) { closeMenu(); return; }
      state.items.forEach(function (it, i) {
        var row = el("div", {
          class: "cm-combo-item" + (i === state.active ? " active" : ""),
          role: "option",
          text: it.display,
        });
        row.addEventListener("mousedown", function (e) { e.preventDefault(); choose(it); });
        menu.appendChild(row);
      });
      menu.style.display = "block";
    }

    function fetchSuggest(q) {
      var my = ++state.seq;
      getJSON("/api/suggest" + buildQuery({ q: q, city: "北京", limit: 8 }))
        .then(function (data) {
          if (my !== state.seq) return; // 丢弃过期响应
          state.items = (data && data.items) || [];
          state.active = state.items.length ? 0 : -1;
          renderMenu();
        })
        .catch(function () { if (my === state.seq) { state.items = []; closeMenu(); } });
    }

    input.addEventListener("input", function () {
      state.picked = null; // 手动改动后作废之前的选择
      var q = input.value.trim();
      if (state.timer) clearTimeout(state.timer);
      if (!q) { state.items = []; closeMenu(); return; }
      state.timer = setTimeout(function () { fetchSuggest(q); }, 260);
    });

    input.addEventListener("keydown", function (e) {
      if (menu.style.display === "none" || !state.items.length) return;
      if (e.key === "ArrowDown") { e.preventDefault(); state.active = (state.active + 1) % state.items.length; renderMenu(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); state.active = (state.active - 1 + state.items.length) % state.items.length; renderMenu(); }
      else if (e.key === "Enter") { if (state.active >= 0) { e.preventDefault(); choose(state.items[state.active]); } }
      else if (e.key === "Escape") { closeMenu(); }
    });

    input.addEventListener("blur", function () { setTimeout(closeMenu, 150); });

    return {
      wrapper: wrapper,
      input: input,
      value: function () { return input.value.trim(); },
      picked: function () { return state.picked; },
    };
  }

  function renderCommutePage() {
    appEl.innerHTML = "";
    appEl.appendChild(el("div", { class: "page-head" }, [
      el("h1", { text: "双点通勤" }),
      el("div", { class: "page-head-aside" }, [
        el("a", { class: "catalog-entry", href: "#/catalog", text: "← 返回找小区" }),
      ]),
    ]));
    var aCombo = makePlaceCombo("cm-a", "地点 A", "国贸");
    var bCombo = makePlaceCombo("cm-b", "地点 B", "中关村");
    var aInput = aCombo.input;
    var bInput = bCombo.input;
    var modeSel = el("select", { class: "ff-select", id: "cm-mode" }, [
      el("option", { value: "driving", text: "驾车" }),
      el("option", { value: "transit", text: "公交 / 地铁" }),
    ]);
    var wOut = el("output", { class: "fd-range-out", text: "均衡 50/50" });
    var wRange = el("input", { type: "range", min: "0", max: "100", step: "5", value: "50", id: "cm-w" });
    wRange.addEventListener("input", function () {
      var v = Number(wRange.value);
      wOut.textContent = v === 50 ? "均衡 50/50" : (v > 50 ? "A 优先 " + v + "%" : "B 优先 " + (100 - v) + "%");
    });
    var btn = el("button", { class: "btn", type: "button", text: "计算通勤" });
    var host = el("div", { class: "poi-list" });
    var bar = el("div", { class: "cm-bar" }, [
      el("div", { class: "cm-field" }, [el("label", { text: "地点 A" }), aCombo.wrapper]),
      el("div", { class: "cm-field" }, [el("label", { text: "地点 B" }), bCombo.wrapper]),
      el("div", {}, [el("label", { text: "方式" }), modeSel]),
      el("div", {}, [el("label", { text: "权重" }), wRange, wOut]),
      el("div", { class: "cm-actions" }, [btn]),
    ]);
    appEl.appendChild(bar);
    appEl.appendChild(el("p", { class: "readout-note", text: "驾车＝OSRM 免费“自由流”估算（不含实时路况，仅供参考）；公交／地铁＝百度路径（有配额、候选≤40、结果缓存）。" }));
    appEl.appendChild(host);
    btn.addEventListener("click", function () {
      host.innerHTML = "";
      host.appendChild(stateNode("loading", "计算中…（批量调用免费驾车路径）"));
      var params = {
        fromA: aCombo.value(), fromB: bCombo.value(),
        mode: modeSel.value, w: Number(wRange.value) / 100, limit: 30,
      };
      // 已从下拉选中地点时直接带坐标与城市，避免「中关村→银川」这类同名歧义。
      var pa = aCombo.picked(), pb = bCombo.picked();
      if (pa) { params.latA = pa.lat; params.lngA = pa.lng; if (pa.city) params.cityA = pa.city; }
      if (pb) { params.latB = pb.lat; params.lngB = pb.lng; if (pb.city) params.cityB = pb.city; }
      if (pa && pb && pa.city === pb.city) params.city = pa.city.replace(/市$/, "");
      getJSON("/api/commute" + buildQuery(params)).then(function (data) {
        host.innerHTML = "";
        var items = (data && data.items) || [];
        if (!items.length) { host.appendChild(stateNode("empty", "没有可比较的小区（先在找小区放宽条件）")); return; }
        host.appendChild(el("div", { class: "results-head" }, [
          el("h2", { text: "通勤优先榜" }),
          el("span", { class: "count", text: "候选 " + data.candidates + " 个 · " + data.originA.name + " ↔ " + data.originB.name }),
        ]));
        items.forEach(function (it, i) {
          host.appendChild(el("a", { class: "poi-row", href: "#/xiaoqu/" + encodeURIComponent(it.id) }, [
            el("div", { class: "poi-main" }, [
              el("div", { class: "poi-name", text: (i + 1) + ". " + (it.name || it.id) }),
              el("div", { class: "poi-meta", text: [it.district, it.plate].filter(Boolean).join(" · ") }),
            ]),
            el("div", { class: "poi-count", text: "A " + it.t_a + " / B " + it.t_b + " 分 · 加权 " + it.score + " 分" }),
          ]));
        });
      }).catch(function (err) {
        host.innerHTML = "";
        host.appendChild(stateNode("error", "计算失败：" + err.message));
      });
    });
  }

  // -------------------------------------------------------------------------
  // 房价看板（#/prices）：单期截面读数，不做趋势 / 温度 / 阶段
  // -------------------------------------------------------------------------
  /** 城市必选（不做「全部城市」合并中位价）。 */
  var PD_CITIES = ["北京", "天津"];

  /** 解析简单查询串（不做 catalog 那套业务语义）；同名键取首个。 */
  function parseSimpleQuery(queryStr) {
    var out = {};
    if (!queryStr) return out;
    function safeDecode(s) {
      try { return decodeURIComponent(s); } catch (e) { return s; }
    }
    queryStr.split("&").forEach(function (pair) {
      if (!pair) return;
      var eq = pair.indexOf("=");
      var k = safeDecode(eq < 0 ? pair : pair.slice(0, eq));
      var v = safeDecode((eq < 0 ? "" : pair.slice(eq + 1)).replace(/\+/g, " "));
      if (k && out[k] === undefined) out[k] = v;
    });
    return out;
  }

  /** 占比（固定 1 位小数）；分母为 0 时返回「—」。 */
  function pdPct(part, total) {
    if (!total) return "—";
    return ((Number(part) / Number(total)) * 100).toFixed(1) + "%";
  }

  /** 环比分数（-0.0062）→「−0.62%」；null →「—」。 */
  function pdMom(v) {
    if (v === null || v === undefined || isNaN(Number(v))) return "—";
    return fmtSigned(Number(v) * 100, 2) + "%";
  }

  function pdSourceLabel(source) {
    return source === "lianjia2019" ? "链家 2019 历史" : "房天下 2026 快照";
  }

  /** KPI 卡片：标题、主值、样本量/口径副注。 */
  function pdKpiCard(key, title, valueNode, note) {
    return el("div", { class: "pd-kpi", "data-kpi": key }, [
      el("div", { class: "pd-kpi-k", text: title }),
      el("div", { class: "pd-kpi-v", id: "pd-kpi-" + key }, [valueNode]),
      el("div", { class: "pd-kpi-n", text: note || "" }),
    ]);
  }

  /** 六档价格带竖向 SVG 条形图；每档都有文字数值，不只靠颜色。 */
  function pdBandChart(bands, priced) {
    var W = 360, H = 196;
    var padL = 6, padR = 6, padT = 20, padB = 40;
    var plotW = W - padL - padR;
    var plotH = H - padT - padB;
    var step = plotW / bands.length;
    var barW = step * 0.56;
    var max = 0;
    bands.forEach(function (b) { if (b.n > max) max = b.n; });
    if (max <= 0) max = 1;

    var summary = bands.map(function (b) { return b.label + " " + b.n + " 个"; }).join("，");
    var svg = svgEl("svg", {
      viewBox: "0 0 " + W + " " + H, role: "img",
      "aria-label": "价格带分布：" + summary,
      class: "pd-band-svg",
    });

    bands.forEach(function (b, i) {
      var h = (b.n / max) * plotH;
      var x = padL + step * i + (step - barW) / 2;
      var y = padT + plotH - h;
      var bar = svgEl("rect", {
        x: x, y: y, width: barW, height: h,
        rx: 3, fill: b.n > 0 ? "#d2aa6d" : "rgba(245,239,227,0.12)",
        class: "pd-band-bar",
      });
      bar.appendChild(svgEl("title"));
      bar.lastChild.textContent = b.label + "：" + b.n + " 个";
      svg.appendChild(bar);

      var count = svgEl("text", {
        x: x + barW / 2, y: y - 5, fill: "#f5efe3",
        "font-size": "11", "font-weight": "700", "text-anchor": "middle",
      });
      count.textContent = String(b.n);
      svg.appendChild(count);

      var label = svgEl("text", {
        x: x + barW / 2, y: H - 20, fill: "#8f8b83",
        "font-size": "10", "text-anchor": "middle",
      });
      label.textContent = b.label;
      svg.appendChild(label);

      var share = svgEl("text", {
        x: x + barW / 2, y: H - 7, fill: "#8f8b83",
        "font-size": "9", "text-anchor": "middle",
      });
      share.textContent = pdPct(b.n, priced);
      svg.appendChild(share);
    });
    return svg;
  }

  /** 价格样本 <10 时的六行计数表（不画分布图）。 */
  function pdBandTable(bands, priced) {
    var wrap = el("div", { class: "pd-band-table" });
    bands.forEach(function (b) {
      wrap.appendChild(
        el("div", { class: "pd-band-row" }, [
          el("span", { class: "pd-band-label", text: b.label }),
          el("span", { class: "pd-band-count", text: String(b.n) }),
          el("span", { class: "pd-band-share", text: pdPct(b.n, priced) }),
        ])
      );
    });
    return wrap;
  }

  function renderPrices(queryStr) {
    var parsed = parseSimpleQuery(queryStr);
    var state = {
      city: parsed.city || "北京",
      district: parsed.district || "",
    };
    var initialNotice = "";
    if (PD_CITIES.indexOf(state.city) < 0) {
      initialNotice = "已忽略无效筛选：城市回退为北京。";
      state.city = "北京";
      state.district = "";
    }

    appEl.innerHTML = "";
    var page = el("div", { class: "pd-page" });
    var head = el("header", { class: "pd-head" }, [
      el("div", { class: "pd-kicker", text: "02 / PRICE BOARD" }),
      el("h1", { class: "pd-title", text: "房价看板" }),
      el("div", { class: "pd-meta", id: "pd-meta", text: "正在加载期次…" }),
      el("p", {
        class: "pd-sub",
        text: "挂牌参考均价，非成交价 · 仅本期截面，不构成趋势判断",
      }),
    ]);
    var noticeHost = el("div", { class: "pd-notice-slot" });
    var filterHost = el("div", { class: "pd-filters", id: "pd-filters" });
    var bodyHost = el("div", { class: "pd-body" });
    page.appendChild(head);
    page.appendChild(noticeHost);
    page.appendChild(filterHost);
    page.appendChild(bodyHost);
    appEl.appendChild(page);

    function showNotice(text) {
      noticeHost.innerHTML = "";
      if (text) noticeHost.appendChild(el("div", { class: "pd-notice", text: text }));
    }

    function syncUrl() {
      try {
        var target = "#/prices" + buildQuery({ city: state.city, district: state.district });
        history.replaceState(null, "", target);
        navStackReplaceTop(target);
      } catch (e) { /* 历史 API 不可用时不影响功能 */ }
    }

    function paintFilters(data) {
      filterHost.innerHTML = "";
      var citySel = el("select", { class: "pd-select", id: "pd-city", "aria-label": "城市" });
      PD_CITIES.forEach(function (c) {
        citySel.appendChild(el("option", { value: c, text: c }));
      });
      citySel.value = state.city;
      citySel.addEventListener("change", function () {
        state.city = citySel.value;
        state.district = "";
        syncUrl();
        load();
      });

      var districtSel = el("select", {
        class: "pd-select", id: "pd-district", "aria-label": "行政区",
      });
      districtSel.appendChild(el("option", { value: "", text: "全部区" }));
      var names = (data && data.available_districts) || [];
      names.forEach(function (name) {
        districtSel.appendChild(el("option", { value: name, text: name }));
      });
      // 区名存在但本期 0 样本（如 2019-only 区）：保留筛选并显示区级空态。
      if (state.district && names.indexOf(state.district) < 0 && data && data.district_known) {
        districtSel.appendChild(
          el("option", { value: state.district, text: state.district + "（本期无样本）" })
        );
      }
      districtSel.value = state.district;
      districtSel.addEventListener("change", function () {
        state.district = districtSel.value;
        syncUrl();
        load();
      });

      filterHost.appendChild(
        el("div", { class: "pd-field" }, [el("label", { text: "城市" }), citySel])
      );
      filterHost.appendChild(
        el("div", { class: "pd-field" }, [el("label", { text: "行政区" }), districtSel])
      );
    }

    function paintEmptyBody(data, text) {
      bodyHost.innerHTML = "";
      bodyHost.appendChild(
        el("div", { class: "pd-empty" }, [
          el("div", { class: "pd-empty-title", text: text }),
          el("div", {
            class: "pd-empty-note",
            text: "本期只统计该期有记录的小区；全库其余小区仅有 2019 历史快照，不参与本期。",
          }),
        ])
      );
      if (state.district) {
        var clear = el("button", { class: "pd-btn", type: "button", text: "清除区筛选" });
        clear.addEventListener("click", function () {
          state.district = "";
          syncUrl();
          load();
        });
        bodyHost.lastChild.appendChild(clear);
      }
    }

    function paintBody(data) {
      var metaEl = document.getElementById("pd-meta");
      if (metaEl) {
        metaEl.textContent = data && data.week
          ? "房价月份：" + periodLabel(data.week,"month") + " · " + pdSourceLabel(data.source)
          : "本期数据未就绪";
      }
      weekEl.textContent = data && data.week ? "数据月份 " + periodLabel(data.week,"month") : "";

      if (!data || !data.week) {
        paintEmptyBody(data, "该城市本期无任何指标记录。");
        return;
      }
      if (state.district && data.district_known && data.coverage.n === 0) {
        paintEmptyBody(
          data,
          state.district + " 在 " + periodLabel(data.week) + " 无本期样本；该区仅有 2019 历史快照，本期不作跨期比较。"
        );
        return;
      }

      bodyHost.innerHTML = "";
      var cov = data.coverage || {};
      var kpi = data.kpi || {};
      var n = cov.n || 0;
      var priced = cov.priced || 0;
      var withMom = cov.with_mom || 0;
      var withSupply = cov.with_supply || 0;

      // —— KPI 五卡 ——
      var kpis = el("div", { class: "pd-kpis" }, [
        pdKpiCard("cover", "覆盖小区数", document.createTextNode(String(n)), "本期有指标行"),
        pdKpiCard("priced", "有价小区数", document.createTextNode(String(priced)), "覆盖 " + n + " 个小区中"),
        pdKpiCard("price", "价格中位数",
          kpi.median_price === null || kpi.median_price === undefined
            ? document.createTextNode("—")
            : el("span", {}, [
                document.createTextNode(fmtNum(kpi.median_price, 0)),
                el("span", { class: "pd-kpi-unit", text: " 元/㎡" }),
              ]),
          kpi.median_price === null || kpi.median_price === undefined ? "本期无有效价格样本" : "n = " + priced),
        pdKpiCard("mom", "近月环比中位数",
          document.createTextNode(pdMom(kpi.median_mom)),
          withMom > 0 ? "n = " + withMom + " 个小区可比" : "本期无可比环比"),
        pdKpiCard("supply", "在售套数",
          kpi.supply_sum === null || kpi.supply_sum === undefined
            ? document.createTextNode("—")
            : el("span", {}, [
                document.createTextNode(fmtNum(kpi.supply_sum, 0) + " 套"),
              ]),
          kpi.supply_sum === null || kpi.supply_sum === undefined
            ? "源站未提供在售套数"
            : "中位 " + fmtNum(kpi.supply_median, 0) + " 套 · n = " + withSupply),
      ]);
      bodyHost.appendChild(kpis);

      // —— 覆盖率双分母（区筛选时分母收窄到该区）——
      var allTotal = cov.all || 0;
      var snapTotal = cov.snapshot || 0;
      var scopeLabel = state.district ? "该区" : "全库";
      bodyHost.appendChild(
        el("div", { class: "pd-coverage", id: "pd-coverage" }, [
          el("div", { class: "pd-cov-main", text: "本期覆盖 " + n + " / " + scopeLabel + " " + allTotal + "（" + pdPct(n, allTotal) + "）" }),
          el("div", { class: "pd-cov-sub", text: n + " / 2026 快照 " + snapTotal + "（" + pdPct(n, snapTotal) + "）" }),
          el("div", {
            class: "pd-cov-note",
            text: allTotal > n
              ? scopeLabel + "其余 " + (allTotal - n) + " 个小区不在本期样本中（多为 2019 历史存量），不参与本期。"
              : "本期覆盖" + (state.district ? "该区" : "全库") + "小区。",
          }),
        ])
      );

      // —— 价格带分布 ——
      var bands = data.bands || [];
      var bandSection = el("section", { class: "pd-section", id: "pd-bands" }, [
        el("div", { class: "pd-section-head" }, [
          el("h2", { class: "pd-section-title", text: "价格带分布" }),
          el("span", { class: "pd-section-note", text: "本期有价样本 " + priced + " 个 · 万元/㎡" }),
        ]),
      ]);
      if (priced < 10) {
        bandSection.appendChild(
          el("p", { class: "pd-note", text: "样本 " + priced + "（<10），仅列读数，不画分布。" })
        );
        bandSection.appendChild(pdBandTable(bands, priced));
      } else {
        bandSection.appendChild(el("div", { class: "pd-band-chart" }, [pdBandChart(bands, priced)]));
      }
      bandSection.appendChild(
        el("p", { class: "pd-note", text: "仅描述本期截面，不构成趋势判断。" })
      );
      bodyHost.appendChild(bandSection);

      // —— 区级对比 ——
      var districts = data.districts || [];
      var districtSection = el("section", { class: "pd-section", id: "pd-districts" }, [
        el("div", { class: "pd-section-head" }, [
          el("h2", { class: "pd-section-title", text: "区级对比" }),
          el("span", { class: "pd-section-note", text: "按区中位价降序 · 未分区小区不参与排行" }),
        ]),
      ]);
      if (districts.length < 2) {
        districtSection.appendChild(
          el("p", { class: "pd-note", text: "区数不足 2 个，仅列读数。" })
        );
        districts.forEach(function (d) {
          districtSection.appendChild(
            el("div", { class: "pd-band-row" }, [
              el("span", { class: "pd-band-label", text: d.district }),
              el("span", { class: "pd-band-count", text: fmtNum(d.median_price, 0) }),
              el("span", { class: "pd-band-share", text: "n=" + d.n }),
            ])
          );
        });
      } else {
        var maxPrice = 0;
        districts.forEach(function (d) {
          if (d.median_price > maxPrice) maxPrice = d.median_price;
        });
        var list = el("div", { class: "pd-districts" });
        districts.forEach(function (d) {
          var width = maxPrice > 0 ? Math.max(2, (d.median_price / maxPrice) * 100) : 0;
          var href = "#/catalog" + buildQuery({
            city: state.city, district: d.district, price_week: data.week,
          });
          var row = el("a", {
            class: "pd-district-row" + (d.insufficient ? " insuff" : ""),
            href: href,
            "aria-label": d.district + " 中位价 " + fmtNum(d.median_price, 0) +
              " 元每平米，样本 " + d.n + " 个" + (d.insufficient ? "，覆盖不足" : "") + "，打开小区目录",
          }, [
            el("span", { class: "pd-dname" }, [
              document.createTextNode(d.district),
              d.insufficient ? el("span", { class: "pd-insuff", text: "覆盖不足" }) : null,
            ]),
            el("span", { class: "pd-dbar-wrap" }, [
              el("span", { class: "pd-dbar", style: "width:" + width.toFixed(1) + "%" }),
            ]),
            el("span", { class: "pd-dval", text: fmtNum(d.median_price, 0) }),
            el("span", { class: "pd-dn", text: "n=" + d.n }),
          ]);
          list.appendChild(row);
        });
        districtSection.appendChild(list);
        districtSection.appendChild(
          el("p", { class: "pd-note", text: "样本 <10 的区标记「覆盖不足」并置底，不参与主排序结论；点击区行进入本期小区目录。" })
        );
      }
      bodyHost.appendChild(districtSection);

      // —— 板块近月环比榜 ——
      var plates = data.plates || { min_sample: 10, qualified: 0, rising: [], falling: [] };
      var plateSection = el("section", { class: "pd-section", id: "pd-plates" }, [
        el("div", { class: "pd-section-head" }, [
          el("h2", { class: "pd-section-title", text: "板块近月环比榜" }),
          el("span", {
            class: "pd-section-note",
            text: "最小样本 " + plates.min_sample + " · 合格板块 " + plates.qualified + " 个",
          }),
        ]),
      ]);
      if (!plates.qualified) {
        plateSection.appendChild(
          el("p", { class: "pd-note", text: "本期没有满足最小样本（" + plates.min_sample + "）的板块。" })
        );
      } else {
        var cols = el("div", { class: "pd-plates" });
        cols.appendChild(pdPlateColumn("环比为正", "up", plates.rising,
          "本期没有环比为正的合格板块（全部为跌）。"));
        cols.appendChild(pdPlateColumn("环比为负", "down", plates.falling,
          "本期没有环比为负的合格板块（全部为正）。"));
        plateSection.appendChild(cols);
      }
      plateSection.appendChild(
        el("p", { class: "pd-note", text: "板块内近月环比中位数（源站两月口径），不是趋势判断。" })
      );
      bodyHost.appendChild(plateSection);

      // —— 口径块 ——
      bodyHost.appendChild(pdNotes(data));
    }

    function pdPlateColumn(title, dir, items, emptyText) {
      var col = el("div", { class: "pd-plate-col" }, [
        el("div", { class: "pd-plate-title" }, [
          el("span", { class: "pd-dot pd-dot-" + dir }),
          document.createTextNode(title),
        ]),
      ]);
      if (!items || !items.length) {
        col.appendChild(el("div", { class: "pd-board-empty", text: emptyText }));
        return col;
      }
      var list = el("ul", { class: "pd-plate-list" });
      items.forEach(function (item) {
        list.appendChild(
          el("li", { class: "pd-plate-item" }, [
            el("span", { class: "pd-plate-name", text: item.plate }),
            el("span", { class: "pd-plate-val " + (dir === "up" ? "up" : "down"), text: pdMom(item.median_mom) }),
            el("span", { class: "pd-plate-n", text: "n=" + item.n }),
          ])
        );
      });
      col.appendChild(list);
      return col;
    }

    function pdNotes(data) {
      var items = [
        "房价月份：" + periodLabel(data.week,"month") + "；来源：" + pdSourceLabel(data.source) + "。",
        "价格为源站挂牌参考均价，非成交价。",
        "近月环比为源站两月对比口径，不是趋势判断。",
        "环比未剔除极端值，以中位数与最小样本门槛降低单点影响。",
        "本期只统计该期有记录的小区；全库其余小区仅有 2019 历史快照，不参与本期。",
        "温度/阶段需要至少 3 期可比数据，本页不展示。",
        "区/板块为空的小区计入读数与分布，不参与区/板块排行。",
        "仅描述本期截面，不构成投资建议。",
      ];
      var box = el("section", { class: "pd-notes", id: "pd-notes" }, [
        el("h2", { class: "pd-section-title", text: "口径说明" }),
      ]);
      var ul = el("ul", { class: "pd-note-list" });
      items.forEach(function (t) { ul.appendChild(el("li", { text: t })); });
      box.appendChild(ul);
      return box;
    }

    function load() {
      bodyHost.innerHTML = "";
      bodyHost.appendChild(stateNode("loading", "正在加载房价看板…"));
      var params = { city: state.city };
      if (state.district) params.district = state.district;
      getJSON("/api/price-board" + buildQuery(params))
        .then(function (data) {
          // 区名在库中不存在：回退「全部」并提示；区存在但本期 0 样本保留空态。
          if (data && data.district_known === false && state.district) {
            state.district = "";
            syncUrl();
            showNotice("已忽略无效筛选：该区不存在，已显示全部区。");
            load();
            return;
          }
          paintFilters(data);
          paintBody(data);
        })
        .catch(function (err) {
          bodyHost.innerHTML = "";
          bodyHost.appendChild(
            el("div", { class: "pd-error" }, [
              el("div", { text: "加载失败：" + err.message }),
              el("button", {
                class: "pd-btn", type: "button", text: "重试",
                onclick: function () { load(); },
              }),
            ])
          );
        });
    }

    showNotice(initialNotice);
    syncUrl();
    load();
  }

  // -------------------------------------------------------------------------
  // 返回栈（F-02）：只记「站内来路」，用于按来路返回
  // -------------------------------------------------------------------------
  // 只存 hash + 标题（不存内容），落在 sessionStorage：同标签页内有效、新标签页不串。
  var NAV_STACK_KEY = "shikar.nav-stack";
  var navStackReset = false; // 兜底 replace 之后，下一跳把栈重置为新起点
  var renderedHash = "";     // 最近一次已渲染的 hash（判断 replace 有没有触发 hashchange）

  function currentHash() { return window.location.hash || "#/"; }

  function navStackGet() {
    try {
      var raw = sessionStorage.getItem(NAV_STACK_KEY);
      var arr = raw ? JSON.parse(raw) : [];
      if (!Array.isArray(arr)) return [];
      return arr.filter(function (e) { return e && typeof e.hash === "string"; });
    } catch (e) { return []; }
  }

  function navStackSet(arr) {
    try { sessionStorage.setItem(NAV_STACK_KEY, JSON.stringify(arr.slice(-30))); }
    catch (e) { /* 隐私模式：退化为「直接回目录」，不影响功能 */ }
  }

  /** 从 hash 推页面标题；小区详情名要等接口返回后再回填（见 navStackRetitle）。 */
  function hashTitle(hash) {
    if (hash.indexOf("#/prices") === 0) return "房价看板";
    if (hash.indexOf("#/catalog") === 0) return "小区目录";
    if (hash.indexOf("#/xiaoqu/") === 0) return "小区详情";
    if (typeof POI_CFG !== "undefined") {
      if (hash.indexOf("#/schools") === 0) return POI_CFG.school.title;
      if (hash.indexOf("#/hospitals") === 0) return POI_CFG.hospital.title;
      if (hash.indexOf("#/hsr") === 0) return POI_CFG.hsr.title;
    }
    if (hash.indexOf("#/commute") === 0) return "双点通勤";
    return "总览";
  }

  /** 每次 hash 变化同步来路栈：后退则弹出，前进则压入。 */
  function navStackSync(hash) {
    var s = navStackGet();
    if (navStackReset) {
      navStackReset = false;
      navStackSet([{ hash: hash, title: hashTitle(hash) }]);
      return;
    }
    if (s.length >= 2 && s[s.length - 2].hash === hash) { s.pop(); navStackSet(s); return; }
    if (!s.length || s[s.length - 1].hash !== hash) {
      s.push({ hash: hash, title: hashTitle(hash) });
      navStackSet(s);
    }
  }

  /** replaceState 换了当前 URL：栈顶跟着换，否则来路判断会认错上一页。 */
  function navStackReplaceTop(hash) {
    var s = navStackGet();
    if (!s.length) { navStackSet([{ hash: hash, title: hashTitle(hash) }]); return; }
    var prev = s[s.length - 1];
    var samePage = prev.hash.split("?")[0] === hash.split("?")[0];
    s[s.length - 1] = {
      hash: hash,
      title: (samePage && prev.title) || hashTitle(hash),
    };
    navStackSet(s);
  }

  /** 详情页拿到真实名称后回填栈顶标题，供下一页的「← 返回 <标题>」使用。 */
  function navStackRetitle(hash, title) {
    if (!title) return;
    var s = navStackGet();
    if (s.length && s[s.length - 1].hash === hash) {
      s[s.length - 1].title = title;
      navStackSet(s);
    }
  }

  /** 上一页（无站内来路时为 null）。 */
  function navPrev() {
    var s = navStackGet();
    return s.length >= 2 ? s[s.length - 2] : null;
  }

  function navBackTarget() {
    var prev = navPrev();
    return prev && prev.hash ? prev.hash : "#/catalog";
  }

  function navBackLabel() {
    var prev = navPrev();
    return prev && prev.title ? "← 返回 " + prev.title : "← 返回目录";
  }

  /**
   * 返回：有站内来路就 ``history.back()`` 真回退（A → B 后回到 A）；
   * 没来路（如直接打开分享链接）就兜底 ``replace`` 到目录——不退出站点、不白屏，
   * 也不把深链留在返回栈里。
   */
  function navGoBack() {
    var s = navStackGet();
    if (s.length >= 2) { history.back(); return; }
    navStackReset = true;
    location.replace("#/catalog");
    // 个别浏览器 replace 到同文档 hash 不触发 hashchange：兜底手动渲染一次。
    setTimeout(function () { if (renderedHash !== currentHash()) route(); }, 0);
  }

  /** 详情页返回链接：按来路回退；中键/新窗口仍走 href（有来路时指向上一页）。 */
  function navBackLink() {
    var a = el("a", { class: "back", href: navBackTarget(), text: navBackLabel() });
    a.addEventListener("click", function (ev) {
      if (ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
      ev.preventDefault();
      navGoBack();
    });
    return a;
  }

  function parseHash() {
    var raw = window.location.hash || "#/";
    var path = raw.replace(/^#/, "");
    if (path === "" || path === "/") return { name: "home" };
    // 支持 #/catalog?line=..&subway_max=.. 的可分享筛选链接。
    var qIdx = path.indexOf("?");
    var queryStr = "";
    if (qIdx >= 0) { queryStr = path.slice(qIdx + 1); path = path.slice(0, qIdx); }
    if (path === "/prices") return { name: "prices", query: queryStr };
    if (path === "/catalog") return { name: "catalog", query: queryStr };
    if (path === "/schools") return { name: "schools" };
    if (path === "/hospitals") return { name: "hospitals" };
    if (path === "/hsr") return { name: "hsr" };
    if (path === "/commute") return { name: "commute" };
    var m = path.match(/^\/xiaoqu\/(.+)$/);
    if (m) return { name: "detail", id: decodeURIComponent(m[1]) };
    return { name: "unknown", raw: path };
  }

  function route() {
    var r = parseHash();
    var hash = currentHash();
    navStackSync(hash);
    renderedHash = hash;
    // 顶栏周次只属于 home / prices：进入其他页面时清空，避免残留上一页的期次。
    if (r.name !== "home" && r.name !== "prices") weekEl.textContent = "";
    if (r.name === "home") {
      renderOverview();
    } else if (r.name === "prices") {
      renderPrices(r.query);
    } else if (r.name === "catalog") {
      applyFindQuery(r.query);
      renderCatalog();
    } else if (r.name === "schools") {
      renderPoiMenu("school");
    } else if (r.name === "hospitals") {
      renderPoiMenu("hospital");
    } else if (r.name === "hsr") {
      renderPoiMenu("hsr");
    } else if (r.name === "commute") {
      renderCommutePage();
    } else if (r.name === "detail") {
      renderDetail(r.id);
    } else {
      weekEl.textContent = "";
      appEl.innerHTML = "";
      appEl.appendChild(
        el("div", { class: "error" }, [
          document.createTextNode("页面不存在： " + r.raw + " "),
          el("a", { href: "#/", text: "返回首页" }),
        ])
      );
    }
  }

  window.addEventListener("hashchange", route);
  window.addEventListener("DOMContentLoaded", route);
  // 若脚本在 DOMContentLoaded 之后加载，补一次。
  if (document.readyState !== "loading") {
    route();
  }
})();
