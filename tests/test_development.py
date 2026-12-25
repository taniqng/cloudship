"""Exercise the controller boundary without AI accounts, remote machines or real releases."""
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from controller import Controller
from issue_store import IssueConflict
import model as m
import worker_link as link


class ControllerFlowTests(unittest.TestCase):
    def setUp(self):
        self.ctrl = Controller(":memory:")
        self.addCleanup(self.ctrl.db.close)
        self.dev = self.ctrl.development
        self.queue = []
        self.dev.submit = self.queue.append
        state = self.ctrl.read()
        app = state["apps"][0]
        self.ns = dict(ns=app["ns"], app=app["id"])
        self.test = [i["host"] for i in m.test_instances(state, app)]
        self.prod = m.app_servers(state,app)["prod"]
        self.team = self.request("allMembers",engine="demo")["members"]
        self.ids = [self.create("导出订单"), self.create("预览导出条数")]
        pool = self.request("pool",ids=self.ids)["pool"]
        self.scope = [[item["id"], item["revision"]] for item in pool]
        sleep = patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def create(self, wish):
        return self.ctrl.issues(dict(self.ns, action="create", kind="feature", audience="经理", wish=wish,
                                     expected="文件和列表一致", requestId=str(uuid4())), scoped=True)["id"]

    def request(self, action, current=None, **data):
        if current:
            data.update(run=current["id"],revision=current["revision"])
        return self.dev.request(dict(self.ns,action=action,**data),"admin")

    def start(self):
        return self.request("plan",scope=self.scope,members=self.team)["active"]

    def finish(self):
        self.dev.perform(self.queue.pop(0))
        return self.request("view")["active"]

    def begin(self):
        self.start()
        return self.request("develop",self.finish(),hosts=self.test)["active"]

    def release(self, action="promote", **data):
        params = dict(self.ns,rev=self.ctrl.read()["rev"],action=action,env="prod",hosts=self.prod)
        with patch("controller.threading.Thread.start"):
            return self.ctrl.request(dict(params,**data))["job"]

    def branch(self, **changes):
        params = dict(self.ns,rev=self.ctrl.read()["rev"],action="branchTest",env="test")
        with patch("controller.threading.Thread.start"):
            return self.ctrl.request(dict(params,**changes))["job"]

    def test_branch_deploys_once_to_all_assigned_hosts_using_app_settings(self):
        state = self.ctrl.read()
        extra = self.ctrl.request(dict(action="host",ns=self.ns["ns"],rev=state["rev"],name="qa-extra",
                                       address="10.8.1.44",env="prod"))["id"]
        self.ctrl.request(dict(self.ns,action="addAppServers",rev=self.ctrl.read()["rev"],env="test",hosts=[extra]))
        with self.ctrl.write() as state:
            m.one(state["hosts"],extra)["monitorOnly"] = True
            state["apps"][0]["src"]["branch"] = "qa/fix"
        before = self.ctrl.read()
        jid = self.branch()
        job = m.one(self.ctrl.read()["jobs"],jid)
        self.assertEqual([t["host"] for t in job["targets"]],self.test+[extra])
        self.assertEqual((job["env"],job["action"],job["src"]["branch"],job["config"]),
                         ("test","buildDeploy","qa/fix",before["apps"][0]["configs"]["test"][-1]["c"]))
        self.assertNotIn("flow",job)
        self.assertNotIn("snapshot",job)
        with self.assertRaisesRegex(ValueError,"任务执行中"):
            self.branch()
        with patch.object(self.ctrl,"compile",wraps=self.ctrl.compile) as build:
            self.ctrl.execute(jid)
            build.assert_called_once()
        result = self.ctrl.read()
        job = m.one(result["jobs"],jid)
        self.assertEqual(job["status"],"success")
        self.assertEqual(job["version"],"1.2.4")
        for t in job["targets"]:
            self.assertEqual(m.instance(result,self.ns["app"],t["host"])["v"],job["version"])
        for hid in self.prod:
            self.assertEqual(m.instance(result,self.ns["app"],hid),m.instance(before,self.ns["app"],hid))
        self.assertFalse(self.ctrl.view()["apps"][0]["accepted"])
        self.assertEqual(m.instance(result,self.ns["app"],extra)["env"], "test")
        self.assertEqual(self.ctrl.view()["apps"][0]["servers"], {"test":self.test+[extra],"prod":self.prod})
        self.assertEqual(result["apps"][0]["cursor"],before["apps"][0]["cursor"])
        self.assertIsNone(self.request("view")["active"])
        self.assertEqual(len(self.request("view")["pool"]),2)
        with self.assertRaises(ValueError):
            self.release()
        self.ctrl.execute(self.branch())
        self.assertEqual(self.ctrl.read()["apps"][0]["latest"],"1.2.5")

    def test_branch_does_not_allow_overrides_or_partial_deployment(self):
        before = self.ctrl.read()
        for changes in (dict(env="prod"),dict(ns="ops"),dict(hosts=self.test[:1]),
                        dict(hosts=self.prod),dict(branch="override"),dict(kind="war"),
                        dict(snapshot="changed"),dict(rev=-1)):
            with self.assertRaises(ValueError):
                self.branch(**changes)
        with self.ctrl.write() as state:
            m.one(state["hosts"],self.test[-1])["cloudState"] = "Stopped"
        with self.assertRaisesRegex(ValueError,"不可部署"):
            self.branch()
        with self.ctrl.write() as state:
            state["instances"] = [i for i in state["instances"] if i["host"] not in self.test]
        with self.assertRaisesRegex(ValueError,"添加测试服务器"):
            self.branch()
        self.assertEqual(self.ctrl.read()["jobs"],before["jobs"])

    def test_branch_protects_ai_testing_and_accepted_versions(self):
        self.start()
        review = self.finish()
        jid = self.branch()
        with self.assertRaisesRegex(ValueError,"分支正在部署"):
            self.request("develop",review,hosts=self.test)
        self.ctrl.execute(jid)
        self.request("develop",review,hosts=self.test)
        self.assertTrue(self.ctrl.view()["apps"][0]["testReserved"])
        with self.assertRaisesRegex(ValueError,"研发批次"):
            self.branch()
        testing = self.finish()
        self.assertEqual(testing["version"],"1.2.5")
        with self.assertRaisesRegex(ValueError,"研发批次"):
            self.branch()
        self.request("accept",testing)
        with self.assertRaisesRegex(ValueError,"研发批次"):
            self.branch()
        self.assertTrue(self.ctrl.view()["apps"][0]["accepted"])

    def test_branch_build_kinds_and_failure_preserves_running_version(self):
        for app in self.ctrl.read()["apps"]:
            jid = self.branch(app=app["id"])
            self.ctrl.execute(jid)
            current = m.one(self.ctrl.read()["apps"],app["id"])
            self.assertEqual(m.version(current,current["latest"])["kind"],app["src"]["kind"])
        before = self.ctrl.read()
        jid = self.branch()
        with patch.object(self.ctrl,"compile",side_effect=ValueError("构建失败")):
            self.ctrl.execute(jid)
        state = self.ctrl.read()
        self.assertEqual(m.one(state["jobs"],jid)["status"],"failed")
        self.assertEqual(state["apps"][0]["latest"],before["apps"][0]["latest"])
        self.assertEqual(state["instances"],before["instances"])

    def test_capacity_from_linux_kibibytes(self):
        import runner
        mem = "MemTotal: 2097152 kB\nMemAvailable: 1048576 kB\n"
        with patch("runner.cpu_sample", side_effect=[(10,0),(20,1)]), patch("runner.Path.read_text",return_value=mem):
            self.assertEqual(runner.monitor([])["ramGB"],2.0)

    def test_no_unreviewed_batch_or_unapproved_release(self):
        for action in ("build","buildDeploy","buildProd","promote"):
            with self.assertRaises(ValueError):
                self.release(action)
        with self.assertRaises(ValueError):
            self.release("deploy",env="test")
        self.request("remove",ids=[self.ids[1]])
        with self.assertRaises(IssueConflict):
            self.start()
        pool = self.request("pool",ids=[self.ids[1]])["pool"]
        with self.assertRaises(IssueConflict):
            self.start()
        self.scope = [[item["id"], item["revision"]] for item in pool]
        self.request("member",role="ui",name="视觉",engine="demo")
        with self.assertRaises(IssueConflict):
            self.start()
        self.assertFalse(self.queue)
        self.assertIsNone(self.request("view")["active"])

    def test_installed_but_unauthorized_does_not_start_or_lock_scope(self):
        with patch.object(self.dev,"probe",return_value=dict(engines={"demo":"1"},ready={"demo":False})):
            with self.assertRaisesRegex(ValueError,"授权"):
                self.start()
        self.assertFalse(self.queue)
        self.assertEqual(len(self.request("view")["pool"]),2)
        self.assertEqual(self.start()["status"],"planning")

    def test_scope_lock_stale_review_retest_and_manual_production(self):
        first = self.start()
        with self.assertRaises(ValueError):
            self.request("develop",first,hosts=self.test)
        with self.assertRaises(ValueError):
            self.ctrl.issues(dict(self.ns,action="move",id=self.ids[0],revision=2,status="closed"),scoped=True)
        before = self.finish()
        self.request("comment",before,stage="tech",text="合计去重")
        with self.assertRaises(IssueConflict):
            self.request("develop",before,hosts=self.test)
        review = self.finish()
        self.assertEqual([d["version"] for d in review["docs"]],[1,1,2,2])
        with self.assertRaises(ValueError):
            self.request("develop",review,hosts=self.test+self.prod)
        run = self.request("develop",review,hosts=self.test)["active"]
        self.request("comment",run,stage="dev",text="合并重复订单")
        self.assertEqual(len(self.queue),1)
        self.assertEqual(self.finish()["status"],"coding")
        r = self.finish()
        self.assertEqual((r["status"],r["version"]),("testing","1.2.5"))
        self.assertEqual([j["env"] for j in self.ctrl.read()["jobs"][:2]],["test"]*2)
        with self.assertRaises(ValueError):
            self.release()
        accepted = self.request("accept",r)["active"]
        self.assertTrue(self.ctrl.view()["apps"][0]["accepted"])
        self.request("comment",accepted,stage="test",text="处理无数据")
        with self.assertRaises(ValueError):
            self.release()
        again = self.finish()
        self.assertEqual(again["version"],"1.2.6")
        self.request("accept",again)
        jid = self.release()
        self.ctrl.execute(jid)
        self.assertIsNone(self.request("view")["active"])
        done = self.request("history",run=again["id"])["archive"]
        self.assertEqual((done["status"],done["release"]),("published","1.3"))
        self.assertEqual(self.ctrl.db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def assert_stage(self, stage):
        page = self.ctrl.issues(dict(self.ns, action="list", status=stage), scoped=True)
        self.assertCountEqual([item["id"] for item in page["rows"]], self.ids)
        self.assertEqual(page["counts"][stage], len(self.ids))
        self.assertEqual(page["counts"]["all"], len(self.ids))

    def test_automatic_stages_partial_release_and_resume(self):
        cursor = self.ctrl.view()["issueCursor"]
        self.assert_stage("planning")
        self.start()
        self.assertGreater(self.ctrl.view()["issueCursor"], cursor)
        self.assert_stage("designing")
        review = self.finish()
        self.assert_stage("designing")
        self.request("develop", review, hosts=self.test)
        self.assert_stage("developing")
        testing = self.finish()
        self.assert_stage("testing")
        self.request("accept", testing)
        self.assert_stage("pending_release")
        jid = self.release()
        self.assert_stage("pending_release")
        deploy = self.ctrl.deploy
        def partial(job, index):
            if index == 1:
                raise ValueError("部署中断")
            return deploy(job, index)
        with patch.object(self.ctrl, "deploy", side_effect=partial):
            self.ctrl.execute(jid)
        job = m.one(self.ctrl.read()["jobs"], jid)
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["targets"][0]["status"], "success")
        self.assert_stage("pending_release")
        self.assertEqual(self.ctrl.view()["apps"][0]["pending"], [job["version"]])
        self.ctrl.execute(self.release("deploy", version=job["version"], hosts=self.prod[1:2]))
        self.assert_stage("pending_release")
        self.ctrl.execute(self.release("deploy", version=job["version"], hosts=self.prod[2:]))
        self.assert_stage("published")
        self.assertIsNone(self.request("view")["active"])
        self.assertFalse(self.ctrl.view()["apps"][0]["pending"])
        for iid in self.ids:
            issue = self.ctrl.issues(dict(self.ns, action="get", id=iid), scoped=True)
            self.assertEqual([e["after"] for e in reversed(issue["events"])],
                             ["triage","planning","designing","developing","testing","pending_release","published"])
            self.assertIn(job["version"], issue["events"][0]["note"])
            reopened = self.ctrl.issues(dict(self.ns, action="move", id=iid, revision=issue["revision"],
                                             status="triage"), scoped=True)
            self.assertEqual(reopened["status"], "triage")
            self.assertFalse(reopened["inFlow"])

    def test_release_only_requires_the_chosen_targets(self):
        self.begin()
        self.request("accept", self.finish())
        self.ctrl.execute(self.release(hosts=self.prod[:1]))
        self.assert_stage("published")

    def test_failed_build_stays_out_of_acceptance_and_retries(self):
        self.begin()
        with patch.object(self.ctrl,"compile",side_effect=ValueError("自动化测试失败")):
            failed = self.finish()
        self.assertEqual(failed["status"],"failed")
        self.assertIn("自动化测试失败",failed["error"])
        self.assertEqual(self.ctrl.read()["apps"][0]["latest"],"1.2.3")
        with self.assertRaises(ValueError):
            self.request("accept",failed)
        self.request("retry",failed)
        result = self.finish()
        self.assertEqual(result["status"],"testing")
        self.assertEqual(result["version"],"1.2.4")


class WorkerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.src = self.root/"input.tar"
        self.out = self.root/"result.tar"
        self.files = self.root/"source"
        self.files.mkdir()
        (self.files/"main.py").write_text("a=1")
        link.pack(self.files,self.src)

    def test_source_round_trip_via_worker_protocol(self):
        engine = Mock()
        def execute(task, folder):
            self.assertEqual((folder/"main.py").read_text(),"a=1")
            (folder/"main.py").write_text("a=2")
            return {"report":"待自动测试"}
        engine.execute = execute
        data, result = io.BytesIO(), io.BytesIO()
        link.send(data,dict(action="execute",task=dict(status="coding")),self.src)
        data.seek(0)
        link.serve_worker(data,result,engine)
        result.seek(0)
        self.assertEqual(link.receive(result,self.out),dict(report="待自动测试"))
        link.validate(self.out,self.root/"new")
        self.assertEqual((self.root/"new/main.py").read_text(),"a=2")
        self.assertEqual((self.files/"main.py").read_text(),"a=1")

    def test_unsafe_names_and_links_rejected(self):
        for key in (".env",".git/config","deploy/app.pem","../main.py","/abc","test/.env.local"):
            with self.assertRaises(ValueError):
                link.safe_name(key)
        with tarfile.open(self.out,"w") as tar:
            file = tarfile.TarInfo("alias")
            file.type,file.linkname = tarfile.SYMTYPE,"main.py"
            tar.addfile(file)
        with self.assertRaises(ValueError):
            link.validate(self.out)

    def test_disconnected_worker_does_not_emulate_a_team(self):
        with self.assertRaisesRegex(ValueError,"未连接"):
            link.Workstation(str(self.root/"missing")).detect()


    def test_new_git_head_preserves_published_work_or_requests_manual_merge(self):
        from development import carry_forward
        def bundle(name, content):
            (self.files/"main.py").write_text(content)
            archive = self.root/(name+".tar")
            link.pack(self.files,archive)
            return archive
        published = bundle("published","a=2")
        (self.files/"extra.py").write_text("other=3")
        changed = bundle("changed","a=1")
        combined = carry_forward(self.src,published,changed,self.root/"merge")
        link.validate(combined,self.root/"result")
        self.assertEqual((self.root/"result/main.py").read_text(),"a=2")
        self.assertEqual((self.root/"result/extra.py").read_text(),"other=3")
        with self.assertRaisesRegex(ValueError,"同时修改"):
            carry_forward(self.src,published,bundle("another","a=4"),self.root/"conflict")

    def test_real_source_and_report_bound_to_run_app_and_space(self):
        from appkeys import MANAGED
        ctrl = Controller(self.root/"demo.db")
        self.addCleanup(ctrl.db.close)
        dev = ctrl.development
        app = ctrl.read()["apps"][0]
        ns = dict(ns=app["ns"],app=app["id"])
        with ctrl.write() as state:
            state["apps"][0]["src"]["credential"] = MANAGED
        def request(action,**args):
            return dev.request(dict(ns,action=action,**args),"admin")
        team = request("allMembers",engine="demo")["members"]
        row = ctrl.issues(dict(ns, action="create",kind="feature",audience="主管",wish="导出",expected="下载",
                               requestId=str(uuid4())),scoped=True)
        pooled = request("pool",ids=[row["id"]])["pool"][0]
        dev.submit = Mock()
        def git(space,key,src,stream):
            stream.write(self.src.read_bytes())
            return "0"*40
        ctrl.keys = Mock()
        ctrl.keys.archive.side_effect = git
        def execute(task,source,output):
            self.assertEqual(source.read_bytes(),self.src.read_bytes())
            if task["status"]=="planning":
                return {"product":"设计","tech":"架构"}
            (self.files/"main.py").write_text("a=2")
            link.pack(self.files,output)
            return {"report":"已交付"}
        dev.worker.execute = execute
        run = request("plan",scope=[[row["id"],pooled["revision"]]],members=team)["active"]
        rid = run["id"]
        docs = dev.infer(run)
        revision = dev.flow.planned(rid,run["revision"],docs["product"],docs["tech"])["revision"]
        with self.assertRaises(ValueError):
            dev.download(ns["ns"],app["id"],rid)
        hosts = [i["host"] for i in m.test_instances(ctrl.read(),app)]
        work = request("develop",run=rid,revision=revision,hosts=hosts)["active"]
        report = dev.infer(work)
        self.assertEqual(report["report"],"已交付")
        ctrl.keys.archive.assert_called_once()
        for space,aid in (("other",app["id"]),("trade","other")):
            with self.assertRaises(ValueError):
                dev.download(space,aid,rid)
        archive = dev.download("trade",app["id"],rid)
        link.validate(archive,self.root/"review")
        self.assertEqual((self.root/"review/main.py").read_text(),"a=2")
        archive.chmod(0o600)
        archive.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"校验"):
            dev.download("trade",app["id"],rid)

