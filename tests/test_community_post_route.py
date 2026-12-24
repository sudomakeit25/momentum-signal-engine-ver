"""POST /community/post: a post that was not stored is a failure.

create_post answers {"error": ...} when the store is down, the write fails or
the text is too long, and the route passed that on with HTTP 200. The page
looks at the status only, so it cleared the text as if it had posted: the
post was gone and the feed did not have it. No network.
"""

import json

import pytest

from src.api import routes
from src.social import community


class Store:
    def __init__(self):
        self.data, self.fail_set = {}, False

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, **kw):
        if self.fail_set:
            raise ConnectionError("redis down")
        self.data[key] = value
        return True


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    store = Store()
    monkeypatch.setattr(community, "_get_redis", lambda: store)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_current_user] = lambda: {"user_id": "u1", "email": "sam@example.com"}
    return TestClient(app), store


def test_a_post_that_is_stored_answers_its_id(api):
    client, store = api
    r = client.post("/community/post", json={"content": "NVDA looks strong", "symbol": "nvda"})
    assert r.status_code == 200 and r.json()["post_id"]
    feed = json.loads(store.data[community._COMMUNITY_FEED_KEY])
    assert feed[0]["content"] == "NVDA looks strong" and feed[0]["symbol"] == "NVDA"


def test_a_post_that_could_not_be_stored_is_a_503(api):
    """It answered 200, and the page cleared the text as if it had posted."""
    client, store = api
    store.fail_set = True
    r = client.post("/community/post", json={"content": "NVDA looks strong"})
    assert r.status_code == 503 and "could not be saved" in r.json()["detail"]
    assert "redis" not in r.json()["detail"].lower()             # the store's own error text is not sent out
    assert store.data == {}


def test_no_store_at_all_is_a_503(api, monkeypatch):
    client, _ = api
    monkeypatch.setattr(community, "_get_redis", lambda: None)
    assert client.post("/community/post", json={"content": "hello"}).status_code == 503


def test_a_post_that_is_too_long_is_a_400_and_nothing_is_stored(api):
    client, store = api
    r = client.post("/community/post", json={"content": "x" * 501})
    assert r.status_code == 400 and "too long" in r.json()["detail"].lower()
    assert store.data == {}
    assert client.post("/community/post", json={"content": "x" * 500}).status_code == 200


@pytest.mark.parametrize("blank", ["", "   ", "\n\t "])
def test_an_empty_post_is_a_400_and_nothing_is_stored(api, blank):
    """The page blocks an empty post; the route stored one."""
    client, store = api
    r = client.post("/community/post", json={"content": blank})
    assert r.status_code == 400 and r.json()["detail"] == "The post is empty."
    assert store.data == {}
    assert community.create_post("u1", "sam", blank)["code"] == community.EMPTY


def test_a_store_error_that_mentions_length_is_still_a_503(api, monkeypatch):
    """The status used to be chosen by the words in the error text."""
    client, _ = api
    monkeypatch.setattr(routes, "create_post", lambda **kw: {"error": "ERR value too long for this plan"})
    r = client.post("/community/post", json={"content": "hello"})
    assert r.status_code == 503 and "too long" not in r.json()["detail"].lower()
