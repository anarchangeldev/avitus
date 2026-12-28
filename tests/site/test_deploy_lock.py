"""One deployment at a time, and what a signal does to it."""

import os
import signal
import sys
from collections.abc import Callable, Generator, Sequence
from pathlib import Path

import pytest

from rodokmen.errors import RodokmenError
from rodokmen.site.server import CommandFailed, Commands
from rodokmen.system import SYSTEM
from tests.site.deployment import OLD, Deployment, During, Folder, deploy_by, is_locked, lock_of


@pytest.fixture
def deployment(tmp_path: Path) -> Deployment:
    (tmp_path / "p").mkdir()
    return Deployment(tmp_path, "/var/lib/rodokmen-web")


def test_second_deployment_is_refused_and_touches_nothing(deployment: Deployment) -> None:
    refused: list[RodokmenError] = []

    def second() -> None:
        other = Folder.__new__(Folder)
        other.__dict__ = {**deployment.server.__dict__, "calls": []}
        with pytest.raises(RodokmenError) as caught:
            deploy_by(deployment, other)
        refused.append(caught.value)
        assert not [c for c in other.calls if c[0] == "rsync" or "rm -rf" in c[-1]]

    deploy_by(deployment, During(deployment.server, "files-from", second))
    assert [e.code for e in refused] == ["deploy_locked"]
    assert deployment.server.current == deployment.release.id
    assert not is_locked(deployment)


def test_lock_left_behind_says_who_and_how_to_release(deployment: Deployment) -> None:
    lock_of(deployment).symlink_to("teta@stary-mac_20261201T101500Z_0a1b2c3d")
    with pytest.raises(RodokmenError, match="teta@stary-mac") as caught:
        deployment.run()
    assert caught.value.code == "deploy_locked" and "1. 12. 2026" in caught.value.message
    assert "ssh root@server 'rm -r -- /var/lib/rodokmen-web/deploy.lock'" in (caught.value.hint or "")
    assert is_locked(deployment) and deployment.server.current == OLD[-1]
    assert not [c for c in deployment.server.calls if c[0] == "rsync"]


def test_lock_without_a_name_is_still_a_lock(deployment: Deployment) -> None:
    lock_of(deployment).mkdir()
    with pytest.raises(RodokmenError) as caught:
        deployment.run()
    assert caught.value.code == "deploy_locked" and is_locked(deployment)


def test_lock_is_released_after_a_failure(deployment: Deployment) -> None:
    deployment.server.open = ("/index.html",)
    with pytest.raises(RodokmenError, match="401"):
        deployment.run()
    assert not is_locked(deployment)


def test_lock_that_stays_is_said(deployment: Deployment) -> None:
    deployment.server.fails = "rm -r -- "
    out = deployment.run()
    assert "deploy.lock" in (out.warning or "") and deployment.server.current == deployment.release.id


FIRST = SYSTEM.ending_signals[0]  # a closed terminal, where the system says so


def _send(*numbers: signal.Signals) -> Callable[[], None]:
    def send() -> None:
        for number in numbers:
            signal.raise_signal(number)

    return send


@pytest.fixture
def handlers() -> Generator[dict[signal.Signals, object]]:
    """Own handlers, so that a signal nobody takes does not end the tests; they must come back."""

    def ignore(number: int, frame: object) -> None:
        pytest.fail(f"signál {number} nikdo nepřevzal")

    mine = {n: ignore for n in SYSTEM.ending_signals}
    before = {n: signal.signal(n, ignore) for n in mine}
    yield dict(mine)
    for number, handler in before.items():
        signal.signal(number, handler)


@pytest.mark.parametrize("number", [n for n in SYSTEM.ending_signals if n is not signal.SIGINT])
def test_signal_before_the_check_takes_the_release_back(
    number: signal.Signals, deployment: Deployment, handlers: dict[signal.Signals, object]
) -> None:
    with pytest.raises(RodokmenError, match=number.name) as caught:
        deploy_by(deployment, During(deployment.server, "curl", _send(number)))
    assert caught.value.code == "deploy_interrupted"
    assert deployment.server.current == OLD[-1] and not is_locked(deployment)
    assert not (deployment.server.root / "releases" / deployment.release.id).exists()
    assert {n: signal.getsignal(n) for n in handlers} == handlers


def test_second_signal_does_not_stop_the_way_back(
    deployment: Deployment, handlers: dict[signal.Signals, object]
) -> None:
    deployment.server.open = ()
    again = During(deployment.server, "ln -sfn -- releases/20260301T000000Z", _send(signal.SIGTERM))  # the way back
    first = During(deployment.server, "curl", _send(FIRST))
    first.server = again  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(RodokmenError, match=FIRST.name):
        deploy_by(deployment, first)
    assert again.done and deployment.server.current == OLD[-1] and not is_locked(deployment)


@pytest.mark.parametrize("second", [signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("where", ["ln -sfn -- releases/20260301T000000Z", "rm -r -- "])
def test_ctrl_c_and_another_signal_end_the_way_back_too(
    second: signal.Signals, where: str, deployment: Deployment, handlers: dict[signal.Signals, object]
) -> None:
    again = During(deployment.server, where, _send(second, signal.SIGINT))
    first = During(deployment.server, "curl", _send(signal.SIGINT))
    first.server = again  # pyright: ignore[reportAttributeAccessIssue]
    with pytest.raises(KeyboardInterrupt):
        deploy_by(deployment, first)
    assert again.done and deployment.server.current == OLD[-1] and not is_locked(deployment)
    assert {n: signal.getsignal(n) for n in handlers} == handlers


@pytest.mark.parametrize("stopped", [KeyboardInterrupt(), MemoryError(), OSError("došla paměť")])
def test_whatever_stops_the_way_back_is_said_aloud(stopped: BaseException, deployment: Deployment) -> None:
    def stop() -> None:
        raise stopped

    deployment.server.open = ("/index.html",)
    with pytest.raises(RodokmenError, match="401") as caught:
        deploy_by(deployment, During(deployment.server, "ln -sfn -- releases/20260301T000000Z", stop))
    assert caught.value.code == "deploy_stuck" and OLD[-1] in (caught.value.hint or "")


class After(During):
    """Does `what` right after the first command with `words`."""

    def run(self, args: Sequence[str]) -> str:
        out = self.server.run(args)
        if not self.done and self.words in " ".join(args):
            self.done = True
            self.what()
        return out


@pytest.mark.parametrize("number", SYSTEM.ending_signals)
def test_signal_right_after_the_lock_releases_it(
    number: signal.Signals, deployment: Deployment, handlers: dict[signal.Signals, object]
) -> None:
    after = After(deployment.server, "deploy.lock", _send(number))
    with pytest.raises((RodokmenError, KeyboardInterrupt)):
        deploy_by(deployment, after)
    assert after.done and not is_locked(deployment)


def test_lock_whose_answer_got_lost_is_released(deployment: Deployment) -> None:
    def lost() -> None:
        raise CommandFailed(["ssh"], 255, "spojení spadlo")

    with pytest.raises(RodokmenError, match="spojení spadlo"):
        deploy_by(deployment, After(deployment.server, "deploy.lock", lost))
    assert not is_locked(deployment) and deployment.server.current == OLD[-1]


@pytest.mark.parametrize("words", ["deploy.lock", "curl"])
def test_lock_of_somebody_else_is_never_released(
    words: str, deployment: Deployment, handlers: dict[signal.Signals, object]
) -> None:
    """Theirs came before ours, or after somebody released ours by hand."""
    theirs = "teta@stary-mac_20261201T101500Z_0a1b2c3d"

    def taken() -> None:
        lock_of(deployment).unlink(missing_ok=True)
        lock_of(deployment).symlink_to(theirs)
        signal.raise_signal(signal.SIGTERM)

    with pytest.raises(RodokmenError):
        deploy_by(deployment, During(deployment.server, words, taken))
    assert str(lock_of(deployment).readlink()) == theirs


@pytest.mark.skipif(sys.platform == "win32", reason="groups cannot be compared there")
def test_commands_do_not_get_the_ctrl_c_of_the_terminal() -> None:
    say = "import os; print(os.getpgid(0))"
    assert int(Commands().run([sys.executable, "-c", say])) != os.getpgid(0)


def test_signal_during_the_way_back_of_a_failure_waits(
    deployment: Deployment, handlers: dict[signal.Signals, object]
) -> None:
    deployment.server.open = ("/index.html",)
    back = "ln -sfn -- releases/20260301T000000Z"
    with pytest.raises(RodokmenError, match="401"):
        deploy_by(deployment, During(deployment.server, back, _send(FIRST)))
    assert deployment.server.current == OLD[-1] and not is_locked(deployment)


def test_ignored_hangup_stays_ignored(deployment: Deployment, handlers: dict[signal.Signals, object]) -> None:
    signal.signal(FIRST, signal.SIG_IGN)  # nohup
    deploy_by(deployment, During(deployment.server, "curl", _send(FIRST)))
    assert deployment.server.current == deployment.release.id
    assert signal.getsignal(FIRST) is signal.SIG_IGN
