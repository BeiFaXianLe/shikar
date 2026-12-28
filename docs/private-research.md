# 私有小区调研

找小区与详情页沿用原站界面。空结果展开调研，用户提交后才请求公开数据和模型。仅限本机可信用户使用，同机其他进程也可能发请求。禁止将此监听器通过反向代理、端口映射或公共隧道开放。公网默认关闭。独立的公网模式见下文。

## 私有启动

设置并导出 SHIKAR_RESEARCH_DIR，指向权限 0700 的私有目录，放入 shikar.db 快照和可选的 sold_check.json 成交汇总。不要把私有目录放在 web、仓库或发布目录中。
模型调用读取运行账号的 ~/.config/shikar/research.json，权限 0600。port 是仅回环监听的本机服务端口，group 是展示名称，model 是对应的唯一 ID。不要将配置文件放入代码、网页、日志或备份包。服务必须支持本机模型目录和对话接口。路由匹配失败仍保留证据结果。

在项目根目录执行

    umask 077
    SHIKAR_ENABLE_RESEARCH=1 PYTHONPATH=backend python3 -m shikar.main --db "$SHIKAR_RESEARCH_DIR/shikar.db" --web-root web --host 127.0.0.1 --port 18493

访问时使用 127.0.0.1。桌面预览另用本机只读快照与固定 SSH 调研命令，服务器不接受用户指定模型、提示词、请求头或任意目标地址。服务商会收到中文小区名、购房条件及公开事实，检索站点可获知查询名称。

## 数据及回退

公开挂牌核对城市、全名、当月和单位后保存到 research.sqlite。页面只给月份时按北京当前年份解释。重复核验去重，冲突记录进入 review_queue。页面未匹配时允许补充对应城市的房天下手机房价页。成交使用本地筛选存档，模型文字不入库。补充库未自动并入主库或周备份。要保存补充数据，应使用 SQLite 在线备份接口，并单独保留成交存档，排除模型配置。

关闭私有进程或取消 SHIKAR_ENABLE_RESEARCH 后重启即可关停调研。公开站无需改动。验证命令为在 backend 下执行 python -m pytest tests/test_research.py tests/test_api.py tests/test_server.py。

## 公开调研

公开进程监听 0.0.0.0，在 systemd 的 shikar.service.d/50-research.conf 设置 SHIKAR_RESEARCH_HOST 为精确的主机名和端口，SHIKAR_RESEARCH_DIR 指向独立的权限 0700 数据目录，内有指向主库的只读访问链接。不要复用私有调研数据目录。模型配置仍仅由服务器本机读取。删除这两个环境设置并重启即可关闭公网调研。

此模式面向匿名访问，同源检查不提供用户身份认证。每个来源 IP 滚动一小时 10 次，北京时间每天全站 100 次，间隔 4 秒。限额使用独立 quota.sqlite。HTTP 明文传输，不提交个人信息。未收录小区名称只用于查找证据，不作为自由文本送给模型。
