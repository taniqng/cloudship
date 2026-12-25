#!/usr/bin/env python3
"""One local or SSH build. stdout carries a JSON header and the artifact bytes."""
import json
import os
from pathlib import Path
import re
import shutil
import shlex
import subprocess
import sys
import tarfile
import tempfile

MAVEN = "maven:3.9-eclipse-temurin-17"
PUBLIC_LIBRARY = "public.ecr.aws/docker/library/"
OFFICIAL_IMAGES = frozenset("""
alpine amazoncorretto bash busybox caddy debian eclipse-temurin golang gradle httpd
maven nginx node openjdk php python ruby rust tomcat ubuntu
""".split())

# This is also the downloadable scripts/package. Builders are sent to remote
# machines as a single Python file, so no host-side include path is required.
PACKAGE_SCRIPT = r"""#!/bin/sh
# Cloudship package v1
set -eu
umask 077
out=
case ${1-} in
  jar|war|image) kind=$1 ;;
  docker) kind=image ;;
  *) echo "Usage: sh scripts/package jar|war|image" >&2; exit 64 ;;
esac
shift

# The worker supplies its own isolated checkout and temporary output directory.
if [ "${1-}" = --worker ]; then
  tmp=$2
  shift 2
else
  [ "$#" = 0 ] && [ "$(git rev-parse --show-toplevel)" = "$PWD" ] || exit 64
  out="$PWD/dist/cloudship"
  [ ! -L dist ] && [ ! -L "$out" ] || exit 65
  mkdir -p "$out"
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  mkdir "$tmp/src"
  git archive --format=tar -o "$tmp/repo.tar" HEAD
  tar -xf "$tmp/repo.tar" -C "$tmp/src"
  cd "$tmp/src"
fi

if [ "$kind" = image ]; then
  [ -f Dockerfile ] && [ ! -L Dockerfile ] || exit 65
  set -- docker build --pull --iidfile "$tmp/image.id" "$@" \
    --output "type=docker,dest=$tmp/image.tar" .
else
  [ -f pom.xml ] && [ ! -L pom.xml ] || exit 65
  security=$(docker info --format '{{json .SecurityOptions}}')
  case "$security" in
    *rootless*) user=0:0 ;;
    *) user="$(id -u):$(id -g)" ;;
  esac
  registry=${1-}
  if [ "$#" -gt 0 ]; then shift; fi
  set -- docker run --rm --user "$user" "$@" \
    --env "MAVEN_OPTS=-Xmx320m -XX:ActiveProcessorCount=1" --env MAVEN_CONFIG=/tmp/m2 \
    -v "$PWD:/work" -w /work "${registry}maven:3.9-eclipse-temurin-17" \
    mvn -B -Duser.home=/tmp -Dmaven.repo.local=/tmp/m2 clean verify
fi
if [ -z "${out-}" ]; then exec "$@"; fi
"$@"
if [ "$kind" = image ]; then
  mv "$tmp/image.tar" "$tmp/image.id" "$out/"
else
  set -- target/*."$kind"
  [ "$#" = 1 ] && [ ! -L target ] && [ ! -L "$1" ] && [ -f "$1" ] && [ -s "$1" ] || {
    echo "Expected a single target/*.$kind" >&2; exit 66
  }
  mv "$1" "$out/app.$kind"
fi
echo "Output: $out"
"""


def package_adapter(work):
    """An exact, versioned template opts in. Never source the checkout on the host."""
    selected = None
    for directory in ("scripts", "scrips"):
        path = work / directory / "package"
        if path.parent.is_symlink():
            continue
        if path.is_symlink():
            raise ValueError("Package script must not be a symlink")
        if not path.is_file():
            continue
        with path.open("rb") as file:
            data = file.read(2 * len(PACKAGE_SCRIPT) + 1).replace(b"\r\n", b"\n")
        if b"# Cloudship package " not in data:
            continue  # Pre-existing project-specific script. Use the legacy builder.
        if selected or data != PACKAGE_SCRIPT.encode():
            raise ValueError("Conflicting or modified package script")
        selected = str(path.relative_to(work))
    return selected


def build_context(spec):
    if "config" not in spec and "env" not in spec and "publicBuild" not in spec:
        return {}
    version = spec.get("config")
    if (spec.get("env") not in ("test", "prod") or not isinstance(version, str)
            or not re.fullmatch(r"C[1-9][0-9]{0,14}", version)):
        raise ValueError("Invalid build context")
    public = spec.get("publicBuild", {})
    if not isinstance(public, dict) or len(public)>100 or any(
            not re.fullmatch(r"BUILD_PUBLIC_[A-Z0-9_]{1,51}", k)
            or not isinstance(v, str) or not re.fullmatch(r"[A-Za-z0-9_./:@,+=%-]{0,512}", v)
            for k,v in public.items()):
        raise ValueError("Invalid public build settings")
    return {"CS_CONFIG": version, "CS_ENV": spec["env"], **public}


def official_contexts(dockerfile):
    """Use Docker's ECR Public distribution for common, literal official FROM names."""
    result = []
    stages = set()
    seen = set()
    with dockerfile.open(encoding="utf-8", errors="replace") as text:
        for line in text:
            parts = line.split()
            if len(parts) < 2 or parts[0].lower() != "from":
                continue
            names = parts[1:]
            if names[0].startswith("--platform="):
                names = names[1:]
            if not names:
                continue
            name = names[0]
            if len(names) == 3 and names[1].lower() == "as":
                stages.add(names[2].lower())
            match = re.fullmatch(r"(?:docker\.io/(?:library/)?)?([a-z0-9-]+)(:[\w.-]+)?", name)
            if (not match or match[1] not in OFFICIAL_IMAGES or name in seen
                    or name.lower() in stages):
                continue
            seen.add(name)
            image = PUBLIC_LIBRARY + match[1] + (match[2] or ":latest")
            result.extend(["--build-context", f"{name}=docker-image://{image}"])
    return result


def mark(stage):
    # One process handles exactly one build. No logs from source code leave the worker.
    global current_stage
    current_stage = stage
    print(stage, file=sys.stderr, flush=True)


current_stage = "engine"


def ai_test_command(work):
    """Use the same precedence as the AI workstation. All commands are container-only."""
    script = work / "scripts" / "cloudship-test"
    if script.is_file():
        if not any(line.strip() and not line.lstrip().startswith("#") for line in script.read_text().splitlines()):
            raise ValueError("Empty project test script")
        return ["/bin/sh", "scripts/cloudship-test"]
    if any((work / "tests").glob("test_*.py")):
        # A successful unittest invocation with zero discovered tests is not evidence.
        return ["python3", "-B", "-c",
                "import unittest; suite=unittest.defaultTestLoader.discover('tests'); "
                "r=unittest.TextTestRunner().run(suite); "
                "raise SystemExit(not (r.wasSuccessful() and r.testsRun>len(r.skipped)))"]
    package = work / "package.json"
    if package.is_file():
        command = json.loads(package.read_text()).get("scripts", {}).get("test")
        if isinstance(command, str) and command.strip():
            return ["npm", "test"]
    paths = [p for p in work.rglob("*.test.*") if p.suffix in (".js", ".mjs", ".cjs")
             and p.is_file() and "node_modules" not in p.parts]
    if not paths:
        raise ValueError("No project test suite")
    # Explicitly name the generated tests. Missing files fail instead of silently
    # vanishing from runner discovery, even when the application ignores tests.
    return ["node", "--test", *sorted("./" + p.relative_to(work).as_posix() for p in paths)]


def ai_test_build(work, dockerfile, contexts, step):
    """Test in a disposable layer. Never edit the release Dockerfile or checkout."""
    mark("ai-tests")
    if any(p.is_symlink() for p in work.rglob("*")):
        raise ValueError("AI test input must contain regular source files")
    command = ai_test_command(work)
    # The named copy is independent from the application's COPY rules. Only the
    # isolated AI source archive can use this path. Never send host directories.
    source = work.parent / "test-input"
    shutil.copytree(work, source, ignore=shutil.ignore_patterns(".dockerignore"))
    file = work.parent / "Test.Dockerfile"
    original_ignore = work / "Dockerfile.dockerignore"
    if original_ignore.is_file():
        shutil.copyfile(original_ignore, file.with_name(file.name + ".dockerignore"))
    # A fresh subdirectory makes installed runtime dependencies available from
    # the parent image but prevents an old baked-in suite from passing instead.
    key = "cs-tests-" + os.urandom(10).hex()
    extra = (f"\nWORKDIR {key}\nCOPY --from={key} / .\n"
             f"RUN --network=none {json.dumps(command)}\n")
    file.write_bytes(dockerfile.read_bytes() + extra.encode())
    step("ai-tests", "docker", "buildx", "build", "--pull", "--file", str(file),
         *contexts, "--build-context", f"{key}={source}", "--output", "type=cacheonly", ".", timeout=540)


def build(spec):
    context = build_context(spec)
    if type(spec.get("aiTest", False)) is not bool or (spec.get("aiTest") and
            (not spec.get("archiveCommit") or spec.get("env") != "test")):
        mark("ai-tests")
        raise ValueError("Invalid AI test build")
    with tempfile.TemporaryDirectory(prefix="cs-build-") as tmp:
        work = Path(tmp) / "repo"
        env = dict(os.environ)
        def step(stage, *args, cwd=work, timeout=900):
            mark(stage)
            try:
                return subprocess.run(args, cwd=cwd, check=True, timeout=timeout, env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      stdin=subprocess.DEVNULL).stdout.decode(errors="replace").strip()
            except subprocess.TimeoutExpired:
                mark("timeout")
                raise
            except subprocess.CalledProcessError as exc:
                errors = (exc.output or b"").lower()
                if exc.returncode == 137 or b"out of memory" in errors or b"exit code: 137" in errors:
                    mark("memory")
                elif any(x in errors for x in (b"failed to resolve source metadata", b"failed to pull",
                                                b"pull access denied", b"registry-1.docker.io")):
                    mark("registry")
                elif (b"cannot connect to the docker daemon" in errors
                      or (args[0] == "/bin/sh" and exc.returncode == 127)):
                    mark("engine")
                raise
            except FileNotFoundError:
                if args[0] == "docker":
                    mark("engine")
                raise

        if spec.get("archiveCommit"):
            mark("unpack")
            commit = spec["archiveCommit"]
            work.mkdir(mode=0o700)
            with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
                if not hasattr(tarfile,"data_filter"):
                    raise ValueError("Builder requires updated Python tarfile.data_filter")
                archive.extractall(work, filter="data")
            # Consume the end padding before replying on a full-duplex Unix socket.
            while sys.stdin.buffer.read(65536):
                pass
        else:
            identity = Path.home() / ".ssh" / "cloudship" / spec["credential"]
            env = dict(os.environ, GIT_TERMINAL_PROMPT="0",
                       GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "
                                       "-o IdentitiesOnly=yes -i " + shlex.quote(str(identity)))
            step("clone", "git", "clone", "--single-branch", "--depth=1", "--no-tags",
                 "--branch", spec["branch"], "--", spec["repo"], str(work), cwd=tmp, timeout=120)
            commit = step("resolve", "git", "rev-parse", "--verify", "HEAD")
            branch = step("branch", "git", "symbolic-ref", "--short", "HEAD")
            if branch != spec["branch"]:
                raise ValueError("Expected a branch, not a tag")
            shutil.rmtree(work / ".git")
        metadata = {"commit": commit}
        kind = spec["kind"]
        use_ecr = env.get("CLOUDSHIP_OFFICIAL_ECR") == "1"
        # Only explicitly public inputs can reach repository build code. Pass names,
        # not key/value pairs, to the Docker CLI. No .env files in the checkout.
        env.update(context)
        flag = "--build-arg" if kind == "image" else "--env"
        options = [part for k in sorted(spec.get("publicBuild", {})) for part in (flag, k)]
        mark("package-script")
        adapter = package_adapter(work)
        if adapter:
            # Execute only the trusted template, even if the checkout changes after validation.
            env = {k: env[k] for k in ("HOME", "PATH", "TMPDIR", "XDG_RUNTIME_DIR",
                                       "DOCKER_HOST", "DOCKER_CONFIG") if k in env}
            # Relative PATH entries would let a checkout supply its own docker binary.
            env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                           if os.path.isabs(p)) or os.defpath
            env.update(context)
            package_command = ["/bin/sh", "-c", PACKAGE_SCRIPT, adapter, kind, "--worker", tmp]
        if kind == "image":
            mark("dockerfile")
            dockerfile = work / "Dockerfile"
            if dockerfile.is_symlink() or not dockerfile.is_file():
                raise ValueError("Missing Dockerfile")
            iid = Path(tmp) / "image.id"
            artifact = Path(tmp) / "image.tar"
            contexts = (official_contexts(dockerfile) if use_ecr else []) + options
            if spec.get("aiTest"):
                ai_test_build(work, dockerfile, contexts, step)
            if adapter:
                step("docker-build", *package_command, *contexts)
            else:
                step("docker-build", "docker", "build", "--pull", "--iidfile", str(iid),
                     *contexts, "--output", f"type=docker,dest={artifact}", ".")
            metadata["image"] = iid.read_text().strip()
        else:
            mark("pom")
            if kind not in ("jar", "war") or not (work / "pom.xml").is_file():
                raise ValueError("Invalid Maven project")
            registry = PUBLIC_LIBRARY if use_ecr else ""
            if adapter:
                step("maven-verify", *package_command, registry, *options)
            else:
                security = step("engine", "docker", "info", "--format", "{{json .SecurityOptions}}", timeout=20)
                # Root inside a rootless user namespace maps to the unprivileged build account.
                user = "0:0" if "rootless" in security else f"{os.getuid()}:{os.getgid()}"
                step("maven-verify", "docker", "run", "--rm", "--user", user, *options,
                     "--env", "MAVEN_OPTS=-Xmx320m -XX:ActiveProcessorCount=1",
                     "--env", "MAVEN_CONFIG=/tmp/m2", "-v", f"{work}:/work", "-w", "/work",
                     registry + MAVEN, "mvn", "-B", "-Duser.home=/tmp", "-Dmaven.repo.local=/tmp/m2",
                     "clean", "verify")
            mark("maven-artifact")
            files = list((work / "target").glob("*." + kind))
            if (len(files) != 1 or not files[0].is_file() or files[0].is_symlink()
                    or (work / "target").is_symlink() or work.resolve() not in files[0].resolve().parents):
                raise ValueError("Exactly one local build result required")
            artifact = files[0]
        metadata["size"] = artifact.stat().st_size
        print(json.dumps(metadata), flush=True)
        with artifact.open("rb") as f:
            shutil.copyfileobj(f, sys.stdout.buffer, 1024 * 1024)


def run_build(spec):
    try:
        build(spec)
    except Exception:
        sys.exit(1)


def worker():
    """Socket-activated service. No remote commands, host paths or Git URLs accepted."""
    os.environ["DOCKER_HOST"] = f"unix:///run/user/{os.getuid()}/docker.sock"
    try:
        line = sys.stdin.buffer.readline(65536)
        request = json.loads(line)
        if (not line.endswith(b"\n") or not isinstance(request, dict)
                or set(request) - {"kind", "archiveCommit", "config", "env", "publicBuild", "aiTest"}
                or request["kind"] not in ("image", "war", "jar")
                or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", request["archiveCommit"])):
            raise ValueError("Invalid build request")
        build(request)
    except Exception:
        print(json.dumps({"error": current_stage}), flush=True)
        sys.exit(1)


if __name__ == "__main__" and len(sys.argv) == 2:
    if sys.argv[1] == "--worker":
        worker()
    else:
        run_build(json.loads(sys.argv[1]))
