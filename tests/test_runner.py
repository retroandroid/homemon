from unittest.mock import Mock

import httpx

from homemon.agent import runner
from homemon.shared.schema import Sample


def sample():
    return Sample(boot_id="fixture", uptime_s=1, specs={}, readings={}, interfaces=[])


class Stop:
    def __init__(self):
        self.stopped = False
        self.cycles = 0

    def is_set(self):
        return self.stopped

    def set(self):
        self.stopped = True

    def wait(self, seconds):
        self.cycles += 1
        if self.cycles >= 3:
            self.set()


def prepare(monkeypatch, client, stop):
    monkeypatch.setattr(runner.threading, "Event", lambda: stop)
    monkeypatch.setattr(runner.signal, "signal", lambda *args: None)
    monkeypatch.setattr(runner, "LinuxCollector", lambda: Mock(collect=sample))
    monkeypatch.setattr(runner.httpx, "Client", lambda **kwargs: client)
    monkeypatch.setattr(runner.random, "uniform", lambda *args: 0)
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)


def test_outage_keeps_collecting_and_bounds_queue(monkeypatch, tmp_path):
    stop = Stop()
    client = Mock()
    client.post.side_effect = httpx.ConnectError("fixture offline")
    prepare(monkeypatch, client, stop)
    path = tmp_path / "buffer.db"
    runner.run("http://127.0.0.1:8000", "fixture", "fixture-token", path, 1, 2)
    buffer = runner.Buffer(path, 2)
    assert buffer.depth() == 2
    assert client.post.call_count == 3
    assert stop.cycles == 3
    buffer.close()


def test_shutdown_stops_between_requests_and_preserves_remaining_queue(
    monkeypatch, tmp_path
):
    path = tmp_path / "buffer.db"
    buffer = runner.Buffer(path, 3)
    buffer.add(sample())
    buffer.add(sample())
    buffer.close()
    stop = Stop()
    client = Mock()

    def posted(*args, **kwargs):
        stop.set()
        return httpx.Response(200, request=httpx.Request("POST", "http://127.0.0.1"))

    client.post.side_effect = posted
    prepare(monkeypatch, client, stop)
    runner.run("http://127.0.0.1:8000", "fixture", "fixture-token", path, 1, 3)
    buffer = runner.Buffer(path, 3)
    assert buffer.depth() == 2
    assert client.post.call_count == 1
    buffer.close()


def test_rate_limited_sample_remains_queued(monkeypatch, tmp_path):
    stop = Stop()
    client = Mock()
    client.post.return_value = httpx.Response(429, headers={"Retry-After": "60"})
    prepare(monkeypatch, client, stop)
    path = tmp_path / "queue.db"
    runner.run("http://127.0.0.1:8000", "fixture", "fixture-token", path, 1, 3)
    buffer = runner.Buffer(path, 3)
    assert client.post.call_count == 1
    assert buffer.depth() == 3
    buffer.close()
