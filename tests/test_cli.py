"""Black-box tests of the exact downloaded CLI with a synthetic project."""
import json
import zipfile
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import builder
import cloudship_cli
from server import cli_download


class AppCli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.program = cli_download()
        (self.cwd/"cloudship.py").write_bytes(self.program)

    def cli(self, *args, data="", success=True):
        result = subprocess.run([sys.executable, "-I", "-B", "cloudship.py", *args],
                                cwd=self.cwd, text=True, input=data, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
        return result.stdout + result.stderr

    def test_download_and_prompts(self):
        for excluded in (b"CONTEXT", b"git@", b"job-delivery", b"trade/order-api", b"configs/prod"):
            self.assertNotIn(excluded, self.program)
        compile(self.program,"generic","exec")
        prompts = cloudship_cli.prompts()
        self.assertEqual(set(prompts), {"auto", "jar", "war", "image", "config"})
        self.assertEqual(self.cli("prompt"),prompts["auto"]+"\n")
        self.assertEqual((Path(builder.__file__).parent/"docs/cloudship-ai.md").read_text(),self.cli("prompt"))
        for kind, prompt in prompts.items():
            self.assertEqual(self.cli("prompt",kind), prompt + "\n")
            for text in ("CS_DIGEST", "CS_CONFIG", "SERVER_PORT", "JSON Lines", "CHATGPT_API_KEY",
                         "scripts/config show", "scripts/config check", "CS_CONFIG_KEYS", "BUILD_PUBLIC_",
                         "defaults.json", "运行进程", "私密", "sh scripts/package "):
                self.assertIn(text, prompt)
            self.assertNotIn("当前配置",prompt)
            self.assertNotIn("8080",prompt)
            script = prompt.split("```sh\n")[1].split("```")[0]
            self.assertEqual(script, builder.PACKAGE_SCRIPT)
            for name,file in (("jar","app.jar"),("war","app.war"),("image","image.tar")):
                self.assertEqual("dist/cloudship/"+file in prompt, kind in ("auto","config",name))
            if kind in cloudship_cli.KINDS:
                self.assertIn("sh scripts/package " + kind, prompt)

    def test_config_example_runs_and_matches_every_prompt(self):
        self.cli("config","example")
        path = self.cwd/"cloudship-config.zip"
        self.assertEqual(path.read_bytes(), cloudship_cli.config_example_zip())
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()), {"cloudship-config/"+k for k in
                                                 ("README.md","resolve_config.py","test_resolve.py",
                                                  "scripts/cloudship-config","config/cloudship-import.json")})
            z.extractall(self.cwd)
        subprocess.run([sys.executable, "-B", "test_resolve.py"], cwd=self.cwd/"cloudship-config",
                       capture_output=True, check=True)
        for prompt in cloudship_cli.prompts().values():
            self.assertIn(cloudship_cli.CONFIG_SCRIPT, prompt)
            self.assertIn(cloudship_cli.ADAPTER, prompt)
            self.assertIn("项目本地配置", prompt)
            self.assertIn("模拟合并", prompt)
            for stale in ("cloudship.json", "VS Code", "scripts/config edit", "APP_CONFIG_FILE"):
                self.assertNotIn(stale, prompt)
        path.write_bytes(b"keep me")
        self.assertIn("未覆盖", self.cli("config","example",success=False))
        self.assertEqual(path.read_bytes(), b"keep me")

    def test_complete_guide_is_one_consistent_prompt(self):
        result = self.cli("prompt","all")
        self.assertEqual(result,self.cli("prompt"))
        self.assertEqual(result,self.cli("prompt","auto"))
        self.assertEqual(result.count("# Cloudship package v1"),1)
        self.assertEqual(result.count("## 通用配置与环境配置"),1)
        for name in ("jar","war","image"):
            self.assertIn("sh scripts/package "+name,result)
        for word in ("GitHub 代码 + 数据库 + 云舟配置", "db/migrations/", "db/seeds/",
                     "云舟通用配置", "云舟当前环境配置", "CS_CONFIG_KEYS",
                     "CHATGPT_API_KEY", "环境对比", "scripts/preflight",
                     "scripts/verify-clean", "docs/release-checklist.md", "空缓存", "空库",
                     "正式环境", "dist/cloudship/image.id", "SHA-256", "应用回滚"):
            self.assertIn(word,result)
        self.assertNotIn("本次只实现",result)

    def test_idempotent_cli_and_real_git_check(self):
        def git(*args):
            subprocess.run(["git","-c","user.name=demo","-c","user.email=demo@example.invalid",
                            "-c","commit.gpgsign=false",*args],cwd=self.cwd,capture_output=True,check=True)
        git("init")
        package = self.cwd / "scripts/package"
        for kind in ("image","war","jar"):
            self.cli("init",kind)
            self.assertEqual(package.read_bytes(),builder.PACKAGE_SCRIPT.encode())
            self.cli("check",kind,success=False)
        for path in ("Dockerfile",".dockerignore","pom.xml"):
            (self.cwd/path).write_text("example\n")
        git("add","scripts/package","Dockerfile",".dockerignore","pom.xml")
        git("commit","-m","Example")
        for kind in ("image","war","jar"):
            self.cli("check",kind)
        package.write_text("do not overwrite")
        self.cli("init","jar",success=False)
        self.assertEqual(package.read_text(),"do not overwrite")

    def test_config_init_is_idempotent(self):
        self.cli("config","init")
        script = self.cwd / cloudship_cli.CONFIG_SCRIPT_PATH
        manifest = self.cwd / cloudship_cli.CONFIG_DATA_PATH
        self.assertEqual(script.read_text(),cloudship_cli.CONFIG_SCRIPT)
        self.assertEqual(set(json.loads(manifest.read_text())),{"test","prod","common"})
        manifest.write_text(json.dumps(cloudship_cli.CONFIG_EXAMPLE))
        self.cli("config","init")
        for scope,section in cloudship_cli.CONFIG_EXAMPLE.items():
            result = subprocess.check_output([sys.executable,"-I","-B",str(script),scope])
            self.assertEqual(json.loads(result),dict(scope=scope,**section))
        script.write_text("custom")
        self.cli("config","init",success=False)
        self.assertEqual(script.read_text(),"custom")

    def test_private_and_log_checks_are_offline(self):
        path = self.cwd/".env.local"
        secret = "dummy#value=123"
        path.write_text("\ufeff# demo\nDB_PASSWORD='"+secret+"'\nA=\n")
        out = self.cli("config","check","--file",path.name)
        self.assertIn("DB_PASSWORD",out)
        self.assertNotIn(secret,out)
        for line in ["A=1\nA="+secret,"ENV="+secret,"CS_CONFIG="+secret,"INVALID "+secret,"A='"+secret]:
            path.write_text(line)
            out = self.cli("config","check","--file",path.name,success=False)
            self.assertNotIn(secret,out)
        row = dict(timestamp="2026-01-01T14:00:00.123Z", level="INFO", service="order-api",
                   env="test",version="1.2.3",config="C3",message="ready")
        self.cli("logs","check",data=json.dumps(row))
        self.cli("logs","check",data=json.dumps(dict(row, service="different")))
        for data in ["",secret,json.dumps(dict(row, service="",message=secret)),
                     json.dumps(dict(row,trace_id="0"*32)),json.dumps(dict(row,level="oops"))]:
            out = self.cli("logs","check",data=data,success=False)
            self.assertNotIn(secret,out)
