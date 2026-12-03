"""The server's release gate: the check inside deploy/aws/pull-deploy.sh.

A commit usually has two runs of each check (one from `main`, one from `production`),
and GitHub lists the newer ones first.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "deploy" / "aws" / "pull-deploy.sh"
GATE = re.search(r"python3 -c '\n(.*?)\n'\)", SCRIPT.read_text("utf-8"), re.S)[1]

PASSED = ("completed", "success")
FAILED = ("completed", "failure")
RUNNING = ("in_progress", None)


def verdict(*runs) -> str:
    """What the script's own code says about these (name, (status, conclusion)) runs."""
    body = {
        "check_runs": [
            {"name": name, "status": status, "conclusion": conclusion}
            for name, (status, conclusion) in runs
        ]
    }
    done = subprocess.run(
        [sys.executable, "-c", GATE],
        input=json.dumps(body),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def commit(newer_test=PASSED, newer_docker=PASSED, older_test=PASSED):
    return (
        ("docker", newer_docker),
        ("test", newer_test),
        ("test", older_test),
        ("docker", PASSED),
    )


def test_releases_when_every_run_has_passed():
    assert verdict(*commit()) == "ok"


def test_waits_while_a_newer_run_is_still_going():
    assert verdict(*commit(newer_test=RUNNING)) == "waiting"


def test_waits_while_an_older_run_is_still_going():
    assert verdict(*commit(older_test=RUNNING)) == "waiting"


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out"])
def test_refuses_when_a_newer_run_did_not_pass(conclusion):
    assert verdict(*commit(newer_docker=("completed", conclusion))) == "failed"


def test_refuses_when_an_older_run_failed():
    assert verdict(*commit(older_test=FAILED)) == "failed"


def test_waits_until_each_required_check_exists():
    assert verdict(("test", PASSED)) == "waiting"
    assert verdict() == "waiting"


def test_other_checks_do_not_decide():
    assert verdict(*commit(), ("load-test", FAILED)) == "ok"
