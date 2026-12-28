from contextlib import closing
import json, sqlite3, unittest, pathlib, tempfile
from unittest.mock import patch
from shikar import research as mod

class ResearchTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d=pathlib.Path(tmp.name)
        db=sqlite3.connect(self.d/'shikar.db')
        db.execute('CREATE TABLE xiaoqu(id,city,name,district,plate)')
        db.execute("INSERT INTO xiaoqu VALUES('北京|1234567','北京','甲家园','大兴','亦庄')")
        db.commit()
        db.close()
        self.task=dict(city='北京',name='甲家园',area=90,budget=400,rooms=3)
        self.url='https://m.fang.com/fangjia/xiaoqu/bj/1234567.html'
        m=mod.dt.datetime.now(mod.dt.timezone(mod.dt.timedelta(hours=8))).month
        self.html=f'<title>甲家园房价_挂牌价-北京房天下</title>本小区{m}月挂牌均价为39000元/m²'
    def test_reject_urls(self):
        for url in ('https://example.com/','file:///tmp','https://m.fang.com/fangjia/xiaoqu/tj/1234567.html'):
            with self.assertRaises(ValueError):
                mod.validated(dict(self.task,url=url))
    def test_check_name(self):
        with self.assertRaises(ValueError):
            mod.parse_page(self.html,'北京','甲家园七里')
    def test_insert_duplicate_conflict(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript(mod.SCHEMA)
        for price,expected in [(39000,True),(39000,True),(39001,False)]:
            self.assertEqual(mod.record(db,'北京','1234567','甲家园','2026-12',price,self.url,1),expected)
        self.assertEqual(db.execute('SELECT price FROM verified_monthly').fetchall(),[(39000,)])
        self.assertEqual(db.execute('SELECT observed FROM review_queue').fetchall(),[(39001,)])
    def test_model_failure_keeps_source(self):
        with patch.object(mod,'fetch',return_value=self.html),patch.object(mod,'ask',side_effect=TimeoutError):
            obj=mod.research(self.task,self.d)
            self.assertIsNone(obj['analysis'])
            self.assertEqual(obj['listing']['value'],39000)
    def test_unknown(self):
        with patch.object(mod,'fetch',return_value='未找到'),patch.object(mod,'ask',return_value='单价1元'):
            obj=mod.research(dict(self.task,name='未收录'),self.d)
            self.assertIsNone(obj['listing'])
            with closing(sqlite3.connect(self.d/'research.sqlite')) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM verified_monthly').fetchone()[0],0)
    def test_new_community_by_link(self):
        with patch.object(mod,'fetch',return_value=self.html.replace('甲家园','乙家园')),patch.object(mod,'ask',return_value='仅供参考'):
            obj=mod.research(dict(self.task,name='乙家园',url=self.url.replace('1234567','7654321')),self.d)
            self.assertEqual(obj['local_matches'],0)
            self.assertEqual(obj['listing']['value'],39000)

    def test_reject_custom_model_and_prompt(self):
        for key in ["model", "messages", "gateway", "prompt", "headers"]:
            with self.assertRaises(ValueError):
                mod.validated(dict(self.task, **{key: "test"}))

    def test_listener_boundaries(self):
        from shikar.api import create_server
        import http.client
        import threading
        from unittest.mock import Mock
        with closing(sqlite3.connect(":memory:", check_same_thread=False)) as db:
            with create_server(db) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                server.research_handler = Mock(return_value={"analysis": "ok"})
                origin = "http://127.0.0.1:%d" % server.server_port

                def post(task, **headers):
                    h = {"Origin": origin, "Content-Type": "application/json", "X-Shikar": "research"}
                    h.update(headers)
                    with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as c:
                        c.request("POST", "/api/research", json.dumps(task), h)
                        response = c.getresponse()
                        return response.status, response.read()

                try:
                    with patch.dict(mod.os.environ, SHIKAR_ENABLE_RESEARCH="0"):
                        self.assertEqual(post(self.task)[0], 405)
                    with patch.dict(mod.os.environ, SHIKAR_ENABLE_RESEARCH="1"):
                        with patch.object(server, "server_address", ("0.0.0.0", server.server_port)):
                            self.assertEqual(post(self.task)[0], 405)
                        self.assertEqual(post(self.task, Origin="https://example.org")[0], 403)
                        self.assertEqual(post(self.task, Host="example.org")[0], 405)
                        self.assertEqual(post(dict(self.task, model="custom"))[0], 400)
                        self.assertEqual(post(dict(self.task, url="http://127.0.0.1/"))[0], 400)
                        server.research_handler.assert_not_called()
                        self.assertEqual(post(self.task)[0], 200)
                        server.research_handler.side_effect = Exception("private service credentials")
                        status, body = post(self.task)
                        self.assertEqual(status, 503)
                        self.assertNotIn(b"credentials", body)
                finally:
                    server.shutdown()

    def test_minimal_model_input(self):
        facts = mod.model_facts(dict(self.task, status="成功", url=self.url,
            listing=dict(month="2026-12", value=39000, checked=12345, url=self.url),
            sold_sample=dict(n=5, median_wan=352, observed="2026-12-25", filter="三室", url=self.url)))
        self.assertEqual(facts["成交样本汇总"]["样本套数"], 5)
        for private in ("http", "12345", "url", "checked", "local_matches"):
            self.assertNotIn(private, json.dumps(facts))

    def test_private_config_required(self):
        with patch.object(mod.Path, "home", return_value=self.d), patch.object(mod.http, "build_opener") as opener:
            with self.assertRaises(FileNotFoundError):
                mod.ask({})
            opener.assert_not_called()

    def test_public_quota(self):
        start = 1800000000
        with patch.object(mod.time, "time") as clock:
            for i in range(100):
                clock.return_value = start + 5*i
                self.assertTrue(mod.admit(str(i//10), self.d))
                self.assertFalse(mod.admit("another", self.d))
                if i == 9:
                    clock.return_value += 4
                    self.assertFalse(mod.admit("0", self.d))
            clock.return_value += 5
            self.assertFalse(mod.admit("extra", self.d))

    def test_trend_uses_calendar_not_number_of_rows(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE xiaoqu_metric_weekly(xiaoqu_id,week,price)")
            db.executemany("INSERT INTO xiaoqu_metric_weekly VALUES(?,?,?)", [
                ("a","2025-W50",40000), ("a","2026-W02",39000), ("b","2026-W02",100)])
            points = mod.weekly(db, "a")
            self.assertEqual(mod.trend(points)["change"], -2.5)
            self.assertIsNone(mod.trend(points[1:])["change"])
            self.assertEqual(mod.weekly(db,"b")[0]["price"],100)

    def test_months_do_not_bridge_missing_periods(self):
        months = [("2025-12",20000),("2026-09",18000),("2026-12",19800)]
        self.assertEqual([h["pct"] for h in mod.horizons({"change":None},months)], [10,-1])
        self.assertEqual(mod.horizons({"change":None},months[-1:]),[])

    def test_cache_ttl_and_quota(self):
        with patch.object(mod,"ask",return_value="趋势") as ask, patch.object(mod,"fetch",return_value=self.html), patch.object(mod.time,"time") as clock:
            clock.return_value=1800000000
            first=mod.research(self.task,self.d,address="a")
            self.assertFalse(first["analysis_cached"])
            clock.return_value+=86399
            with patch.object(mod,"admit",return_value=False) as quota:
                hit=mod.research(dict(self.task,url=self.url),self.d,address="b")
                self.assertTrue(hit["analysis_cached"])
                self.assertEqual(hit["analysis_at"],first["analysis_at"])
                quota.assert_not_called()
                with self.assertRaises(mod.RateLimited):
                    mod.research(dict(self.task,budget=450),self.d,address="b")
            clock.return_value+=1
            self.assertFalse(mod.research(self.task,self.d,address="a")["analysis_cached"])
            self.assertEqual(ask.call_count,2)

    def test_cache_concurrent_and_failure(self):
        from concurrent.futures import ThreadPoolExecutor
        with patch.object(mod,"fetch",return_value=self.html), patch.object(mod,"admit",return_value=True), patch.object(mod,"ask",side_effect=[TimeoutError,"成功"]) as ask:
            self.assertIsNone(mod.research(self.task,self.d,address="a")["analysis"])
            with ThreadPoolExecutor(4) as pool:
                results=list(pool.map(lambda _:mod.research(self.task,self.d,address="a"),range(4)))
            self.assertEqual(sum(r["analysis_cached"] for r in results),3)
            self.assertEqual(ask.call_count,2)
