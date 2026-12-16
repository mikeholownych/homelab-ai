import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from orchestrator_runtime.evidence import EvidenceStore, verify_file


def test_unterminated_valid_tail_survives_restart(tmp_path):
    path = tmp_path / "events"
    EvidenceStore(path).append("first")
    original = path.read_bytes().rstrip(b"\n")
    path.write_bytes(original)
    store = EvidenceStore(path)
    assert store.chain_valid
    store.append("second")
    assert path.read_bytes().startswith(original + b"\n")
    assert verify_file(path) == (True, 2, store.head, [])
    assert EvidenceStore(path).head == store.head


@pytest.mark.parametrize("tail", [b'{"event":', b'{"text":"\xe2'])
def test_torn_tail_keeps_damage_and_separate_marker(tmp_path, tail):
    path = tmp_path / "events"
    EvidenceStore(path).append("first")
    original = path.read_bytes() + tail
    path.write_bytes(original)
    store = EvidenceStore(path)
    assert not store.chain_valid
    assert path.read_bytes().startswith(original + b"\n")
    assert json.loads(path.read_bytes().splitlines()[-1])["event"] == "chain_break_detected"
    store.append("after")
    assert not EvidenceStore(path).chain_valid
    assert verify_file(path)[3] == ["line 2: not JSON"]


def test_directory_sync_retry_and_stream_order(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    path = tmp_path / "events"
    store = EvidenceStore(path)
    streamed = []
    store.add_streamer(streamed.append)
    store.append("first", data="x" * 1100)
    sync = os.fsync
    attempts = []

    def fail_once(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            attempts.append(fd)
            if len(attempts) == 1:
                raise OSError("directory sync failed")
        sync(fd)

    monkeypatch.setattr(os, "fsync", fail_once)
    with pytest.raises(OSError, match="directory sync failed"):
        store.append("second")
    assert store.head == json.loads(path.read_text())["record_hash"]
    store.append("second")
    assert len(attempts) == 2
    assert verify_file(path) == (True, 3, store.head, [])
    assert streamed[1:] == [json.loads(line) for line in path.read_text().splitlines()]


def test_independent_writers_rotate_and_stream(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    path = tmp_path / "events"
    stores = [EvidenceStore(path), EvidenceStore(path)]
    streams = [[], []]
    for store, stream in zip(stores, streams):
        store.add_streamer(stream.append)
    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(lambda i: stores[i % 2].append("event", index=i), range(24)))
    events = [row for stream in streams for row in stream]
    assert verify_file(path) == (True, len(events), EvidenceStore(path).head, [])
    assert {row["evidence_id"] for row in events if row["event"] == "event"} == set(ids)
    assert any(row["event"] == "chain_genesis" for row in events)


def _child_append(path):
    return EvidenceStore(path).append("child")


def test_parent_refreshes_after_another_process_rotates(tmp_path, monkeypatch):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    path = tmp_path / "events"
    parent = EvidenceStore(path)
    parent.append("parent", data="x" * 1100)
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        child_id = pool.submit(_child_append, path).result(timeout=15)
    parent.append("resumed")
    assert verify_file(path) == (True, 4, parent.head, [])
    assert json.loads(path.read_bytes().splitlines()[1])["evidence_id"] == child_id


def test_interruption_before_replacement_keeps_original_head(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    path = tmp_path / "events"
    store = EvidenceStore(path)
    store.append("first", data="x" * 1100)
    original = path.read_bytes()
    head = store.head

    def fail(*args):
        raise OSError("interrupted")

    store.add_streamer(fail)
    streamed = []
    store.add_streamer(streamed.append)
    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail)
        with pytest.raises(OSError, match="interrupted"):
            store.append("second")
    assert not streamed and store.head == head and path.read_bytes() == original
    store.append("second")
    assert verify_file(path) == (True, 3, store.head, [])
    assert [row["event"] for row in streamed] == ["chain_genesis", "second"]


@pytest.mark.parametrize("reopen", [False, True])
def test_rotation_sync_failure_survives_writer_handoff(tmp_path, monkeypatch, reopen):
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    path = tmp_path / "events"
    writer = EvidenceStore(path)
    writer.append("first", data="x" * 1100)
    peer = EvidenceStore(path)
    sync = os.fsync

    def reject_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("directory unavailable")
        sync(fd)

    monkeypatch.setattr(os, "fsync", reject_directory)
    with pytest.raises(OSError, match="directory unavailable"):
        writer.append("rotate")
    genesis = path.read_bytes()
    assert json.loads(genesis)["record_hash"] == writer.head
    with pytest.raises(OSError, match="directory unavailable"):
        (EvidenceStore(path) if reopen else peer).append("second")
    assert path.read_bytes() == genesis
    monkeypatch.setattr(os, "fsync", sync)
    recovered = EvidenceStore(path) if reopen else peer
    recovered.append("second")
    assert verify_file(path) == (True, 3, recovered.head, [])


def test_interrupted_rotation_survives_higher_limit_on_reopen(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1024")
    path = tmp_path / "events"
    first = EvidenceStore(path)
    first.append("first", data="x" * 1100)
    original = path.read_bytes()
    sealed = tmp_path / f"events.sealed-{first.head}"

    def interrupt(*args):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            first.append("second")
    assert sealed.samefile(path)
    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "8192")
    resumed = EvidenceStore(path)
    streamed = []
    resumed.add_streamer(streamed.append)
    resumed.append("second")
    assert sealed.read_bytes() == original
    assert not sealed.samefile(path)
    assert [row["event"] for row in streamed] == ["chain_genesis", "second"]
    assert streamed == [json.loads(line) for line in path.read_bytes().splitlines()]
    assert verify_file(path) == (True, 3, resumed.head, [])


@pytest.mark.parametrize("delay", ["storage", "stream"])
def test_head_remains_readable_during_append(tmp_path, monkeypatch, delay):
    from threading import Event

    path = tmp_path / "events"
    store = EvidenceStore(path)
    store.append("first")
    original = store.head
    entered, release = Event(), Event()

    def pause(*args):
        entered.set()
        release.wait(timeout=10)

    if delay == "storage":
        rotate = store._rotate_if_needed

        def delayed_rotation():
            pause()
            rotate()

        monkeypatch.setattr(store, "_rotate_if_needed", delayed_rotation)
    else:
        store.add_streamer(pause)

    with ThreadPoolExecutor(2) as pool:
        writer = pool.submit(store.append, "second")
        try:
            assert entered.wait(timeout=3)
            head, valid = pool.submit(lambda: (store.head, store.chain_valid)).result(timeout=2)
            assert valid and not writer.done()
            assert head == (original if delay == "storage" else verify_file(path)[2])
        finally:
            release.set()
        writer.result(timeout=3)
    assert verify_file(path) == (True, 2, store.head, [])


def _synchronized_writer(path, barrier, worker, result):
    store = EvidenceStore(path)
    ids = []
    for index in range(4):
        barrier.wait(timeout=15)
        ids.append(store.append("parallel", worker=worker, index=index))
    result.send(ids)
    result.close()


def test_processes_open_same_head_before_simultaneous_appends(tmp_path, monkeypatch):
    import multiprocessing

    monkeypatch.setenv("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", "1048576")
    path = tmp_path / "events"
    first = EvidenceStore(path).append("original")
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    pipes = [ctx.Pipe(duplex=False) for _ in range(2)]
    writers = [ctx.Process(target=_synchronized_writer, args=(path, barrier, i, pipe[1]))
               for i, pipe in enumerate(pipes)]
    try:
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(timeout=25)
            assert writer.exitcode == 0
        ids = [first]
        for reader, _ in pipes:
            assert reader.poll(1)
            ids.extend(reader.recv())
    finally:
        for writer in writers:
            if writer.is_alive():
                writer.kill()
                writer.join(timeout=5)
        for reader, sender in pipes:
            reader.close()
            sender.close()
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    assert len(rows) == len(set(ids)) == 9
    assert {row["evidence_id"] for row in rows} == set(ids)
    assert verify_file(path) == (True, 9, rows[-1]["record_hash"], [])
