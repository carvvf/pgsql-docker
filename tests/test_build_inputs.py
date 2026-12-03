"""Exercise build provenance and major-version guards without Docker or a network."""

import json
import os
import subprocess
import re
import shutil
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# The Ubuntu release is read from its source, so the tests follow a change of it.
UBUNTU_SERIES = re.search(
    r"^UBUNTU_SERIES='([^']+)'$",
    (REPO_ROOT / "tools" / "lib" / "build_inputs.sh").read_text(encoding="utf-8"),
    re.MULTILINE,
).group(1)
# The next LTS release, two years later: what a move to another release edits UBUNTU_SERIES to.
NEXT_UBUNTU_SERIES = f"{int(UBUNTU_SERIES.split('.')[0]) + 2}.04"
# The newest PostgreSQL major, which a build selects when none is requested, is read from
# its source in the same way.
POSTGRES_MAJOR = re.search(
    r"^POSTGRES_NEWEST_MAJOR='([0-9]+)'$",
    (REPO_ROOT / "tools" / "lib" / "build_inputs.sh").read_text(encoding="utf-8"),
    re.MULTILINE,
).group(1)
NEXT_MAJOR = str(int(POSTGRES_MAJOR) + 1)
# The oldest supported major, which a new newest major does not move.
OLDEST_MAJOR = re.search(
    r"^POSTGRES_OLDEST_MAJOR='([0-9]+)'$",
    (REPO_ROOT / "tools" / "lib" / "build_inputs.sh").read_text(encoding="utf-8"),
    re.MULTILINE,
).group(1)
POSTGRES_DIGEST = "sha256:" + "a" * 64
UBUNTU_DIGEST = "sha256:" + "b" * 64
SOURCE_COMMIT = "c" * 40
GOSU_COMMIT = "d" * 40
ENTRYPOINT_COMMIT = "e" * 40
GO_SHA256 = "1" * 64
GO_PREVIOUS_SHA256 = "2" * 64


def go_release(version, sha256, stable=True):
    return {
        "version": "go" + version,
        "stable": stable,
        "files": [
            {"os": "", "arch": "", "kind": "source", "sha256": "9" * 64},
            {"os": "linux", "arch": "arm64", "kind": "archive", "sha256": "8" * 64},
            {"os": "linux", "arch": "amd64", "kind": "installer", "sha256": "7" * 64},
            {"os": "linux", "arch": "amd64", "kind": "archive", "sha256": sha256},
        ],
    }


# Unordered on purpose: 1.27.10 must win over 1.27.9 numerically, while newer
# minors and unstable releases are never selected.
GO_RELEASES = [
    go_release("1.28.0", "3" * 64),
    go_release("1.27.9", GO_PREVIOUS_SHA256),
    go_release("1.27.11", "4" * 64, stable=False),
    go_release("1.27.10", GO_SHA256),
    go_release("1.27rc1", "5" * 64, stable=False),
]
INPUT_NAMES = (
    "POSTGRES_UPSTREAM_REF",
    "POSTGRES_UPSTREAM_VERSION",
    "POSTGRES_UPSTREAM_DIGEST",
    "POSTGRES_SOURCE_REF",
    "POSTGRES_SOURCE_REVISION",
    "GOSU_SOURCE_REF",
    "GOSU_SOURCE_REVISION",
    "GO_TOOLCHAIN_VERSION",
    "GO_TOOLCHAIN_SHA256",
    "ENTRYPOINT_SOURCE_COMMIT",
    "UBUNTU_BASE_IMAGE",
    "UBUNTU_BASE_DIGEST",
    "POSTGRES_MAJOR",
    "PG_MAJOR",
    "IMAGE_REF",
)

TOOL_STUB = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

state = json.loads(os.environ["BUILD_INPUT_TEST_STATE"])
tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["BUILD_INPUT_TEST_CALLS"], "a", encoding="utf-8") as log:
    log.write(json.dumps([tool, *args]) + "\n")
if tool == "curl":
    if state.get("curl_status"):
        sys.exit(state["curl_status"])
    print(json.dumps(state["go_releases"]))
elif tool == "git":
    repository = next(arg for arg in args if arg.startswith("https://"))
    if repository == "https://github.com/docker-library/postgres.git":
        print(state["entrypoint_commit"] + "\trefs/heads/master")
    else:
        key = "postgres" if repository == "https://github.com/postgres/postgres.git" else "gosu"
        if state.get("missing_tag") == key:
            sys.exit(2)
        tag = "REL_" + state["version"].replace(".", "_") if key == "postgres" else "1.19"
        commit = state[key + "_commit"]
        if state["annotated"]:
            print("f" * 40 + "\trefs/tags/" + tag)
            print(commit + "\trefs/tags/" + tag + "^{}")
        else:
            print(commit + "\trefs/tags/" + tag)
elif args[0] == "pull":
    sys.exit(state.get("pull_status", 0))
elif args[:2] == ["image", "inspect"]:
    is_postgres = args[2].startswith("postgres")
    if "RepoDigests" in args[-1]:
        repo = "postgres" if is_postgres else "ubuntu"
        digest = state["postgres_digest"] if is_postgres else state["ubuntu_digest"]
        print(repo + "@" + digest)
    elif is_postgres:
        print("PG_VERSION=" + state["version"] + "-1.pgdg12+2")
        print("PG_MAJOR=" + state["major"])
        print("GOSU_VERSION=" + state["gosu_version"])
    else:
        print(state["ubuntu_version"])
elif args[0] != "build":
    sys.exit("Unexpected tool invocation: " + repr(args))
'''


class BuildInputTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.root = Path(self.workspace.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir(mode=0o775)
        for name in ("docker", "git", "curl"):
            tool = self.bin_dir / name
            tool.write_text(TOOL_STUB, encoding="utf-8")
            tool.chmod(0o775)
        self.calls_path = self.root / "calls.jsonl"
        self.state = {
            "version": POSTGRES_MAJOR + ".6",
            "major": POSTGRES_MAJOR,
            "gosu_version": "1.19",
            "ubuntu_version": UBUNTU_SERIES,
            "postgres_digest": POSTGRES_DIGEST,
            "ubuntu_digest": UBUNTU_DIGEST,
            "postgres_commit": SOURCE_COMMIT,
            "gosu_commit": GOSU_COMMIT,
            "entrypoint_commit": ENTRYPOINT_COMMIT,
            "annotated": True,
            "go_releases": GO_RELEASES,
        }

    def invoke(self, entrypoint="resolve_build_inputs.sh", tools_dir=REPO_ROOT / "tools", **inputs):
        env = {key: value for key, value in os.environ.items() if key not in INPUT_NAMES}
        env.update(inputs)
        env["PATH"] = str(self.bin_dir) + os.pathsep + env["PATH"]
        env["BUILD_INPUT_TEST_STATE"] = json.dumps(self.state)
        env["BUILD_INPUT_TEST_CALLS"] = str(self.calls_path)
        return subprocess.run(
            ["/bin/bash", str(tools_dir / entrypoint)],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def calls(self):
        if not self.calls_path.exists():
            return []
        return [json.loads(line) for line in self.calls_path.read_text().splitlines()]

    def assert_no_build(self):
        self.assertFalse(any(call[:2] == ["docker", "build"] for call in self.calls()))

    def test_major_pinned_signal_resolves_all_immutable_inputs(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            dict(line.split("=", 1) for line in result.stdout.splitlines()),
            {
                "upstream_ref": "postgres@" + POSTGRES_DIGEST,
                "upstream_version": POSTGRES_MAJOR + ".6",
                "upstream_digest": POSTGRES_DIGEST,
                "source_ref": f"REL_{POSTGRES_MAJOR}_6",
                "source_revision": SOURCE_COMMIT,
                "gosu_source_ref": "1.19",
                "gosu_source_revision": GOSU_COMMIT,
                "go_toolchain_version": "1.27.10",
                "go_toolchain_sha256": GO_SHA256,
                "entrypoint_source_commit": ENTRYPOINT_COMMIT,
                "ubuntu_base_ref": "ubuntu@" + UBUNTU_DIGEST,
                "ubuntu_base_digest": UBUNTU_DIGEST,
                "ubuntu_series": UBUNTU_SERIES,
                "postgres_major": POSTGRES_MAJOR,
            },
        )
        self.assertIn(["docker", "pull", "--platform", "linux/amd64", "postgres:" + POSTGRES_MAJOR], self.calls())

    def test_lightweight_tags_resolve_commits(self):
        self.state["annotated"] = False
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("source_revision=" + SOURCE_COMMIT, result.stdout)
        self.assertIn("gosu_source_revision=" + GOSU_COMMIT, result.stdout)

    def test_pinned_ci_inputs_preserve_entrypoint_and_release_signal(self):
        self.state["entrypoint_commit"] = "f" * 40
        result = self.invoke(
            POSTGRES_UPSTREAM_REF="postgres@" + POSTGRES_DIGEST,
            POSTGRES_UPSTREAM_VERSION=POSTGRES_MAJOR + ".6",
            POSTGRES_UPSTREAM_DIGEST=POSTGRES_DIGEST,
            POSTGRES_SOURCE_REF=f"REL_{POSTGRES_MAJOR}_6",
            POSTGRES_SOURCE_REVISION=SOURCE_COMMIT,
            GOSU_SOURCE_REF="1.19",
            GOSU_SOURCE_REVISION=GOSU_COMMIT,
            GO_TOOLCHAIN_VERSION="1.27.9",
            GO_TOOLCHAIN_SHA256=GO_PREVIOUS_SHA256,
            ENTRYPOINT_SOURCE_COMMIT=ENTRYPOINT_COMMIT,
            UBUNTU_BASE_IMAGE="ubuntu@" + UBUNTU_DIGEST,
            UBUNTU_BASE_DIGEST=UBUNTU_DIGEST,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("entrypoint_source_commit=" + ENTRYPOINT_COMMIT, result.stdout)
        self.assertIn("go_toolchain_version=1.27.9", result.stdout)
        self.assertIn("go_toolchain_sha256=" + GO_PREVIOUS_SHA256, result.stdout)
        self.assertFalse(any("refs/heads/master" in call for call in self.calls()))
        self.assertFalse(any("postgres:" + POSTGRES_MAJOR in call for call in self.calls()))

    def test_local_build_passes_provenance_and_explicit_major(self):
        result = self.invoke("build_local_image.sh", POSTGRES_SOURCE_REF=f"REL_{POSTGRES_MAJOR}_6")
        self.assertEqual(result.returncode, 0, result.stderr)
        build = next(call for call in self.calls() if call[:2] == ["docker", "build"])
        for value in (
            "PG_MAJOR=" + POSTGRES_MAJOR,
            f"POSTGRES_SOURCE_REF=REL_{POSTGRES_MAJOR}_6",
            "POSTGRES_SOURCE_REVISION=" + SOURCE_COMMIT,
            f"POSTGRES_UPSTREAM_VERSION={POSTGRES_MAJOR}.6",
            "POSTGRES_UPSTREAM_DIGEST=" + POSTGRES_DIGEST,
            f"POSTGRES_IMAGE_VERSION={POSTGRES_MAJOR}.6-local",
            "GOSU_SOURCE_REF=1.19",
            "GOSU_SOURCE_REVISION=" + GOSU_COMMIT,
            "GO_TOOLCHAIN_VERSION=1.27.10",
            "GO_TOOLCHAIN_SHA256=" + GO_SHA256,
            "ENTRYPOINT_SOURCE_COMMIT=" + ENTRYPOINT_COMMIT,
            "UBUNTU_BASE_IMAGE=ubuntu@" + UBUNTU_DIGEST,
            "UBUNTU_BASE_DIGEST=" + UBUNTU_DIGEST,
            "UBUNTU_SERIES=" + UBUNTU_SERIES,
        ):
            self.assertIn(value, build)
        self.assertIn("--no-cache", build)
        self.assertIn("linux/amd64", build)
        self.assertEqual(build[-3:], ["-t", "pgsql-custom:local", str(REPO_ROOT)])
        self.assertIn(["docker", "pull", "--platform", "linux/amd64", f"postgres:{POSTGRES_MAJOR}.6"], self.calls())

    def test_major_upgrade_and_unpinned_latest_are_rejected(self):
        for inputs in (
            {"POSTGRES_MAJOR": NEXT_MAJOR},
            {"POSTGRES_MAJOR": "latest"},
            {"PG_MAJOR": NEXT_MAJOR},
            {"POSTGRES_SOURCE_REF": f"REL_{NEXT_MAJOR}_0"},
            {"POSTGRES_UPSTREAM_VERSION": NEXT_MAJOR + ".0"},
            {"POSTGRES_UPSTREAM_REF": "postgres:latest"},
            {"POSTGRES_UPSTREAM_REF": "postgres:" + NEXT_MAJOR},
        ):
            with self.subTest(inputs=inputs):
                result = self.invoke("build_local_image.sh", **inputs)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Build input error:", result.stderr)
        self.assert_no_build()

    def test_digest_pinned_image_from_wrong_major_is_rejected(self):
        self.state["major"] = NEXT_MAJOR
        self.state["version"] = NEXT_MAJOR + ".0"
        result = self.invoke("build_local_image.sh", POSTGRES_UPSTREAM_REF="postgres@" + POSTGRES_DIGEST)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"must contain PostgreSQL major {POSTGRES_MAJOR}", result.stderr)
        self.assert_no_build()

    def test_mismatched_inputs_abort_before_build(self):
        for inputs in (
            {"POSTGRES_UPSTREAM_VERSION": POSTGRES_MAJOR + ".5"},
            {"POSTGRES_SOURCE_REVISION": "f" * 40},
            {"GOSU_SOURCE_REVISION": "f" * 40},
            {"POSTGRES_UPSTREAM_DIGEST": UBUNTU_DIGEST},
            {"UBUNTU_BASE_DIGEST": POSTGRES_DIGEST},
            {"POSTGRES_UPSTREAM_VERSION": POSTGRES_MAJOR + ".6", "POSTGRES_SOURCE_REF": f"REL_{POSTGRES_MAJOR}_5"},
            {"ENTRYPOINT_SOURCE_COMMIT": "invalid"},
            {"GO_TOOLCHAIN_VERSION": "1.28.0"},
            {"GO_TOOLCHAIN_VERSION": "1.27"},
            {"GO_TOOLCHAIN_VERSION": "1.27.11"},
            {"GO_TOOLCHAIN_VERSION": "1.27.12"},
            {"GO_TOOLCHAIN_SHA256": "invalid"},
            {"GO_TOOLCHAIN_SHA256": GO_PREVIOUS_SHA256},
        ):
            with self.subTest(inputs=inputs):
                inputs = {"POSTGRES_UPSTREAM_REF": "postgres:" + POSTGRES_MAJOR, "UBUNTU_BASE_IMAGE": "ubuntu:" + UBUNTU_SERIES, **inputs}
                result = self.invoke("build_local_image.sh", **inputs)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Build input error:", result.stderr)
        self.assert_no_build()

    def test_dockerfile_default_mirrors_ubuntu_series(self):
        # Direct builds use the Dockerfile default; resolved builds use UBUNTU_SERIES.
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        default = re.search(r"^ARG UBUNTU_BASE_IMAGE=(\S+)$", dockerfile, re.MULTILINE)
        self.assertIsNotNone(default)
        self.assertEqual(default.group(1), "ubuntu:" + UBUNTU_SERIES)

    def add_next_major(self):
        """A copy of the tools whose newest major is the next one, as Renovate proposes it."""
        tools = self.root / "tools"
        shutil.copytree(REPO_ROOT / "tools", tools)
        library = tools / "lib" / "build_inputs.sh"
        pinned = f"POSTGRES_NEWEST_MAJOR='{POSTGRES_MAJOR}'"
        library.write_text(
            library.read_text(encoding="utf-8").replace(pinned, f"POSTGRES_NEWEST_MAJOR='{NEXT_MAJOR}'"),
            encoding="utf-8",
        )
        return tools

    def test_postgres_major_governs_the_resolved_major(self):
        # A new newest major is what a build selects by default: the official image tag,
        # the source tag and version checks and the PG_MAJOR build argument all follow it.
        tools = self.add_next_major()

        result = self.invoke("build_local_image.sh", tools_dir=tools)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"must contain PostgreSQL major {NEXT_MAJOR}", result.stderr)
        self.assert_no_build()

        self.state["major"] = NEXT_MAJOR
        self.state["version"] = NEXT_MAJOR + ".1"
        result = self.invoke("build_local_image.sh", tools_dir=tools)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["docker", "pull", "--platform", "linux/amd64", "postgres:" + NEXT_MAJOR], self.calls())
        build = next(call for call in self.calls() if call[:2] == ["docker", "build"])
        for value in ("PG_MAJOR=" + NEXT_MAJOR, f"POSTGRES_SOURCE_REF=REL_{NEXT_MAJOR}_1"):
            self.assertIn(value, build)

        result = self.invoke(tools_dir=tools)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("postgres_major=" + NEXT_MAJOR, result.stdout.splitlines())

    def test_an_older_supported_major_keeps_building_after_a_new_one(self):
        tools = self.add_next_major()
        result = self.invoke("build_local_image.sh", tools_dir=tools, POSTGRES_MAJOR=POSTGRES_MAJOR)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["docker", "pull", "--platform", "linux/amd64", "postgres:" + POSTGRES_MAJOR], self.calls())
        build = next(call for call in self.calls() if call[:2] == ["docker", "build"])
        self.assertIn("PG_MAJOR=" + POSTGRES_MAJOR, build)

    def supported_majors(self, tools_dir=REPO_ROOT / "tools"):
        return subprocess.run(
            ["/bin/bash", "-c", 'source "$1"; supported_postgres_majors', "-", str(tools_dir / "lib" / "build_inputs.sh")],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_supported_majors_range_from_the_oldest_to_the_newest(self):
        result = self.supported_majors(self.add_next_major())
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = [str(major) for major in range(int(OLDEST_MAJOR), int(NEXT_MAJOR) + 1)]
        self.assertEqual(result.stdout.split(), expected)

    def test_an_inverted_major_range_is_rejected(self):
        tools = self.root / "tools"
        shutil.copytree(REPO_ROOT / "tools", tools)
        library = tools / "lib" / "build_inputs.sh"
        oldest = re.search(r"^POSTGRES_OLDEST_MAJOR='[0-9]+'$", library.read_text(encoding="utf-8"), re.MULTILINE)
        library.write_text(
            library.read_text(encoding="utf-8").replace(oldest.group(0), f"POSTGRES_OLDEST_MAJOR='{NEXT_MAJOR}'"),
            encoding="utf-8",
        )
        self.assertIn("Invalid supported PostgreSQL majors", self.supported_majors(tools).stderr)
        result = self.invoke("build_local_image.sh", tools_dir=tools)
        self.assertNotEqual(result.returncode, 0)
        self.assert_no_build()

    def test_dockerfile_has_no_postgres_major_default(self):
        # Every build passes PG_MAJOR from the selected major; a default would be a second copy.
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertRegex(dockerfile, r"(?m)^ARG PG_MAJOR$")
        self.assertNotRegex(dockerfile, r"(?m)^ARG PG_MAJOR=")

    def test_ubuntu_series_governs_the_resolved_release(self):
        # Moving to another release edits UBUNTU_SERIES: the default reference, the
        # release check and the build arguments all follow it.
        tools = self.root / "tools"
        shutil.copytree(REPO_ROOT / "tools", tools)
        library = tools / "lib" / "build_inputs.sh"
        pinned = f"UBUNTU_SERIES='{UBUNTU_SERIES}'"
        library.write_text(library.read_text(encoding="utf-8").replace(pinned, f"UBUNTU_SERIES='{NEXT_UBUNTU_SERIES}'"), encoding="utf-8")

        result = self.invoke("build_local_image.sh", tools_dir=tools)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Ubuntu {NEXT_UBUNTU_SERIES} is required; resolved {UBUNTU_SERIES}.", result.stderr)
        self.assert_no_build()

        self.state["ubuntu_version"] = NEXT_UBUNTU_SERIES
        result = self.invoke("build_local_image.sh", tools_dir=tools)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["docker", "pull", "--platform", "linux/amd64", "ubuntu:" + NEXT_UBUNTU_SERIES], self.calls())
        build = next(call for call in self.calls() if call[:2] == ["docker", "build"])
        self.assertIn("UBUNTU_SERIES=" + NEXT_UBUNTU_SERIES, build)

        result = self.invoke(tools_dir=tools)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ubuntu_series=" + NEXT_UBUNTU_SERIES, result.stdout.splitlines())

    def test_wrong_ubuntu_release_aborts_before_build(self):
        self.state["ubuntu_version"] = "22.04"
        result = self.invoke("build_local_image.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Ubuntu {UBUNTU_SERIES} is required", result.stderr)
        self.assert_no_build()

    def test_missing_source_tags_abort_before_build(self):
        for source in ("postgres", "gosu"):
            with self.subTest(source=source):
                self.state["missing_tag"] = source
                result = self.invoke("build_local_image.sh")
                self.assertNotEqual(result.returncode, 0)
        self.assert_no_build()

    def test_missing_go_series_aborts_before_build(self):
        self.state["go_releases"] = [go_release("1.28.0", "3" * 64), go_release("1.27.11", "4" * 64, stable=False)]
        result = self.invoke("build_local_image.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No stable Go 1.27.x release", result.stderr)
        self.assert_no_build()

    def test_go_release_index_failure_aborts_before_build(self):
        self.state["curl_status"] = 22
        result = self.invoke("build_local_image.sh")
        self.assertEqual(result.returncode, 22)
        self.assert_no_build()

    def test_pull_failure_aborts_before_build(self):
        self.state["pull_status"] = 42
        result = self.invoke("build_local_image.sh")
        self.assertEqual(result.returncode, 42)
        self.assert_no_build()


if __name__ == "__main__":
    unittest.main()
