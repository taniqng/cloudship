"""Exercise the distributed script and the actual worker, stubbing only Docker."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

import builder

DOCKER = """#!/bin/sh
set -eu
test ! -e .git
test ! -e .env
test "$(cat source)" = committed
if [ -e worker ]; then
  test "$CS_CONFIG" = C17
  test "$CS_ENV" = prod
  test -z "${PRIVATE_TEST_VALUE-}"
  test -z "${GIT_SSH_COMMAND-}"
  if [ "${BUILD_PUBLIC_FEATURE-}" = "enabled" ]; then
    case "$*" in
      info*|*"--env BUILD_PUBLIC_FEATURE"*|*"--build-arg BUILD_PUBLIC_FEATURE"*) ;;
      *) exit 7 ;;
    esac
  fi
  case "$*" in
    info*|*public.ecr.aws/docker/library/*) ;;
    *) exit 3 ;;
  esac
fi
case "$1" in
  info) echo rootless ;;
  run)
    case "$*" in
      *"--user 0:0"*"maven:3.9-eclipse-temurin-17"*"clean verify") ;;
      *) exit 4 ;;
    esac
    mkdir -p target
    printf jar >target/app-1.jar
    printf war >target/app-1.war
    if [ -e duplicate ]; then printf duplicate >target/extra.jar; fi ;;
  build)
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --iidfile) printf 'sha256:%064d' 1 >"$2" ;;
        --output) printf image >"${2#type=docker,dest=}" ;;
      esac
      shift
    done ;;
  *) exit 5 ;;
esac
"""


class Package(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        docker = root / "docker"
        docker.write_text(DOCKER)
        docker.chmod(0o700)
        self.env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                        PRIVATE_TEST_VALUE="redacted", CLOUDSHIP_OFFICIAL_ECR="1")
        self.repo = root / "my project"
        self.script = self.repo / "scripts" / "package"
        self.script.parent.mkdir(parents=True)
        self.script.write_text(builder.PACKAGE_SCRIPT)

    def test_template(self):
        path = Path(builder.__file__).parent / "scripts" / "package"
        self.assertEqual(path.read_bytes(), builder.PACKAGE_SCRIPT.encode())
        self.assertEqual(builder.package_adapter(self.repo), "scripts/package")
        alias = self.repo / "scrips" / "package"
        alias.parent.mkdir()
        alias.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        with self.assertRaises(ValueError):
            builder.package_adapter(self.repo)
        self.script.write_text("echo project-specific")
        self.assertEqual(builder.package_adapter(self.repo), "scrips/package")
        alias.unlink()
        self.assertIsNone(builder.package_adapter(self.repo))
        alias.symlink_to(self.script)
        with self.assertRaises(ValueError):
            builder.package_adapter(self.repo)

    def test_local_builds_only_committed_sources(self):
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Tests", "-c", "user.email=test@example.invalid",
                            "-c", "commit.gpgsign=false", *args], cwd=self.repo,
                           check=True, capture_output=True)

        git("init")
        (self.repo / "source").write_text("committed")
        (self.repo / "Dockerfile").write_text("FROM node:22")
        (self.repo / "pom.xml").write_text("<project/>")
        git("add", "source", "Dockerfile", "pom.xml", "scripts")
        git("commit", "-m", "demo")
        (self.repo / "source").write_text("uncommitted")
        (self.repo / ".env").write_text("PRIVATE_TEST_VALUE=redacted")
        out = self.repo / "dist" / "cloudship"
        for kind in ("jar", "war", "image", "docker"):
            subprocess.run(["sh", "scripts/package", kind], cwd=self.repo, env=self.env,
                           check=True, capture_output=True)
            if kind in ("image", "docker"):
                self.assertEqual((out / "image.tar").read_bytes(), b"image")
                self.assertTrue((out / "image.id").read_text().startswith("sha256:"))
            else:
                self.assertEqual((out / ("app." + kind)).read_text(), kind)

    def worker(self, kind="image", script=builder.PACKAGE_SCRIPT, duplicate=False, **extra):
        request = dict(kind=kind, archiveCommit="a"*40, env="prod", config="C17")
        request.update(extra)
        data = io.BytesIO()
        files = {"source":"committed", "pom.xml":"<project/>", "Dockerfile":"FROM node:22",
                 "scrips/package":script, "worker":""}
        if duplicate:
            files["duplicate"] = ""
        with tarfile.open(fileobj=data, mode="w") as archive:
            for name, content in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(content.encode())
                archive.addfile(info, io.BytesIO(content.encode()))
        return subprocess.run([sys.executable, "-I", "-B", builder.__file__, "--worker"],
                              input=json.dumps(request).encode() + b"\n" + data.getvalue(),
                              timeout=20, env=self.env, capture_output=True)

    @unittest.skipUnless(hasattr(tarfile, "data_filter"), "Requires patched Python tarfile")
    def test_worker_runs_each_kind_with_metadata_only(self):
        for kind in ("jar", "war", "image"):
            result = self.worker(kind, publicBuild={"BUILD_PUBLIC_FEATURE":"enabled"})
            self.assertEqual(result.returncode, 0, result.stderr)
            header, artifact = result.stdout.split(b"\n", 1)
            self.assertEqual(json.loads(header)["size"], len(artifact))
            self.assertEqual(artifact, kind.encode())
            self.assertNotIn(b"redacted", result.stdout + result.stderr)

    @unittest.skipUnless(hasattr(tarfile, "data_filter"), "Requires patched Python tarfile")
    def test_worker_rejects_malformed_scripts_artifacts_and_config_values(self):
        modified = self.worker(script=builder.PACKAGE_SCRIPT + "echo modified\n")
        self.assertEqual(json.loads(modified.stdout)["error"], "package-script")
        multiple = self.worker("jar", duplicate=True)
        self.assertEqual(json.loads(multiple.stdout)["error"], "maven-artifact")
        for invalid in ({"config":"C0"}, {"env":"stage"}, {"publicBuild":{"DB_PASSWORD":"redacted"}}, {"values":{"DB_PASSWORD":"redacted"}}):
            result = self.worker(**invalid)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b"redacted", result.stdout + result.stderr)
