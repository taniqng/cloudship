"""Use an ephemeral local Git repository and stub only Docker's build calls."""
from pathlib import Path
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import builder


class GitIntegration(unittest.TestCase):
    def test_pulls_fresh_head_on_every_build(self):
        with tempfile.TemporaryDirectory() as temp:
            repo=Path(temp)
            def git(*args):
                return subprocess.check_output(["git", "-c","user.name=Cloudship Tests",
                    "-c","user.email=test@example.invalid","-c","commit.gpgsign=false",
                    *args],cwd=repo,stderr=subprocess.STDOUT).decode().strip()
            git("init","-b","main")
            (repo/"Dockerfile").write_text("FROM scratch\nCOPY value /value\n")
            real_run=subprocess.run
            def run(args,**kwargs):
                if args[0]!="docker":
                    return real_run(args,**kwargs)
                if args[1]=="build":
                    self.assertFalse((kwargs["cwd"]/".git").exists())
                    Path(args[args.index("--iidfile")+1]).write_text("sha256:"+"1"*64)
                    out = args[args.index("--output")+1].split("dest=")[1]
                    Path(out).write_bytes((kwargs["cwd"]/"value").read_bytes())
                return subprocess.CompletedProcess(args,0,b"")
            for text in ["first","second"]:
                (repo/"value").write_text(text)
                git("add","value","Dockerfile")
                git("commit","-m",text)
                out=io.TextIOWrapper(io.BytesIO(),encoding="utf8")
                with patch("builder.subprocess.run",side_effect=run),patch("sys.stdout",out),patch("sys.stderr",io.StringIO()):
                    builder.build(dict(repo=repo.as_uri(),branch="main",credential="test",kind="image"))
                    data,artifact=out.buffer.getvalue().split(b"\n",1)
                self.assertEqual(json.loads(data)["commit"],git("rev-parse","HEAD"))
                self.assertEqual(artifact,text.encode())
                out.close()


class LocalBuild(unittest.TestCase):
    @unittest.skipUnless(hasattr(tarfile, "data_filter"), "Requires updated Python tarfile filters")
    def test_local_execution_and_isolated_worker(self):
        import os
        import remote
        import socket
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            address = str(root / "ci.sock")
            docker = root / "docker"
            docker.write_text("""#!/bin/sh
set -eu
case "$1" in
 build) printf 'sha256:%064d' 1 > "$4"; cat example > "${6#type=docker,dest=}" ;;
 *) exit 1 ;;
esac
""")
            docker.chmod(0o700)
            spec = {"kind":"image","archiveCommit":"d"*40}
            def prepare(with_dockerfile):
                data = tempfile.TemporaryFile()
                with tarfile.open(fileobj=data, mode="w") as archive:
                    for name, content in [("Dockerfile",b"FROM scratch"),("example",b"artifact")]:
                        if name=="Dockerfile" and not with_dockerfile:
                            continue
                        member = tarfile.TarInfo(name)
                        member.size = len(content)
                        archive.addfile(member, io.BytesIO(content))
                data.seek(0)
                return data
            def serve(listener):
                conn, _ = listener.accept()
                with conn:
                    return subprocess.run([sys.executable,"-B",builder.__file__,"--worker"],
                                          stdin=conn,stdout=conn,stderr=subprocess.PIPE,timeout=12)
            with patch.dict(os.environ,{"PATH":folder+os.pathsep+os.environ["PATH"],
                                        "CLOUDSHIP_BUILD_SOCKET":""}):
                for via_socket, has_dockerfile in [(False,True),(True,True),(True,False)]:
                    with prepare(has_dockerfile) as stream, tempfile.TemporaryFile() as output:
                        if via_socket:
                            os.environ["CLOUDSHIP_BUILD_SOCKET"]=address
                            with socket.socket(socket.AF_UNIX) as listener, ThreadPoolExecutor(1) as pool:
                                listener.bind(address)
                                listener.listen(1)
                                listener.settimeout(10)
                                worker=pool.submit(serve,listener)
                                remote.run_builder({"builder":""},spec,stream,output)
                                self.assertEqual(worker.result().returncode,0 if has_dockerfile else 1)
                                Path(address).unlink()
                        else:
                            remote.run_builder({},spec,stream,output)
                        output.seek(0)
                        header=json.loads(output.readline())
                        if has_dockerfile:
                            self.assertEqual(header["commit"],spec["archiveCommit"])
                            self.assertEqual(output.read(),b"artifact")
                        else:
                            self.assertEqual(header,{"error":"dockerfile"})

    def test_explicit_remote_never_falls_back_to_local(self):
        import os
        import remote
        with patch.dict(os.environ,{"CLOUDSHIP_BUILD_SOCKET":"/does/not/exist"}):
            with patch("remote.subprocess.run",return_value=subprocess.CompletedProcess([],1,b"",b"")) as run:
                with self.assertRaisesRegex(ValueError,"SSH"):
                    remote.run_builder({"builder":"ci-linux"},{"kind":"image"},None,None)
                self.assertEqual(run.call_count,1)
                self.assertEqual(run.call_args.args[0][0],"ssh")

    def test_official_contexts_preserve_custom_sources_and_stage_names(self):
        with tempfile.TemporaryDirectory() as folder:
            dockerfile=Path(folder)/"Dockerfile"
            dockerfile.write_text("FROM --platform=$BUILDPLATFORM node:22 AS alpine\n"
                                  "FROM alpine\nFROM registry.internal/private/web:current\n"
                                  "FROM python@sha256:"+"d"*64+"\nFROM scratch\nFROM nginx:alpine")
            self.assertEqual(builder.official_contexts(dockerfile),[
                "--build-context","node:22=docker-image://public.ecr.aws/docker/library/node:22",
                "--build-context","nginx:alpine=docker-image://public.ecr.aws/docker/library/nginx:alpine"])

    def test_runner_accepts_matching_manifest_or_config(self):
        import runner
        import hashlib
        config = "sha256:" + "a"*64
        meta = json.dumps({"config":{"digest":config}}).encode()
        digest = hashlib.sha256(meta).hexdigest()
        index = json.dumps({"manifests":[{"digest":"sha256:"+digest}]}).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"image.tar"
            with tarfile.open(path,"w") as tar:
                for name,data in [("index.json",index),("blobs/sha256/"+digest,meta)]:
                    info=tarfile.TarInfo(name)
                    info.size=len(data)
                    tar.addfile(info,io.BytesIO(data))
            with patch("runner.command",side_effect=["loaded",config]):
                self.assertEqual(runner.import_image(path,config),config)
            with patch("runner.command",side_effect=["loaded","","sha256:"+digest]):
                self.assertEqual(runner.import_image(path,config),"sha256:"+digest)
            with patch("runner.command",side_effect=["loaded",""]):
                with self.assertRaisesRegex(RuntimeError,"mismatch"):
                    runner.import_image(path,"sha256:"+"b"*64)


class AutomatedTestBuild(unittest.TestCase):
    def test_runner_selection_and_mandatory_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "No project test"):
                builder.ai_test_command(root)
            (root / "new.test.mjs").write_text("import assert from 'node:assert'")
            self.assertEqual(builder.ai_test_command(root), ["node", "--test", "./new.test.mjs"])
            (root / "package.json").write_text('{"scripts":{"test":"custom-test"}}')
            self.assertEqual(builder.ai_test_command(root), ["npm", "test"])
            (root / "tests").mkdir()
            (root / "tests/test_feature.py").write_text("# empty")
            cmd = builder.ai_test_command(root)
            self.assertEqual(cmd[:3], ["python3", "-B", "-c"])
            self.assertIn("r.testsRun>len(r.skipped)", cmd[3])
            (root / "scripts").mkdir()
            script = root / "scripts/cloudship-test"
            script.write_text("#!/bin/sh\n# no tests\n")
            with self.assertRaisesRegex(ValueError, "Empty"):
                builder.ai_test_command(root)
            script.write_text("set -eu\nnode --test\n")
            self.assertEqual(builder.ai_test_command(root), ["/bin/sh", "scripts/cloudship-test"])

    def test_test_source_is_separate_and_not_filtered_by_dockerignore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "checkout"
            root.mkdir()
            (root / ".dockerignore").write_text("**/*.test.js\n")
            (root / "Dockerfile.dockerignore").write_text("tests\n")
            (root / "Dockerfile").write_text("FROM node:22\nWORKDIR /opt/service\nCOPY . .")
            (root / "tests").mkdir()
            (root / "tests/api.test.js").write_text("assert.ok(true)")
            def snapshot():
                return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            original = snapshot()
            with patch("sys.stderr", io.StringIO()), patch("builder.subprocess.run") as process, \
                    patch("builder.build") as step:
                builder.ai_test_build(root, root / "Dockerfile", ["--build-arg", "BUILD_PUBLIC_LEVEL"], step)
                process.assert_not_called()
            args = step.call_args.args
            self.assertEqual(args[:4], ("ai-tests", "docker", "buildx", "build"))
            self.assertIn("type=cacheonly", args)
            self.assertIn("BUILD_PUBLIC_LEVEL", args)
            self.assertNotIn("--iidfile", args)
            file = Path(args[args.index("--file")+1])
            self.assertEqual(file.parent, root.parent)
            source = args[args.index("--build-context")+1]
            key, path = source.split("=", 1)
            self.assertIn(f"COPY --from={key} / .", file.read_text())
            self.assertIn('RUN --network=none ["node", "--test", "./tests/api.test.js"]', file.read_text())
            self.assertFalse((Path(path) / ".dockerignore").exists())
            self.assertEqual((Path(path) / "tests/api.test.js").read_text(), "assert.ok(true)")
            self.assertEqual(Path(str(file)+".dockerignore").read_text(), "tests\n")
            self.assertEqual(snapshot(), original)

    def test_worker_only_accepts_boolean_for_isolated_test_archive(self):
        spec = dict(kind="image", aiTest=True, archiveCommit="c"*40, config="C1", env="test")
        with patch("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(spec).encode()+b"\n"))), \
                patch("builder.build") as build:
            builder.worker()
            build.assert_called_once_with(spec)
        with patch("sys.stderr", io.StringIO()):
            for overrides in (dict(aiTest=1), dict(aiTest="false"), dict(env="prod"), dict(archiveCommit=None)):
                with self.assertRaisesRegex(ValueError, "Invalid AI test"):
                    builder.build(dict(spec, **overrides))

    @unittest.skipUnless(hasattr(tarfile, "data_filter"), "Requires patched Python tarfile")
    def test_failed_tests_prevent_artifact_and_success_does_not_change_release_build(self):
        # Exercise both legacy Dockerfile and versioned package-script paths.
        for adapter in (False, True):
            for succeeds in (True, False):
                with self.subTest(adapter=adapter, succeeds=succeeds):
                    spec = dict(kind="image", aiTest=True, archiveCommit="c"*40, config="C1", env="test")
                    data = io.BytesIO()
                    files = {"Dockerfile":b"FROM python:3.12\nCOPY . /app\n", ".dockerignore":b"tests\n",
                             "tests/test_one.py":b"import unittest\n"}
                    if adapter:
                        files["scripts/package"] = builder.PACKAGE_SCRIPT.encode()
                    with tarfile.open(fileobj=data, mode="w") as archive:
                        for name, body in files.items():
                            item = tarfile.TarInfo(name)
                            item.size = len(body)
                            archive.addfile(item, io.BytesIO(body))
                    data.seek(0)
                    out = io.TextIOWrapper(io.BytesIO())
                    def invoke(args, **kwargs):
                        self.assertEqual((kwargs["cwd"]/"Dockerfile").read_bytes(), files["Dockerfile"])
                        if args[:3] == ("docker","buildx","build"):
                            if not succeeds:
                                raise subprocess.CalledProcessError(1, args, b"unittest failed")
                        else:
                            self.assertFalse(any("Test.Dockerfile" in a for a in args))
                            self.assertFalse(any("test-input" in a for a in args))
                            if adapter:
                                self.assertEqual(args[:3], ("/bin/sh", "-c", builder.PACKAGE_SCRIPT))
                            else:
                                self.assertEqual(args[:2], ("docker","build"))
                            root = kwargs["cwd"].parent
                            (root / "image.id").write_text("sha256:"+"1"*64)
                            (root / "image.tar").write_bytes(b"untouched")
                        return subprocess.CompletedProcess(args, 0, b"")
                    with patch("sys.stdin", io.TextIOWrapper(data)), patch("sys.stdout", out), \
                            patch("sys.stderr", io.StringIO()), patch("builder.subprocess.run", side_effect=invoke) as run:
                        if succeeds:
                            builder.build(spec)
                            self.assertEqual(run.call_count, 2)
                            self.assertEqual(out.buffer.getvalue().split(b"\n",1)[1], b"untouched")
                        else:
                            with self.assertRaises(subprocess.CalledProcessError):
                                builder.build(spec)
                            self.assertEqual(run.call_count, 1)
                            self.assertEqual(builder.current_stage, "ai-tests")
                            self.assertFalse(out.buffer.getvalue())
                    out.close()
