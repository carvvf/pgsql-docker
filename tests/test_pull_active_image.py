"""Exercise tools/pull_active_image.sh with a fake docker that answers as GHCR can.

No network or Docker is needed; pauses are set to zero.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "pull_active_image.sh"
IMAGE = "ghcr.io/owner/package:18"

# Answers call N with the status on the first line of RESPONSES/N and the rest of that
# file as output (standard output on success, standard error otherwise); calls after the
# last file get the last answer. Counts its calls in COUNT_FILE and logs its arguments.
FAKE_DOCKER = """#!/bin/sh
count=$(cat "${COUNT_FILE}" 2>/dev/null || echo 0)
count=$((count + 1))
echo "${count}" > "${COUNT_FILE}"
echo "$*" >> "${ARGS_FILE}"
answer="${RESPONSES}/${count}"
[ -f "${answer}" ] || answer="${RESPONSES}/last"
status=$(head -n 1 "${answer}")
if [ "${status}" -eq 0 ]; then
  tail -n +2 "${answer}"
else
  tail -n +2 "${answer}" >&2
fi
exit "${status}"
"""

PULLED = (0, f"18: Pulling from owner/package\nStatus: Downloaded newer image for {IMAGE}\n{IMAGE}")
NOT_FOUND = (1, f'Error response from daemon: failed to resolve reference "{IMAGE}": {IMAGE}: not found')
MANIFEST_UNKNOWN = (1, f"Error response from daemon: manifest for {IMAGE} not found: manifest unknown: manifest unknown")
# The pull failures of 2026-12-02.
EOF = (1, 'failed to do request: Get "https://ghcr.io/v2/owner/package/manifests/sha256-ad08": EOF')
BLOB_EOF = (1, 'failed to copy: httpReadSeeker: failed open: failed to do request: Get "https://ghcr.io/v2/owner/package/blobs/sha256:0db6": EOF')
# A missing blob is a registry fault, not a missing image.
BLOB_NOT_FOUND = (1, "failed to copy: httpReadSeeker: failed open: content at https://ghcr.io/v2/owner/package/blobs/sha256:0db6 not found: not found")


class PullActiveImageTest(unittest.TestCase):
    def run_script(self, responses, *args, **env):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "bin").mkdir()
            docker = root / "bin" / "docker"
            docker.write_text(FAKE_DOCKER)
            docker.chmod(0o755)
            (root / "responses").mkdir()
            for number, (status, text) in enumerate(responses, start=1):
                (root / "responses" / str(number)).write_text(f"{status}\n{text}\n")
            if responses:
                status, text = responses[-1]
                (root / "responses" / "last").write_text(f"{status}\n{text}\n")
            environment = dict(
                os.environ,
                PATH=f"{root / 'bin'}:{os.environ['PATH']}",
                COUNT_FILE=str(root / "count"),
                ARGS_FILE=str(root / "args"),
                RESPONSES=str(root / "responses"),
                RETRY_DELAY="0",
            )
            environment.update(env)
            result = subprocess.run(
                ["bash", str(SCRIPT), *(args if args else (IMAGE,))],
                env=environment, capture_output=True, text=True, check=False,
            )
            calls = int((root / "count").read_text()) if (root / "count").exists() else 0
            arguments = (root / "args").read_text().splitlines() if (root / "args").exists() else []
            return result, calls, arguments

    def test_pulled_image_needs_one_call(self):
        result, calls, arguments = self.run_script([PULLED])
        self.assertEqual((result.returncode, calls), (0, 1))
        self.assertEqual(arguments, [f"pull {IMAGE}"])
        self.assertIn(f"Downloaded newer image for {IMAGE}", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_missing_image_is_reported_without_retry(self):
        for answer in (NOT_FOUND, MANIFEST_UNKNOWN):
            with self.subTest(answer=answer[1]):
                result, calls, _ = self.run_script([answer])
                self.assertEqual((result.returncode, calls), (2, 1))
                self.assertIn("does not exist", result.stderr)

    def test_registry_failures_are_retried(self):
        result, calls, _ = self.run_script([EOF, BLOB_EOF, PULLED])
        self.assertEqual((result.returncode, calls), (0, 3))
        self.assertIn("attempt 2 of 5", result.stderr)
        self.assertIn(f"Downloaded newer image for {IMAGE}", result.stdout)

    def test_missing_image_after_a_registry_failure_is_still_missing(self):
        result, calls, _ = self.run_script([EOF, NOT_FOUND])
        self.assertEqual((result.returncode, calls), (2, 2))

    def test_lasting_registry_failure_is_not_a_missing_image(self):
        for answer in (EOF, BLOB_NOT_FOUND):
            with self.subTest(answer=answer[1]):
                result, calls, _ = self.run_script([answer])
                self.assertEqual((result.returncode, calls), (1, 5))
                self.assertIn("failed 5 times (exit 1); giving up", result.stderr)

    def test_not_found_for_another_reference_is_a_registry_failure(self):
        other = "ghcr.io/owner/package:19"
        answer = (1, f'Error response from daemon: failed to resolve reference "{other}": {other}: not found')
        result, calls, _ = self.run_script([answer], RETRY_ATTEMPTS="2")
        self.assertEqual((result.returncode, calls), (1, 2))

    def test_attempts_are_configurable(self):
        result, calls, _ = self.run_script([EOF], RETRY_ATTEMPTS="2")
        self.assertEqual((result.returncode, calls), (1, 2))

    def test_usage_errors(self):
        for args in ((), ("",), (IMAGE, "extra")):
            with self.subTest(args=args):
                result = subprocess.run(
                    ["bash", str(SCRIPT), *args], capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, 64)
                self.assertIn("usage:", result.stderr)

    def test_invalid_settings_are_rejected(self):
        for env in ({"RETRY_ATTEMPTS": "x"}, {"RETRY_DELAY": "-1"}, {"RETRY_ATTEMPTS": "2.5"}):
            with self.subTest(env=env):
                result, calls, _ = self.run_script([PULLED], **env)
                self.assertEqual((result.returncode, calls), (64, 0))


if __name__ == "__main__":
    unittest.main()
