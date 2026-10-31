from contextlib import contextmanager
from unittest import mock

import fakeredis


@contextmanager
def fake_redis():
    """Points assistant.busy at an in-memory Redis; yields the fake server
    (set `.connected = False` on it to simulate an outage)."""
    server = fakeredis.FakeServer()
    with (
        mock.patch("assistant.busy._client", lambda: fakeredis.FakeRedis(server=server)),
        mock.patch("assistant.busy._async_client", lambda: fakeredis.FakeAsyncRedis(server=server)),
    ):
        yield server
