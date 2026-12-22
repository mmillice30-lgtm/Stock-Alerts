import subprocess
from datetime import datetime, timedelta

import pytest

from stockalerts import data, watch

CFG = {"scan": {"interval_minutes": 5}}


class Clock:
    def __init__(self, *when, scan_seconds=40):
        self.t = datetime(*when, tzinfo=data.NY)
        self.scan_seconds, self.scans = scan_seconds, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)

    def scan(self):
        self.scans.append(self.t.strftime("%H:%M"))
        self.sleep(self.scan_seconds)

    def run(self):
        return watch.run(CFG, self.now, self.sleep, self.scan)


def test_waits_for_open_then_scans_every_five_minutes():
    c = Clock(2026, 12, 22, 8, 50)
    c.run()
    assert c.scans[:3] == ["09:30", "09:35", "09:40"]
    assert c.t - datetime(2026, 12, 22, 8, 50, tzinfo=data.NY) < timedelta(hours=5, minutes=45)


def test_next_run_takes_over_until_close():
    c = Clock(2026, 12, 22, 14, 21)
    c.run()
    assert c.scans[:2] == ["14:21", "14:25"] and c.scans[-1] == "15:55"


def test_slow_scan_skips_a_tick():
    c = Clock(2026, 12, 22, 15, 0, scan_seconds=400)
    c.run()
    assert c.scans[:3] == ["15:00", "15:10", "15:20"]


@pytest.mark.parametrize("when", [(2026, 12, 22, 8, 0), (2026, 12, 22, 16, 0),
                                  (2026, 12, 25, 10, 0), (2026, 12, 26, 10, 0), (2026, 12, 24, 13, 5)])
def test_exits_when_there_is_nothing_to_watch(when):   # too early, closed, holiday, weekend, early close
    assert Clock(*when).run() == 0


def test_saves_logs_and_survives_other_pushes(tmp_path, monkeypatch):
    def git(cwd, *a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                              cwd=cwd, check=True, capture_output=True, text=True).stdout
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "origin.git")
    for name in ("bot", "other"):
        git(tmp_path, "clone", "-q", "origin.git", name)
        for k, v in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            git(tmp_path / name, "config", k, v)
    bot, other = tmp_path / "bot", tmp_path / "other"
    git(bot, "checkout", "-q", "-B", "main")
    (bot / "logs").mkdir()
    (bot / "logs" / "alerts.csv").write_text("header\n")
    git(bot, "add", "."), git(bot, "commit", "-qm", "init"), git(bot, "push", "-qu", "origin", "main")
    git(other, "pull", "-q", "origin", "main"), git(other, "checkout", "-q", "main")
    (other / "code.py").write_text("x = 1\n")
    git(other, "add", "."), git(other, "commit", "-qm", "code"), git(other, "push", "-q", "origin", "main")

    monkeypatch.setattr(watch, "ROOT", bot)
    (bot / "logs" / "alerts.csv").write_text("header\nrow\n")
    assert watch.save_logs()
    assert "row" in git(tmp_path / "origin.git", "show", "main:logs/alerts.csv")
    assert (bot / "code.py").exists()
