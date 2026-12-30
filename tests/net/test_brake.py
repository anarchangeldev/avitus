import io
import json
import os
import pickle
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest

from rodokmen.cli_run import run_command
from rodokmen.errors import RodokmenError
from rodokmen.locks import lock as take
from rodokmen.model.base import evolve
from rodokmen.net.brake import Brake, CacheStat, RecentSite, Stopped, StoppedSite, reset_process_state
from rodokmen.net.clock import FakeClock
from rodokmen.net.rules import Rules, load_rules
from rodokmen.net.state import BrakeState, StateStore
from rodokmen.output import Output
from tests.old_flock import FLOCK

START = datetime(2026, 12, 20, 10, 0, tzinfo=UTC).timestamp()
QUERY = "https://aron.vychodoceskearchivy.cz/api/aron/apu/1"
KRAMERIUS_PAGE = "/search/api/v5.0/item/uuid:x/streams/IMG_FULL"


class FrozenClock(FakeClock):
    """Sleeping does not move the time, so what each thread slept is its slot."""

    def sleep(self, s: float) -> None:
        self.slept.append(s)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(START)


@pytest.fixture
def store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path)


@pytest.fixture
def rules() -> Rules:
    return load_rules(None)


@pytest.fixture
def err() -> io.StringIO:
    return io.StringIO()


@pytest.fixture
def brake(rules: Rules, store: StateStore, clock: FakeClock, err: io.StringIO) -> Brake:
    return Brake(rules, store, clock, err)


def stored(store: StateStore, key: str) -> BrakeState:
    with store.locked(key) as h:
        return h.state


def put(store: StateStore, key: str, state: BrakeState) -> None:
    with store.locked(key) as h:
        h.save(state)


def refuse(brake: Brake, host: str = "www.mza.cz", status: int = 429) -> Stopped:
    with pytest.raises(Stopped) as caught:
        brake.check_response(host, status, image=False, body=None, path="/")
    return caught.value


# --- waiting ---


def test_rate_per_site(brake: Brake, clock: FakeClock) -> None:
    brake.wait("https://aron.vychodoceskearchivy.cz/api/aron/apu/1")
    brake.wait("https://aron.vychodoceskearchivy.cz/api/aron/apu/2")
    assert clock.slept == [2.0]
    brake.wait("https://www.portafontium.eu/x")
    brake.wait("https://www.portafontium.eu/y")
    assert clock.slept == [2.0, 10.0]


def test_hosts_of_one_group_share_the_rate(brake: Brake, clock: FakeClock) -> None:
    brake.wait("www.mza.cz")
    brake.wait("https://mza.cz/actapublica/matrika/hledani?typ=obec")
    assert clock.slept == [4.0]


def test_only_the_missing_time_is_waited(brake: Brake, clock: FakeClock) -> None:
    brake.wait(QUERY)
    clock.advance(1.5)
    brake.wait(QUERY)
    clock.advance(60)
    brake.wait(QUERY)
    assert clock.slept == [0.5]


def test_image_limit_separate(brake: Brake, clock: FakeClock) -> None:
    brake.wait("https://neznamy.example.org/kniha")
    for n in range(10):
        brake.wait(f"https://neznamy.example.org/{n}.jpg")
    assert clock.slept == pytest.approx([0.1] * 9, abs=1e-6)
    brake.wait("https://neznamy.example.org/kniha")  # only its own spacing, not the slots of the tiles
    assert clock.slept[-1] == pytest.approx(2.0 - 0.9, abs=1e-6)


def test_image_given_by_the_caller(brake: Brake, store: StateStore) -> None:
    brake.wait("https://neznamy.example.org/a.jpg", image=False)
    assert stored(store, "neznamy.example.org") == BrakeState(next_request=START + 2.0)
    brake.wait("neznamy.example.org", image=True)
    assert stored(store, "neznamy.example.org").next_image == START + 0.1


def test_slot_of_the_old_brake_is_respected(brake: Brake, store: StateStore, clock: FakeClock, tmp_path: Path) -> None:
    (tmp_path / "mza.cz.json").write_text(
        json.dumps({"dalsi_dotaz": START + 7, "stop": START - 1, "duvod": "HTTP 429"})
    )
    brake.wait("www.mza.cz")
    assert clock.slept == [7.0]
    data = json.loads((tmp_path / "mza.cz.json").read_text())
    assert data["dalsi_dotaz"] == START + 11
    assert "stop" not in data and data["duvod"] == "HTTP 429"  # the expired stop is gone, as in slusne.py


def test_free_sites_are_not_braked(brake: Brake, store: StateStore, clock: FakeClock) -> None:
    for target in ("http://localhost:8080/x", "https://raw.githubusercontent.com/x", "127.0.0.1", ""):
        for _ in range(3):
            brake.wait(target)
            brake.wait_browser(target)
    assert clock.slept == [] and store.keys() == []


def test_waits_without_the_lock(rules: Rules, store: StateStore, tmp_path: Path) -> None:
    seen: list[float] = []

    class Probe(FakeClock):
        def sleep(self, s: float) -> None:
            with (tmp_path / "mza.cz.json.lock").open("ab") as lock:
                take(lock.fileno(), timeout_s=0)  # raises when the brake still holds it
            seen.append(json.loads((tmp_path / "mza.cz.json").read_text())["dalsi_dotaz"])
            super().sleep(s)

    brake = Brake(rules, store, Probe(START))
    brake.wait("mza.cz")
    brake.wait("mza.cz")
    assert seen == [START + 8.0]  # the slot is reserved before the wait


def test_stop_during_the_wait_is_respected(rules: Rules, store: StateStore, err: io.StringIO) -> None:
    """A thread already waiting for its slot must not send after another one got a 429."""

    class Refusing(FakeClock):
        def sleep(self, s: float) -> None:
            super().sleep(s)
            refuse(brake)

    brake = Brake(rules, store, Refusing(START), err)
    brake.wait("mza.cz")
    with pytest.raises(Stopped):
        brake.wait("mza.cz")
    assert stored(store, "mza.cz").order == 1


def test_running_stop_survives_a_bad_field(brake: Brake, tmp_path: Path) -> None:
    (tmp_path / "mza.cz.json").write_text(json.dumps({"stop": START + 60, "duvod": "HTTP 429", "kdy": 5}))
    with pytest.raises(Stopped) as caught:
        brake.wait("mza.cz")
    assert "(HTTP 429)" in caught.value.message


def test_unreadable_state_sends_nothing(
    brake: Brake, clock: FakeClock, store: StateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    refuse(brake)

    def denied(*_: object, **__: object) -> bytes:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_bytes", denied)  # writing still works, so the stop could be overwritten
    for wait in (brake.wait, brake.wait_browser):
        with pytest.raises(RodokmenError) as caught:
            wait("mza.cz")
        assert caught.value.code == "brake_state" and "nic neposlalo" in caught.value.message
    monkeypatch.undo()
    assert clock.slept == [] and stored(store, "mza.cz").stop == START + 1800


def test_threads_share_one_brake(rules: Rules, store: StateStore) -> None:
    clock = FrozenClock(START)
    brake = Brake(rules, store, clock)
    with ThreadPoolExecutor(4) as pool:
        for future in [pool.submit(brake.wait, "digi.nacr.cz", image=True) for _ in range(20)]:
            future.result()
    assert sorted(clock.slept) == [4.0 * n for n in range(1, 20)]


# Both brakes with a clock of their own that starts at the same moment: the time after a wait is the reserved slot.
NEW_BRAKE_LOOP = """
import sys
from pathlib import Path
from rodokmen.net.brake import Brake
from rodokmen.net.clock import FakeClock
from rodokmen.net.rules import load_rules
from rodokmen.net.state import StateStore

clock = FakeClock(1000.0)
brake = Brake(load_rules(None), StateStore(Path(sys.argv[1])), clock)
print("ready", flush=True)
sys.stdin.readline()
for _ in range(int(sys.argv[2])):
    brake.wait("mza.cz")
    print(clock.now())
"""
# Copied from `pockej` of tools/slusne.py (with its _Zamek, _nacti and _uloz), only with a fixed clock and one site.
OLD_BRAKE_LOOP = (
    FLOCK
    + """
import json, os, sys

path, now = os.path.join(sys.argv[1], "mza.cz.json"), 1000.0
print("ready", flush=True)
sys.stdin.readline()
for _ in range(int(sys.argv[2])):
    with open(path + ".lock", "a+b") as lock:
        flock(lock)
        try:
            with open(path, encoding="utf-8") as f:
                st = json.load(f)
        except (OSError, ValueError):
            st = {}
        slot = max(now, st.get("dalsi_dotaz", 0))
        st["dalsi_dotaz"] = slot + 4.0
        with open(f"{path}.{os.getpid()}.tmp", "w", encoding="utf-8") as f:
            json.dump(st, f)
        os.replace(f"{path}.{os.getpid()}.tmp", path)
    now = slot
    print(now)
"""
)


def test_slot_reserved_under_lock(tmp_path: Path) -> None:
    """Two processes of the new brake and one of the old: every slot is taken once, 4 s apart."""
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(tmp_path), "30"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        for code in (NEW_BRAKE_LOOP, NEW_BRAKE_LOOP, OLD_BRAKE_LOOP)
    ]
    for proc in procs:
        assert proc.stdout is not None
        assert proc.stdout.readline() == "ready\n"
    for proc in procs:
        assert proc.stdin is not None
        proc.stdin.write("go\n")
        proc.stdin.flush()
    slots = [float(line) for proc in procs for line in proc.communicate(timeout=20)[0].split()]
    assert sorted(slots) == [1000.0 + 4.0 * n for n in range(90)]


def test_long_wait_is_reported(brake: Brake, clock: FakeClock, store: StateStore, err: io.StringIO) -> None:
    put(store, "mza.cz", BrakeState(next_request=START + 60))
    brake.wait("mza.cz")
    assert err.getvalue() == ""
    put(store, "mza.cz", BrakeState(next_request=clock.now() + 90))
    brake.wait("mza.cz")
    assert err.getvalue() == "slusne: na mza.cz se čeká ve frontě do 10:02 (90 s).\n"
    assert clock.slept == [60, 90]


@pytest.mark.parametrize("image", [True, False])
def test_absurd_slot_is_ignored(
    brake: Brake, clock: FakeClock, store: StateStore, err: io.StringIO, image: bool
) -> None:
    put(store, "mza.cz", BrakeState(next_request=START + 1e6, next_image=START + 1e20))
    brake.wait("mza.cz", image=image)
    assert clock.slept == []
    assert "mza.cz" in err.getvalue() and "poškozený" in err.getvalue() and err.getvalue().count("\n") == 1
    state = stored(store, "mza.cz")
    assert (state.next_image if image else state.next_request) == START + 4
    brake.wait("mza.cz", image=image)  # the damage is repaired
    assert clock.slept == [4]


def test_slow_site_is_not_taken_for_a_damaged_one(rules: Rules, store: StateStore, clock: FakeClock) -> None:
    sites = tuple(evolve(s, browser_s=7200.0) if s.suffix == "mza.cz" else s for s in rules.sites)
    brake = Brake(evolve(rules, sites=sites), store, clock)
    brake.wait_browser("mza.cz")
    brake.wait("mza.cz")
    assert clock.slept == [7200]


# --- browser ---


def test_browser_spacing(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    brake.wait_browser("neznamy.example.org")
    brake.wait_browser("https://neznamy.example.org/a.jpg")
    assert clock.slept == [10.0]
    brake.wait("https://neznamy.example.org/kniha")  # a script waits for the browser too
    assert clock.slept == [10.0, 10.0]
    assert stored(store, "neznamy.example.org").next_image == 0


def test_browser_never_faster_than_a_script(
    rules: Rules, store: StateStore, clock: FakeClock, err: io.StringIO
) -> None:
    sites = tuple(evolve(s, browser_s=1.0) if s.suffix == "portafontium.eu" else s for s in rules.sites)
    brake = Brake(evolve(rules, sites=sites), store, clock, err)
    brake.wait_browser("www.portafontium.eu")
    brake.wait_browser("www.portafontium.eu")
    assert clock.slept == [10.0]


def test_browser_allowed_on_a_banned_site(brake: Brake, clock: FakeClock, err: io.StringIO) -> None:
    brake.wait_browser("https://digi.ceskearchivy.cz/1/2")
    brake.wait_browser("https://digi.ceskearchivy.cz/1/3")
    assert clock.slept == [10.0] and err.getvalue() == ""


def test_browser_not_allowed_on_a_forbidden_site(
    brake: Brake, clock: FakeClock, store: StateStore, err: io.StringIO
) -> None:
    with pytest.raises(Stopped) as caught:
        brake.wait_browser("https://www.actapublica.eu/x")
    assert caught.value.site == "actapublica.eu" and "actapublica.eu není web MZA" in caught.value.message
    assert err.getvalue() == f"{caught.value.message}\n" and store.keys() == [] and clock.slept == []


def test_browser_on_a_forbidden_site_without_a_message(rules: Rules, store: StateStore, clock: FakeClock) -> None:
    sites = tuple(evolve(s, message=None) if s.suffix == "actapublica.eu" else s for s in rules.sites)
    with pytest.raises(Stopped) as caught:
        Brake(evolve(rules, sites=sites), store, clock).wait_browser("actapublica.eu")
    assert "actapublica.eu" in caught.value.message and "nepoužívej" in caught.value.message


def test_browser_respects_the_stop(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    refuse(brake)
    before = stored(store, "mza.cz")
    with pytest.raises(Stopped):
        brake.wait_browser("https://www.mza.cz/actapublica/matrika/detail/1")
    assert clock.slept == [] and stored(store, "mza.cz") == before


# --- bans ---


def test_forbidden_no_stop(brake: Brake, clock: FakeClock, store: StateStore, err: io.StringIO) -> None:
    with pytest.raises(Stopped) as caught:
        brake.wait("https://digi.ceskearchivy.cz/1/2")
    message = caught.value.message
    assert message.startswith("slusne: SOA Třeboň od 2. 11. 2026 nástroj rodokmen odmítá")
    assert caught.value.site == "digi.ceskearchivy.cz"
    with pytest.raises(Stopped):
        brake.wait("https://digi.ceskearchivy.cz/1/3")
    assert err.getvalue() == f"{message}\n" * 2  # unlike a stop, a ban is said every time
    assert store.keys() == [] and clock.slept == []


def test_ban_checked_only_for_an_url(brake: Brake, store: StateStore) -> None:
    brake.wait("digi.ceskearchivy.cz")
    assert stored(store, "digi.ceskearchivy.cz").next_request == START + 2.0


# --- stops ---


def test_stops_30m_2h_8h(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    for order, expected in enumerate((1800, 7200, 28800, 28800), 1):
        refuse(brake)
        state = stored(store, "mza.cz")
        assert (state.stop, state.order, len(state.refusals)) == (clock.now() + expected, order, order)
        clock.advance(expected + 1)


def test_stops_of_a_site(rules: Rules, store: StateStore, clock: FakeClock, err: io.StringIO) -> None:
    sites = tuple(evolve(s, stops_s=(3600, 7200, 86400)) if s.suffix == "mza.cz" else s for s in rules.sites)
    brake = Brake(evolve(rules, sites=sites), store, clock, err)
    refuse(brake)
    assert stored(store, "mza.cz").stop == START + 3600
    clock.advance(3601)
    assert [site.next_stop_s for site in brake.status().recent] == [7200]
    refuse(brake, host="neznamy.example.org")
    assert stored(store, "neznamy.example.org").stop == clock.now() + 1800


def test_common_daily_limit(rules: Rules, store: StateStore, clock: FakeClock, err: io.StringIO) -> None:
    brake = Brake(evolve(rules, views_per_day=1), store, clock, err)
    brake.wait_browser("digi.ceskearchivy.cz")
    with pytest.raises(Stopped):
        brake.wait_browser("digi.ceskearchivy.cz")
    seen = {day.site: (day.seen, day.limit) for day in brake.status().daily}
    assert seen == {"digi.ceskearchivy.cz": (1, 1), "archives.cz": (0, 50), "mza.cz": (0, 15)}


def test_window_24h(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    refuse(brake)
    clock.advance(86400)
    refuse(brake)
    state = stored(store, "mza.cz")
    assert state.stop == clock.now() + 1800
    assert state.refusals == (clock.now(),) and state.order == 1


def test_stop_while_stopped_not_counted(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    refuse(brake)
    first = stored(store, "mza.cz")
    clock.advance(1)
    refuse(brake, status=503)
    assert stored(store, "mza.cz") == first
    assert first.order == 1 and first.stop == START + 1800


def test_stop_written_as_in_slusne(brake: Brake, tmp_path: Path) -> None:
    with pytest.raises(Stopped):
        brake.stop("ebadatelna.soapraha.cz", "ručně: archiv odmítl prohlížeč")
    assert json.loads((tmp_path / "ebadatelna.soapraha.cz.json").read_text()) == {
        "dalsi_dotaz": 0,
        "dalsi_obrazek": 0,
        "stop": START + 1800,
        "duvod": "ručně: archiv odmítl prohlížeč",
        "kdy": "2026-12-20 10:00",
        "odmitnuti": [START],
        "poradi": 1,
        "z_mezipameti": 0,
        "usetreno_mb": 0,
        "stazeno": 0,
        "stazeno_mb": 0,
    }


def test_stopped_site_refuses_until_the_end(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    refuse(brake)
    clock.advance(1799)
    for image in (True, False):
        with pytest.raises(Stopped):
            brake.wait("www.mza.cz", image=image)
    assert stored(store, "mza.cz").next_request == 0
    clock.advance(1)
    brake.wait("www.mza.cz")
    assert stored(store, "mza.cz").stop is None
    assert clock.slept == []


def test_message(brake: Brake, clock: FakeClock, err: io.StringIO) -> None:
    first = refuse(brake)
    assert first.message == (
        "slusne: mza.cz je zastavený do 10:30 (HTTP 429). Archiv dává najevo, že ho zatěžujeme.\n"
        "Nezkoušej to znovu dřív a nic neobcházej (jiný nástroj, prohlížeč, jiný postup). "
        "Do té doby dělej jinou práci.\n"
        "Uživateli řekni, co se stalo. Stav: rodokmen brake status"
    )
    assert (first.code, first.site, first.hint) == (3, "mza.cz", "rodokmen brake status")
    assert err.getvalue() == f"{first.message}\n"
    clock.advance(1801)
    second = refuse(brake, status=503)
    assert "je zastavený do 12:30 (HTTP 503, 2. odmítnutí za 24 h)." in second.message
    assert err.getvalue() == f"{first.message}\n"  # each site is announced once per process
    clock.advance(7201)
    assert "do 20:30 (" in refuse(brake).message


def test_message_with_a_date(brake: Brake, clock: FakeClock) -> None:
    clock.advance(13.75 * 3600)
    assert "je zastavený do 21. 12. 0:15 (" in refuse(brake).message


def test_message_for_a_stop_without_details(brake: Brake, store: StateStore) -> None:
    put(store, "mza.cz", BrakeState(stop=START + 60))
    with pytest.raises(Stopped) as caught:
        brake.wait("www.mza.cz")
    assert "mza.cz je zastavený do 10:01 ()." in caught.value.message


def test_announced_once_from_threads(rules: Rules, store: StateStore, err: io.StringIO) -> None:
    put(store, "mza.cz", BrakeState(stop=START + 60))
    brakes = [Brake(rules, store, FakeClock(START), err) for _ in range(4)]  # once per process, not per Brake

    def attempt(brake: Brake) -> str:
        with pytest.raises(Stopped) as caught:
            brake.wait("mza.cz")
        return caught.value.message

    with ThreadPoolExecutor(4) as pool:
        messages = set(pool.map(attempt, brakes * 5))
    assert [f"{message}\n" for message in messages] == [err.getvalue()]


def test_stopped_is_not_exception() -> None:
    assert issubclass(Stopped, SystemExit) and not issubclass(Stopped, Exception)


def test_stopped_survives_pickling(brake: Brake) -> None:
    stopped = refuse(brake)
    copy = pickle.loads(pickle.dumps(stopped))
    assert isinstance(copy, Stopped)
    assert (copy.site, copy.message, copy.code) == (stopped.site, stopped.message, 3)


def test_stop_of_a_free_site(brake: Brake, store: StateStore) -> None:
    with pytest.raises(RodokmenError) as caught:
        brake.stop("localhost", "HTTP 503")
    assert caught.value.code == "not_braked"
    assert store.keys() == []


# --- responses ---


def test_403_image_not_stop(brake: Brake, store: StateStore) -> None:
    brake.check_response("www.mza.cz", 403, image=True, body=None, path="/a.jpg")
    assert store.keys() == []
    refuse(brake, status=403)
    assert stored(store, "mza.cz").reason == "HTTP 403"


def test_403_image_stops_where_the_rule_says(brake: Brake, store: StateStore) -> None:
    brake.check_response("matriky.soalitomerice.cz", 404, image=True, body=None, path="/a.jpg")
    assert store.keys() == []
    with pytest.raises(Stopped):
        brake.check_response("matriky.soalitomerice.cz", 403, image=True, body=None, path="/a.jpg")
    assert stored(store, "matriky.soalitomerice.cz").reason == "HTTP 403"


@pytest.mark.parametrize("status", [429, 503])
def test_429_503_stop_even_for_an_image(brake: Brake, status: int) -> None:
    with pytest.raises(Stopped):
        brake.check_response("www.mza.cz", status, image=True, body=None, path="/a.jpg")


@pytest.mark.parametrize("status", [200, 302, 404, 500, 502])
def test_other_statuses_do_not_stop(brake: Brake, store: StateStore, status: int) -> None:
    brake.check_response("www.mza.cz", status, image=False, body=b"blocked", path="/")  # ban_text only for ZA Opava
    assert store.keys() == []


def test_kramerius_403_licence(brake: Brake, store: StateStore, err: io.StringIO) -> None:
    brake.check_response("kramerius5.nkp.cz", 403, image=False, body=None, path=KRAMERIUS_PAGE)
    assert err.getvalue() == (
        "slusne: HTTP 403 u kramerius5.nkp.cz – dílo není veřejně dostupné (licence), nejde o blokaci; "
        "web nezastavuji. Neveřejná díla jdou číst jen v badatelně knihovny.\n"
    )
    assert store.keys() == []
    with pytest.raises(Stopped):
        brake.check_response("kramerius5.nkp.cz", 403, image=False, body=None, path="/search")


@pytest.mark.parametrize("path,status", [(None, 403), (KRAMERIUS_PAGE, 429)])
def test_kramerius_still_stops(brake: Brake, path: str | None, status: int) -> None:
    with pytest.raises(Stopped):
        brake.check_response("kramerius5.nkp.cz", status, image=False, body=None, path=path)


def test_ban_text(brake: Brake, store: StateStore) -> None:
    brake.check_response("digi.archives.cz", 200, image=False, body=b"<html>Matrika</html>", path="/")
    page = "<html>Váš přístup byl zablokován</html>".encode()
    with pytest.raises(Stopped):
        brake.check_response("digi.archives.cz", 200, image=False, body=page, path="/")
    assert stored(store, "archives.cz").reason == "stránka hlásí zablokování"


def test_free_site_is_ignored(brake: Brake, store: StateStore) -> None:
    brake.check_response("localhost", 429, image=False, body=None, path="/")
    for _ in range(4):
        brake.connection_failed("localhost", TimeoutError())
    brake.count("localhost", 1000, from_disk=True)
    assert store.keys() == []


# --- failed connections ---


def test_three_connection_failures(brake: Brake, store: StateStore) -> None:
    for _ in range(2):
        for _ in range(2):
            brake.connection_failed("www.mza.cz", TimeoutError())
        brake.check_response("mza.cz", 200, image=False, body=None, path="/")
    assert store.keys() == []
    brake.connection_failed("www.mza.cz", TimeoutError())
    brake.connection_failed("mza.cz", ConnectionResetError())
    brake.connection_failed("neznamy.example.org", TimeoutError())  # another site has its own counter
    with pytest.raises(Stopped) as caught:
        brake.connection_failed("www.mza.cz", TimeoutError())
    assert stored(store, "mza.cz").reason == (
        "3 nepovedená spojení za sebou (TimeoutError) – vázne naše připojení, archiv neodpovídá, nebo nás zablokoval"
    )
    assert "zatěžujeme" not in caught.value.message  # nobody refused us, the connection may be ours
    assert "Nezkoušej to znovu dřív" in caught.value.message


def test_failures_counted_across_brakes_of_the_process(rules: Rules, store: StateStore, clock: FakeClock) -> None:
    for _ in range(2):
        Brake(rules, store, clock).connection_failed("mza.cz", TimeoutError())
    with pytest.raises(Stopped):
        Brake(rules, store, clock).connection_failed("mza.cz", TimeoutError())


def fail_in_new_process(brake: Brake, host: str = "www.mza.cz") -> None:
    reset_process_state()
    brake.connection_failed(host, TimeoutError())


def test_failures_of_separate_processes_add_up(brake: Brake, clock: FakeClock, tmp_path: Path) -> None:
    fail_in_new_process(brake)
    clock.advance(29 * 60)
    fail_in_new_process(brake, "mza.cz")
    clock.advance(29 * 60)
    fail_in_new_process(brake, "neznamy.example.org")  # another site has its own count
    with pytest.raises(Stopped) as e:
        fail_in_new_process(brake)
    assert "3 nepovedená spojení" in e.value.message
    # a stop starts the count again, so that a site unblocked by slusne.py is not stopped by its first failure
    assert sorted(p.name for p in tmp_path.glob("mza*")) == ["mza.cz.json", "mza.cz.json.lock"]


def test_failures_of_separate_processes_expire(brake: Brake, clock: FakeClock) -> None:
    for _ in range(5):
        fail_in_new_process(brake)
        clock.advance(30 * 60)


@pytest.mark.parametrize("reset", ["answer", "unblock"])
def test_failures_of_separate_processes_are_forgotten(brake: Brake, tmp_path: Path, reset: str) -> None:
    for _ in range(2):
        for _ in range(2):
            fail_in_new_process(brake)
        reset_process_state()
        if reset == "answer":
            brake.check_response("www.mza.cz", 404, image=False, body=None, path="/")
        else:
            brake.unblock("mza.cz")
    assert not (tmp_path / "mza.cz.failures").exists()


@pytest.mark.parametrize("stopped_by", ["failures", "refusal", "another process"])
def test_a_stop_starts_the_count_of_the_process_again(
    brake: Brake, clock: FakeClock, store: StateStore, stopped_by: str
) -> None:
    def fail() -> None:
        brake.connection_failed("mza.cz", TimeoutError())

    fail()
    fail()
    if stopped_by == "failures":
        with pytest.raises(Stopped):
            fail()
    elif stopped_by == "refusal":
        with pytest.raises(Stopped):
            brake.stop("mza.cz", "ručně")
    else:
        put(store, "mza.cz", BrakeState(stop=clock.now() + 1800))
        with pytest.raises(Stopped):
            brake.wait("mza.cz")
    clock.advance(1801)
    fail()
    fail()
    with pytest.raises(Stopped):
        fail()


def test_unblock_starts_the_count_of_the_process_again(brake: Brake) -> None:
    for site in ("mza.cz", None):
        for _ in range(2):
            brake.connection_failed("mza.cz", TimeoutError())
        brake.unblock(site)
    brake.connection_failed("mza.cz", TimeoutError())


def test_broken_transfer_does_not_clear_the_failures(brake: Brake) -> None:
    for _ in range(2):
        brake.check_response("mza.cz", 200, image=False, body=None, path="/", complete=False)
        brake.connection_failed("mza.cz", TimeoutError())
    brake.check_response("mza.cz", 200, image=False, body=None, path="/", complete=False)
    with pytest.raises(Stopped):
        brake.connection_failed("mza.cz", TimeoutError())


@pytest.mark.parametrize("content", [b"", b"{", b"[]", b'{"count": "x", "last": 1}', b"\xff"])
def test_broken_file_of_failures_starts_again(brake: Brake, tmp_path: Path, content: bytes) -> None:
    (tmp_path / "mza.cz.failures").write_bytes(content)
    for _ in range(2):
        fail_in_new_process(brake)
    with pytest.raises(Stopped):
        fail_in_new_process(brake)


def test_failures_without_a_folder_count_in_memory(rules: Rules, clock: FakeClock) -> None:
    brake = Brake(rules, StateStore(None), clock)
    for _ in range(2):
        brake.connection_failed("mza.cz", TimeoutError())
    with pytest.raises(Stopped):
        brake.connection_failed("mza.cz", TimeoutError())


def test_file_of_failures_is_not_a_state(brake: Brake, store: StateStore) -> None:
    fail_in_new_process(brake)
    assert store.keys() == [] and store.damaged() == []
    status = brake.status()
    assert (status.stopped, status.recent, status.cache) == ((), (), ())


# --- statistics, unblocking, status ---


def test_count(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    brake.count("www.mza.cz", 3 * 1024**2, from_disk=False)
    clock.advance(86400)
    brake.count("www.mza.cz", 1024**2 // 3, from_disk=True)
    brake.count("www.mza.cz", 1024**2, from_disk=True)
    assert stored(store, "mza.cz") == BrakeState(
        downloaded=1, downloaded_mb=3.0, from_cache=2, saved_mb=1.33, counted_since="2026-12-20"
    )


def test_unblock_drops_last_refusal(brake: Brake, clock: FakeClock, store: StateStore) -> None:
    refuse(brake)
    clock.advance(1801)
    refuse(brake)
    refuse(brake, host="digi.nacr.cz")
    assert brake.unblock("www.mza.cz") == ["mza.cz"]
    state = stored(store, "mza.cz")
    assert state.stop is None and state.refusals == (START,)
    assert stored(store, "digi.nacr.cz").stop is not None
    assert brake.unblock("mza.cz") == []  # nothing to unblock: the other refusal stays
    assert stored(store, "mza.cz").refusals == (START,)
    refuse(brake)
    assert stored(store, "mza.cz").stop == clock.now() + 7200


def test_unblock_all(brake: Brake, store: StateStore) -> None:
    refuse(brake)
    refuse(brake, host="digi.nacr.cz")
    brake.count("neznamy.example.org", 1, from_disk=True)
    assert brake.unblock(None) == ["digi.nacr.cz", "mza.cz"]
    brake.wait("mza.cz")
    assert brake.unblock("") == []


def test_status(brake: Brake, clock: FakeClock, tmp_path: Path) -> None:
    refuse(brake, host="digi.nacr.cz")
    clock.advance(1801)
    refuse(brake)
    brake.count("www.mza.cz", 10 * 1024**2, from_disk=False)
    for _ in range(3):
        brake.count("www.mza.cz", 1024**2, from_disk=True)
    brake.wait(QUERY)
    status = brake.status()
    assert (status.request_s, status.image_s, status.browser_s, status.state_dir) == (2.0, 0.1, 10.0, tmp_path)
    opava = next(limit for limit in status.limits if limit.site == "archives.cz")
    assert (opava.request_s, opava.image_s, opava.browser_s, opava.views_per_day) == (4.0, 0.3, 10.0, 50)
    assert (opava.from_project, opava.raised, status.from_project) == ((), (), ())
    assert "soapraha.cz" not in [limit.site for limit in status.limits]
    assert set(status.forbidden) == {
        "mza.cz",
        "actapublica.eu",
        "digi.ceskearchivy.cz",
        "soapraha.cz",
        "archives.cz",
        "digi.ahmp.cz",
        "digi-images.ahmp.cz",
        "digibadatelna.plzen.eu",
    }
    assert status.stopped == (
        StoppedSite(
            site="mza.cz",
            until=START + 3601,
            until_text="11:00",
            reason="HTTP 429",
            since="2026-12-20 10:30",
            order=1,
        ),
    )
    assert status.recent == (
        RecentSite(site="digi.nacr.cz", refusals=1, last=START, last_text="10:00", next_stop_s=7200),
    )
    assert status.cache == (
        CacheStat(
            site="mza.cz",
            since="2026-12-20",
            downloaded=1,
            downloaded_mb=10.0,
            from_cache=3,
            saved_mb=3.0,
            saved_share=0.75,
        ),
    )


def test_status_forgets_old_refusals(brake: Brake, clock: FakeClock) -> None:
    refuse(brake)
    clock.advance(86401)
    status = brake.status()
    assert status.stopped == () and status.recent == ()


def test_status_without_the_lock(brake: Brake, tmp_path: Path) -> None:
    refuse(brake)
    (tmp_path / "mza.cz.json.lock").unlink()
    (tmp_path / "mza.cz.json.lock").mkdir()  # opening it fails
    assert [stopped.site for stopped in brake.status().stopped] == ["mza.cz"]


def test_status_goes_on_after_an_unreadable_state(brake: Brake, tmp_path: Path) -> None:
    (tmp_path / "archives.cz.json").mkdir()
    refuse(brake)
    status = brake.status()
    assert [stopped.site for stopped in status.stopped] == ["mza.cz"]
    assert [unreadable.site for unreadable in status.unreadable] == ["archives.cz"] and status.unreadable[0].reason


def test_unblock_all_goes_on_after_an_unreadable_state(brake: Brake, store: StateStore, tmp_path: Path) -> None:
    (tmp_path / "archives.cz.json").mkdir()
    refuse(brake)
    refuse(brake, host="digi.nacr.cz")
    with pytest.raises(RodokmenError) as caught:
        brake.unblock(None)
    assert caught.value.code == "brake_state" and "archives.cz (" in caught.value.message
    assert "Odblokováno: digi.nacr.cz, mza.cz." in caught.value.message
    assert stored(store, "mza.cz").stop is None and stored(store, "digi.nacr.cz").stop is None
    with pytest.raises(RodokmenError) as caught:
        brake.unblock("archives.cz")
    assert "Odblokováno" not in caught.value.message


# --- the state of the other processes can only be read ---


@pytest.fixture(params=["folder", "memory"])
def apart(request: pytest.FixtureRequest, tmp_path: Path) -> StateStore:
    """The state of this process, with the one of the others in `tmp_path`."""
    folder = tmp_path / "own"
    folder.mkdir()
    return StateStore(folder if request.param == "folder" else None, tmp_path)


def test_stop_of_the_others_is_obeyed(
    brake: Brake, apart: StateStore, rules: Rules, clock: FakeClock, tmp_path: Path
) -> None:
    refuse(brake)
    before = (tmp_path / "mza.cz.json").read_bytes()
    ours = Brake(rules, apart, clock)
    for wait in (ours.wait, ours.wait_browser):
        with pytest.raises(Stopped) as caught:
            wait("www.mza.cz")
        assert "do 10:30 (HTTP 429)" in caught.value.message
    ours.wait("digi.nacr.cz")
    assert (tmp_path / "mza.cz.json").read_bytes() == before and not (tmp_path / "digi.nacr.cz.json").exists()
    clock.advance(1800)
    ours.wait("mza.cz")


def test_stop_of_the_others_during_the_wait(brake: Brake, apart: StateStore, rules: Rules, err: io.StringIO) -> None:
    class Refused(FakeClock):
        def sleep(self, s: float) -> None:
            super().sleep(s)
            refuse(brake)

    ours = Brake(rules, apart, Refused(START), err)
    ours.wait("mza.cz")
    with pytest.raises(Stopped):
        ours.wait("mza.cz")


def test_status_shows_the_state_of_the_others(brake: Brake, apart: StateStore, rules: Rules, clock: FakeClock) -> None:
    refuse(brake, host="digi.nacr.cz")
    clock.advance(1801)
    refuse(brake)
    ours = Brake(rules, apart, clock)
    ours.count("mza.cz", 1024**2, from_disk=True)  # a state of our own, but without the stop
    status = ours.status()
    assert [stopped.site for stopped in status.stopped] == ["mza.cz"]
    assert [recent.site for recent in status.recent] == ["digi.nacr.cz"]


def test_unblock_cannot_cancel_the_stop_of_the_others(
    brake: Brake, apart: StateStore, rules: Rules, clock: FakeClock, tmp_path: Path
) -> None:
    refuse(brake)
    for site in ("www.mza.cz", None):
        with pytest.raises(RodokmenError) as caught:
            Brake(rules, apart, clock).unblock(site)
        assert caught.value.code == "brake_state"
        assert "mza.cz" in caught.value.message and str(tmp_path) in caught.value.message


# --- the state cannot be written ---


@pytest.fixture
def broken(tmp_path: Path, rules: Rules, clock: FakeClock, err: io.StringIO) -> Brake:
    return Brake(rules, StateStore(tmp_path / "missing"), clock, err)  # opening the lock fails with OSError


@pytest.mark.parametrize("wait", [Brake.wait, Brake.wait_browser])
def test_no_request_without_a_state(broken: Brake, wait: Callable[[Brake, str], None]) -> None:
    # not an OSError: a loop retrying connections must not take it for one of them
    with pytest.raises(RodokmenError) as caught:
        wait(broken, "https://www.mza.cz/actapublica/matrika/hledani")
    assert caught.value.code == "brake_state"


def test_refusal_stops_even_when_it_cannot_be_saved(broken: Brake, err: io.StringIO) -> None:
    stopped = refuse(broken)
    assert "mza.cz je zastavený do 10:30 (HTTP 429)" in stopped.message
    assert "Stopku se nepodařilo zapsat" in err.getvalue()


def test_unsaved_stop_holds_in_this_process(
    brake: Brake, rules: Rules, store: StateStore, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr(os, "replace", fail)
        refuse(brake)
        clock.advance(1)
        refuse(brake)  # the answer to a parallel request
    assert store.keys() == []
    other = Brake(rules, store, clock)
    for wait in (other.wait, other.wait_browser):
        with pytest.raises(Stopped) as caught:
            wait("mza.cz")
        assert "do 10:30 (HTTP 429)" in caught.value.message
    assert [stopped.site for stopped in brake.status().stopped] == ["mza.cz"]
    clock.advance(1800)
    brake.wait("mza.cz")


def test_unblock_cancels_an_unsaved_stop(broken: Brake) -> None:
    refuse(broken)
    assert broken.unblock("www.mza.cz") == ["mza.cz"]
    assert broken.status().stopped == ()


def test_count_ignores_a_broken_state(broken: Brake) -> None:
    broken.count("www.mza.cz", 1, from_disk=True)


def test_closed_stderr_does_not_hide_the_stop(brake: Brake, err: io.StringIO) -> None:
    err.close()
    assert "HTTP 429" in refuse(brake).message


# --- command line ---


def test_cli_stopped_exit_3(brake: Brake, capsys: pytest.CaptureFixture[str]) -> None:
    def command() -> Output:
        brake.stop("mza.cz", "HTTP 429")

    assert run_command(command, text=False) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"] == "stopped" and payload["hint"] == "rodokmen brake status"
    assert payload["message"].startswith("slusne: mza.cz je zastavený do 10:30")


def test_messages_go_to_the_current_stderr(
    rules: Rules, store: StateStore, clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    message = refuse(Brake(rules, store, clock)).message
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", f"{message}\n")


def test_status_reports_an_unreadable_state_of_the_others(
    brake: Brake, apart: StateStore, rules: Rules, clock: FakeClock, tmp_path: Path
) -> None:
    (tmp_path / "archives.cz.json").mkdir()
    ours = Brake(rules, apart, clock)
    assert [unreadable.site for unreadable in ours.status().unreadable] == ["archives.cz"]
    ours.count("archives.cz", 1024**2, from_disk=True)  # a state of our own beside it
    status = ours.status()
    assert [unreadable.site for unreadable in status.unreadable] == ["archives.cz"]
    assert apart.folder is None or [stat.site for stat in status.cache] == ["archives.cz"]


# --- views per day ---


def test_daily_limit_of_the_browser(
    brake: Brake, rules: Rules, store: StateStore, clock: FakeClock, err: io.StringIO
) -> None:
    for _ in range(15):
        brake.wait_browser("https://www.mza.cz/actapublica/matrika/detail/1")
    slept = list(clock.slept)
    with pytest.raises(Stopped) as caught:
        Brake(rules, store, clock, err).wait_browser("mza.cz")  # another process
    assert "15" in caught.value.message and "zítra" in caught.value.message
    assert clock.slept == slept and brake.status().stopped == ()  # neither a slot nor a refusal by the archive
    brake.wait("https://www.mza.cz/actapublica/matrika/hledani?typ=obec")  # a search is not a view
    clock.advance(86400)
    brake.wait_browser("mza.cz")
    assert [(d.site, d.seen, d.limit) for d in brake.status().daily if d.site == "mza.cz"] == [("mza.cz", 1, 15)]


def test_daily_limit_counts_images_of_scripts(rules: Rules, store: StateStore, clock: FakeClock) -> None:
    sites = tuple(evolve(s, views_per_day=2) if s.suffix == "portafontium.eu" else s for s in rules.sites)
    brake = Brake(evolve(rules, sites=sites), store, clock, io.StringIO())
    brake.wait("https://www.portafontium.eu/a.jpg")
    brake.wait("https://www.portafontium.eu/kniha")
    brake.wait("https://www.portafontium.eu/b.jpg")
    with pytest.raises(Stopped):
        brake.wait("https://www.portafontium.eu/c.jpg")


def test_stopped_site_counts_no_view(brake: Brake, clock: FakeClock) -> None:
    refuse(brake)
    with pytest.raises(Stopped):
        brake.wait_browser("mza.cz")
    assert all(d.seen == 0 for d in brake.status().daily)


def test_daily_limit_holds_for_threads(rules: Rules, store: StateStore) -> None:
    brake = Brake(rules, store, FrozenClock(START), io.StringIO())

    def look(_: int) -> bool:
        try:
            brake.wait_browser("mza.cz")
        except Stopped:
            return False
        return True

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(look, range(40))) == 15


def test_daily_limit_without_a_folder_and_with_a_damaged_file(
    rules: Rules, store: StateStore, clock: FakeClock, tmp_path: Path
) -> None:
    (tmp_path / "mza.cz.views").write_text("[", encoding="utf-8")
    assert store.add_view("mza.cz", "2026-12-20", 1) and not store.add_view("mza.cz", "2026-12-20", 1)
    in_memory = StateStore(None, tmp_path)  # sees what the others have counted
    assert not in_memory.add_view("mza.cz", "2026-12-20", 1)
    assert in_memory.add_view("mza.cz", "2026-12-20", 2) and in_memory.views("mza.cz", "2026-12-20") == 2


# --- the original skill on Windows keeps its state in another folder ---


@pytest.fixture
def skill(tmp_path: Path) -> StateStore:
    (tmp_path / "skill").mkdir()
    return StateStore(tmp_path / "skill")


@pytest.fixture
def beside(rules: Rules, tmp_path: Path, skill: StateStore, clock: FakeClock, err: io.StringIO) -> Brake:
    (tmp_path / "own").mkdir()
    return Brake(rules, StateStore(tmp_path / "own", skill=skill.folder), clock, err)


def test_a_stop_of_the_original_skill_holds(beside: Brake, skill: StateStore, clock: FakeClock) -> None:
    put(skill, "portafontium.eu", BrakeState(stop=START + 1800, reason="HTTP 429", order=1))
    with pytest.raises(Stopped) as stopped:
        beside.wait("www.portafontium.eu", image=False)
    assert "HTTP 429" in stopped.value.message
    assert [s.site for s in beside.status().stopped] == ["portafontium.eu"]
    clock.sleep(1801)
    beside.wait("www.portafontium.eu", image=False)
    assert beside.status().stopped == ()


def test_a_stop_is_told_to_the_original_skill(beside: Brake, skill: StateStore) -> None:
    put(skill, "portafontium.eu", BrakeState(next_request=START + 5, downloaded=7))
    refuse(beside, "www.portafontium.eu")
    told = stored(skill, "portafontium.eu")
    assert (told.stop, told.reason, told.order) == (START + 1800, "HTTP 429", 1)
    assert (told.next_request, told.downloaded) == (START + 5, 7)  # what is its own stays


def test_a_longer_stop_of_the_original_skill_is_kept(beside: Brake, skill: StateStore, tmp_path: Path) -> None:
    put(skill, "portafontium.eu", BrakeState(stop=START + 9000, reason="HTTP 403"))
    refuse(beside, "www.portafontium.eu")
    assert stored(skill, "portafontium.eu").stop == START + 9000


def test_unblocking_holds_for_both(beside: Brake, skill: StateStore) -> None:
    refuse(beside, "www.portafontium.eu")
    assert beside.unblock("portafontium.eu") == ["portafontium.eu"]
    assert stored(skill, "portafontium.eu").stop is None and stored(skill, "portafontium.eu").refusals == ()
    put(skill, "portafontium.eu", BrakeState(stop=START + 1800))
    assert beside.unblock(None) == ["portafontium.eu"]
    beside.wait("www.portafontium.eu", image=False)


def test_a_skill_that_cannot_be_written_stops_nothing_here(rules: Rules, tmp_path: Path, clock: FakeClock) -> None:
    (tmp_path / "own").mkdir()
    gone = Brake(rules, StateStore(tmp_path / "own", skill=tmp_path / "nowhere"), clock, io.StringIO())
    gone.wait("www.portafontium.eu", image=False)
    refuse(gone, "www.portafontium.eu")
    assert not (tmp_path / "nowhere").exists()
