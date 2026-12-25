"""The history on disk: nothing is lost, nothing changes unnoticed, two runs don't mix."""

from __future__ import annotations

import itertools
import json
import threading
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from stackweight.repo import files
from stackweight.repo.errors import Busy, Damaged
from stackweight.repo.files import locked, write_atomic
from stackweight.repo.graph import ancestors, line, merge_base, resolve, walk
from stackweight.repo.store import FORMAT, Commit, Part, Refs, Sending, Store


class PowerCut(BaseException):
    """The machine went off."""


def commit(store: Store, *parents: str, message: str = "x", load: str | None = None) -> Commit:
    return store.record(
        parents=parents,
        message=message,
        author="ana",
        at=f"2026-12-25T10:{len(message):02d}:00.000000+00:00",
        stack=store.put(message.encode()),
        load=load,
        parts=[Part("base", "terraform", "infra", 3, ("aws",))],
    )


def push(store: Store, message: str) -> str:
    """Record a version the way a command does."""
    with store.changing() as refs:
        tip = refs.tip
        made = commit(store, *([tip] if tip else []), message=message)
        refs.branches[refs.head] = made.id
        refs.note(made.id).number = refs.next_number()
        refs.sending.append(Sending(made.id, refs.head))
    return made.id


def test_what_is_recorded_comes_back(tmp_path: Path) -> None:
    store = Store(tmp_path)
    made = commit(store, message="Start", load=store.put(b"version: 1\n"))
    again = Store(tmp_path).commit(made.id)
    assert again == made
    assert Store(tmp_path).get(made.stack) == b"Start"
    assert again.resources == 3


def test_refs_come_back_whole(tmp_path: Path) -> None:
    store = Store(tmp_path)
    refs = Refs(
        head="cdk",
        branches={"main": "a", "cdk": None},
        started={"cdk": "a"},
        server={"main": "a"},
        tags={"live": "a"},
        sending=[Sending("b", "cdk", kind="merge", of="a", choices={"load": "ours"})],
    )
    refs.note("a").number = 21
    store.save(refs)
    assert store.refs() == refs


@settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    cut=st.integers(0, 40), names=st.lists(st.text(min_size=1, max_size=8), min_size=1, max_size=4)
)
def test_a_crash_between_any_two_writes_loses_nothing(
    tmp_path_factory: pytest.TempPathFactory, cut: int, names: list[str]
) -> None:
    """Whatever step the power goes off at, the history is what it was before or after a push."""
    store = Store(tmp_path_factory.mktemp("crash"))
    push(store, "first")
    steps = itertools.count()
    real_replace, real_sync = files.os.replace, files.os.fsync

    def step(real):  # type: ignore[no-untyped-def]
        def run(*args):  # type: ignore[no-untyped-def]
            if next(steps) == cut:
                raise PowerCut
            return real(*args)

        return run

    done = ["first"]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(files.os, "replace", step(real_replace))
        patch.setattr(files.os, "fsync", step(real_sync))
        try:
            for name in names:
                push(store, name)
                done.append(name)
        except PowerCut:
            pass
    fresh = Store(store.folder)
    refs = fresh.refs()
    assert refs.tip is not None
    found = [c.message for c in line(fresh, refs.tip)][::-1]
    # The version being recorded is there completely or not at all; all before it are there.
    assert found in (done, [*done, *names[len(done) - 1 : len(done)]])
    assert all(fresh.get(c.stack) == c.message.encode() for c in walk(fresh, refs.tip))
    assert [s.id for s in refs.sending][-1] == refs.tip
    push(fresh, "after")
    assert Store(store.folder).refs().tip != refs.tip


def test_a_changed_byte_is_noticed(tmp_path: Path) -> None:
    store = Store(tmp_path)
    name = store.put(b"the system")
    path = tmp_path / "objects" / name[:2] / name[2:]
    path.write_bytes(path.read_bytes()[:-9] + b"x" * 9)
    with pytest.raises(Damaged, match="damaged"):
        store.get(name)
    path.write_bytes(b"not even compressed")
    with pytest.raises(Damaged, match="damaged"):
        store.get(name)
    path.unlink()
    with pytest.raises(Damaged, match="missing"):
        store.get(name)


def test_changed_refs_are_noticed(tmp_path: Path) -> None:
    store = Store(tmp_path)
    push(store, "first")
    path = tmp_path / "refs"
    path.write_text(path.read_text().replace('"main"', '"mean"'))
    with pytest.raises(Damaged):
        store.refs()


def test_a_newer_layout_is_refused(tmp_path: Path) -> None:
    store = Store(tmp_path)
    store.save(Refs())
    data = json.loads((tmp_path / "refs").read_text())
    data["format"] = FORMAT + 1
    (tmp_path / "refs").write_text(json.dumps(data))
    with pytest.raises(Damaged, match="newer"):
        store.refs()


def test_nothing_is_saved_when_a_change_goes_wrong(tmp_path: Path) -> None:
    store = Store(tmp_path)
    push(store, "first")
    before = store.refs()
    with pytest.raises(RuntimeError), store.changing() as refs:
        refs.branches["main"] = None
        raise RuntimeError
    assert store.refs() == before


def test_two_runs_wait_for_each_other(tmp_path: Path) -> None:
    store = Store(tmp_path)
    threads = [threading.Thread(target=push, args=(Store(tmp_path), f"n{i}")) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    refs = store.refs()
    assert refs.tip is not None
    assert len(list(line(store, refs.tip))) == 8
    assert sorted(n.number or 0 for n in refs.notes.values()) == list(range(1, 9))


def test_a_run_that_waits_too_long_says_so(tmp_path: Path) -> None:
    with locked(tmp_path / "lock"), pytest.raises(Busy), locked(tmp_path / "lock", wait=0.1):
        pass


def test_a_failed_write_leaves_no_rest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "file"
    write_atomic(target, b"old")

    def full(*_: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files.os, "replace", full)
    with pytest.raises(Damaged, match="No space left"):
        write_atomic(target, b"new")
    assert target.read_bytes() == b"old"
    assert [p.name for p in tmp_path.iterdir()] == ["file"]


def test_names_mean_what_they_mean_in_git(tmp_path: Path) -> None:
    store = Store(tmp_path)
    one = push(store, "one")
    two = push(store, "two two")
    side = commit(store, one, message="side")
    joined = commit(store, two, side.id, message="joined up")
    with store.changing() as refs:
        refs.branches["main"] = joined.id
        refs.branches["cdk"] = side.id
        refs.tags["live"] = one
        refs.server["main"] = two
        refs.note(two).short_id = "abcdef1"
    refs = store.refs()
    names = {
        "HEAD": joined.id,
        "@~1": two,
        "HEAD^2": side.id,
        "main~2": one,
        "HEAD^2~1": one,
        "cdk": side.id,
        "live": one,
        "#1": one,
        "2": two,
        "server/main": two,
        "abcde": two,
        side.id[:8]: side.id,
    }
    assert {name: resolve(refs, store, name) for name in names} == names
    assert merge_base(store, two, side.id) == one
    assert ancestors(store, joined.id) == {one, two, side.id, joined.id}
    assert next(iter(walk(store, joined.id))).id == joined.id
