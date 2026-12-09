"""deploy/aws/drive-backup.sh run for real, with stand-ins for the server's docker and aws
commands and a local encrypted folder playing Google Drive. Skipped where bash or rclone is
missing; deploy/aws/ci/rollout-test.sh runs the same script on a real stack."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "deploy" / "aws" / "drive-backup.sh"
BASH = shutil.which("bash")
RCLONE = shutil.which("rclone")
pytestmark = pytest.mark.skipif(not (BASH and RCLONE), reason="needs bash and rclone")

DOCKER = r"""#!/usr/bin/env bash
case "$*" in
  *pg_dump*) head -c "${FAKE_DUMP_BYTES:-20000}" /dev/zero ;;
  *psql*) sql=${*: -1}
    echo "$sql" >> "$FAKE_SQL"
    case "$sql" in
      *"count(*)"*) echo "${FAKE_REQUESTED:-0}" ;;
      *returning*insert*|*insert*returning*) echo 7 ;;
    esac ;;
esac
"""
AWS = r"""#!/usr/bin/env bash
case "$*" in
  *"s3 ls"*) exit 1 ;;
  *"s3 sync"*) mkdir -p "$4/public" "$4/staff"
    echo photo > "$4/public/p.jpg"; echo paper > "$4/staff/id.pdf" ;;
esac
"""


class Server:
    def __init__(self, root: Path):
        self.home, self.bin, self.drive = root / "nakama", root / "bin", root / "drive"
        self.sql = root / "sql.log"
        (self.home / "current" / "deploy" / "aws").mkdir(parents=True)
        self.bin.mkdir()
        (self.home / "aws.env").write_text("S3_BUCKET=b\nAWS_REGION=r\n", newline="\n")
        (self.home / "app.env").write_text("SMTP_HOST=h\n", newline="\n")
        (self.home / "use-local-db").touch()
        for name, body in (("docker", DOCKER), ("aws", AWS), ("flock", "exit 0\n")):
            path = self.bin / name
            path.write_text(body, newline="\n")
            path.chmod(0o755)
        hidden = subprocess.run(
            [RCLONE, "obscure", "test-password-only"], capture_output=True, text=True
        ).stdout.strip()
        (self.home / "rclone.conf").write_text(
            f"[backup]\ntype = crypt\nremote = {self.drive.as_posix()}\n"
            f"password = {hidden}\n",
            newline="\n",
        )

    def run(self, *args, **env):
        got = subprocess.run(
            [
                BASH,
                "-c",
                'PATH="$(cd "$1" && pwd):$PATH" exec bash "$2" "${@:3}"',
                "_",
                self.bin.as_posix(),
                SCRIPT.as_posix(),
                *args,
            ],
            env={
                **os.environ,
                "NAKAMA_HOME": self.home.as_posix(),
                "FAKE_SQL": self.sql.as_posix(),
                "TMPDIR": self.home.parent.as_posix(),
                **{k: str(v) for k, v in env.items()},
            },
            capture_output=True,
            text=True,
            timeout=120,
        )
        return got

    def files(self, folder=""):
        got = subprocess.run(
            [
                RCLONE,
                "--config",
                str(self.home / "rclone.conf"),
                "lsf",
                "-R",
                "--files-only",
                "--format",
                "sp",
                f"backup:{folder}",
            ],
            capture_output=True,
            text=True,
        )
        return {
            name: int(size)
            for size, name in (line.split(";", 1) for line in got.stdout.split())
        }

    def said(self):
        return self.sql.read_text() if self.sql.exists() else ""


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def test_one_latest_copy_files_once_and_a_copy_for_the_day(server):
    for _ in range(2):
        got = server.run()
        assert got.returncode == 0, got.stderr
    assert sorted(server.files("latest")) == ["database.dump", "settings.tar.gz"]
    assert len(server.files("older")) == 1
    assert sorted(server.files("files")) == ["public/p.jpg", "staff/id.pdf"]
    assert "status='ok'" in server.said() and "files_count=2" in server.said()


def test_a_copy_less_than_half_the_size_does_not_replace_the_good_one(server):
    assert server.run(FAKE_DUMP_BYTES=40000).returncode == 0
    got = server.run(FAKE_DUMP_BYTES=15000)
    assert got.returncode != 0
    assert server.files("latest")["database.dump"] == 40000
    assert list(server.files("older").values()) == [40000]
    assert list(server.files("held").values()) == [15000]
    assert "status='shrunk'" in server.said()
    # the owner has looked and the smaller database is right
    assert (
        server.run(FAKE_DUMP_BYTES=15000, DRIVE_BACKUP_ACCEPT_SMALLER=1).returncode == 0
    )
    assert server.files("latest")["database.dump"] == 15000


def test_an_empty_dump_is_a_failure_and_changes_nothing(server):
    assert server.run().returncode == 0
    assert server.run(FAKE_DUMP_BYTES=10).returncode != 0
    assert server.files("latest")["database.dump"] == 20000
    assert "status='failed'" in server.said()


def test_the_frequent_check_does_nothing_unless_one_was_asked_for(server):
    got = server.run("--if-requested")
    assert got.returncode == 0 and server.files() == {}
    got = server.run("--if-requested", FAKE_REQUESTED=1)
    assert got.returncode == 0, got.stderr
    assert "database.dump" in server.files("latest")
