"""A like, a comment or a share that was not stored is a failure, not a 200.

POST /community/post/{id}/like, .../comment and /share/signal answered 200
{"error": ...} when nothing was stored, a comment on a post that is not there
answered "ok" after writing the whole feed back, and GET /share/{id} read
"Signal not found" during a store outage. No network.
"""

import json

import pytest

from src.api import routes
from src.social import community

FEED = community._COMMUNITY_FEED_KEY


class Store:
    def __init__(self):
        self.data, self.fail_get, self.fail_set, self.sets = {}, False, False, 0

    def get(self, key):
        if self.fail_get:
            raise ConnectionError("redis down: read")
        return self.data.get(key)

    def set(self, key, value, **kw):
        if self.fail_set:
            raise ConnectionError("redis down: write")
        self.sets += 1
        self.data[key] = value
        return True


@pytest.fixture
def api(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    store = Store()
    store.data[FEED] = json.dumps([
        {"id": "p1", "user_id": "u9", "user_name": "ann", "content": "first", "likes": 0, "comments": []},
        {"id": "p2", "user_id": "u9", "user_name": "ann", "content": "second", "likes": 4, "comments": []},
    ])
    monkeypatch.setattr(community, "_get_redis", lambda: store)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_current_user] = lambda: {"user_id": "u1", "email": "sam@example.com"}
    return TestClient(app), store


def feed(store):
    return {p["id"]: p for p in json.loads(store.data[FEED])}


SHARE = {"symbol": "nvda", "action": "buy", "entry": 100, "target": 120, "stop_loss": 95}


class TestLike:
    def test_a_like_is_counted_on_that_post_only(self, api):
        client, store = api
        assert client.post("/community/post/p1/like").json() == {"likes": 1}
        assert client.post("/community/post/p1/like").json() == {"likes": 2}
        assert feed(store)["p1"]["likes"] == 2 and feed(store)["p2"]["likes"] == 4

    def test_a_post_that_is_not_there_is_a_404_and_nothing_is_written(self, api):
        client, store = api
        r = client.post("/community/post/nope/like")
        assert r.status_code == 404 and r.json()["detail"] == "Post not found."
        assert store.sets == 0

    @pytest.mark.parametrize("broken", ["fail_get", "fail_set"])
    def test_a_like_that_could_not_be_stored_is_a_503_without_the_stores_words(self, api, broken):
        client, store = api
        setattr(store, broken, True)
        r = client.post("/community/post/p1/like")
        assert r.status_code == 503 and r.json()["detail"] == "The like could not be saved just now. Try again."
        store.fail_get = store.fail_set = False
        assert feed(store)["p1"]["likes"] == 0

    def test_no_store_at_all_is_a_503(self, api, monkeypatch):
        client, _ = api
        monkeypatch.setattr(community, "_get_redis", lambda: None)
        assert client.post("/community/post/p1/like").status_code == 503

    def test_an_unreadable_feed_is_a_503_and_is_not_written_over(self, api):
        client, store = api
        store.data[FEED] = "{not json"
        assert client.post("/community/post/p1/like").status_code == 503
        assert store.data[FEED] == "{not json" and store.sets == 0

    def test_the_status_is_not_chosen_by_the_words_of_an_error(self, api, monkeypatch):
        client, _ = api
        monkeypatch.setattr(routes, "like_post", lambda post_id: {"error": "Post not found in shard 3"})
        r = client.post("/community/post/p1/like")
        assert r.status_code == 503 and "shard" not in r.json()["detail"]


class TestComment:
    def test_a_comment_is_stored_under_its_post(self, api):
        client, store = api
        r = client.post("/community/post/p2/comment", json={"content": "agreed"})
        assert r.status_code == 200 and r.json() == {"status": "ok"}
        comments = feed(store)["p2"]["comments"]
        assert [(c["user_id"], c["user_name"], c["content"]) for c in comments] == [("u1", "sam", "agreed")]
        assert feed(store)["p1"]["comments"] == []

    def test_a_comment_on_a_post_that_is_not_there_is_a_404_and_the_feed_is_not_rewritten(self, api):
        client, store = api
        before = store.data[FEED]
        r = client.post("/community/post/nope/comment", json={"content": "agreed"})
        assert r.status_code == 404 and r.json()["detail"] == "Post not found."
        assert store.sets == 0 and store.data[FEED] == before

    def test_the_length_limit_is_a_400_at_one_over_and_fine_at_the_limit(self, api):
        client, store = api
        over = client.post("/community/post/p1/comment", json={"content": "x" * (community.MAX_COMMENT_CHARS + 1)})
        assert over.status_code == 400 and "too long" in over.json()["detail"].lower() and store.sets == 0
        assert client.post("/community/post/p1/comment", json={"content": "x" * community.MAX_COMMENT_CHARS}).status_code == 200

    @pytest.mark.parametrize("blank", ["", "   ", "\n\t "])
    def test_an_empty_comment_is_a_400_and_nothing_is_stored(self, api, blank):
        client, store = api
        r = client.post("/community/post/p1/comment", json={"content": blank})
        assert r.status_code == 400 and r.json()["detail"] == "The comment is empty."
        assert store.sets == 0
        assert community.add_comment("p1", "u1", "sam", blank)["code"] == community.EMPTY

    def test_the_limit_is_300_characters(self, api):
        client, _ = api
        assert community.MAX_COMMENT_CHARS == 300
        assert client.post("/community/post/p1/comment", json={"content": "x" * 300}).status_code == 200
        r = client.post("/community/post/p1/comment", json={"content": "x" * 301})
        assert r.status_code == 400 and r.json()["detail"] == "Comment too long (max 300 characters)"

    def test_the_function_refuses_a_long_comment_by_itself_too(self, api):
        _, store = api
        out = community.add_comment("p1", "u1", "sam", "x" * (community.MAX_COMMENT_CHARS + 1))
        assert out["code"] == community.TOO_LONG and store.sets == 0

    @pytest.mark.parametrize("broken", ["fail_get", "fail_set"])
    def test_a_comment_that_could_not_be_stored_is_a_503(self, api, broken):
        client, store = api
        setattr(store, broken, True)
        r = client.post("/community/post/p1/comment", json={"content": "agreed"})
        assert r.status_code == 503 and r.json()["detail"] == "The comment could not be saved just now. Try again."
        store.fail_get = store.fail_set = False
        assert feed(store)["p1"]["comments"] == []

    def test_an_empty_feed_has_no_post_to_comment_on(self, api):
        client, store = api
        del store.data[FEED]
        assert client.post("/community/post/p1/comment", json={"content": "agreed"}).status_code == 404
        assert store.sets == 0


class TestShare:
    def test_a_share_answers_its_id_and_link_and_is_stored(self, api):
        client, store = api
        r = client.post("/share/signal", params=SHARE)
        assert r.status_code == 200
        share_id = r.json()["share_id"]
        assert r.json()["url"] == f"/shared/{share_id}"
        kept = json.loads(store.data[f"mse:share:{share_id}"])
        assert kept["signal"]["symbol"] == "NVDA" and kept["signal"]["action"] == "BUY"

    def test_a_share_that_could_not_be_stored_is_a_503(self, api):
        client, store = api
        store.fail_set = True
        r = client.post("/share/signal", params=SHARE)
        assert r.status_code == 503 and r.json()["detail"] == "The shared signal could not be saved just now. Try again."

    def test_no_store_at_all_is_a_503(self, api, monkeypatch):
        client, _ = api
        monkeypatch.setattr(community, "_get_redis", lambda: None)
        assert client.post("/share/signal", params=SHARE).status_code == 503

    def test_a_share_that_was_stored_is_answered_even_when_the_recent_list_could_not_be_updated(self, api):
        """It answered 503 with the signal stored and its link working; trying again made a second share."""
        client, store = api
        real_set = store.set

        def set_but_not_the_list(key, value, **kw):
            if key == community._SHARED_SIGNALS_KEY:
                raise ConnectionError("redis down: write")
            return real_set(key, value, **kw)

        store.set = set_but_not_the_list
        r = client.post("/share/signal", params=SHARE)
        assert r.status_code == 200
        share_id = r.json()["share_id"]
        assert client.get(f"/share/{share_id}").json()["signal"]["symbol"] == "NVDA"
        assert sum(1 for k in store.data if k.startswith("mse:share:")) == 1

    def test_an_unreadable_recent_list_does_not_fail_the_share_and_is_not_written_over(self, api):
        client, store = api
        store.data[community._SHARED_SIGNALS_KEY] = "{not json"
        assert client.post("/share/signal", params=SHARE).status_code == 200
        assert store.data[community._SHARED_SIGNALS_KEY] == "{not json"


class TestReadingAShare:
    def shared(self, client):
        return client.post("/share/signal", params=SHARE).json()["share_id"]

    def test_a_shared_signal_is_read_and_its_views_counted(self, api):
        client, _ = api
        share_id = self.shared(client)
        first = client.get(f"/share/{share_id}")
        assert first.status_code == 200 and first.json()["signal"]["symbol"] == "NVDA" and first.json()["views"] == 1
        assert client.get(f"/share/{share_id}").json()["views"] == 2

    def test_an_id_that_was_never_shared_is_a_404(self, api):
        client, _ = api
        r = client.get("/share/doesnotexist")
        assert r.status_code == 404 and r.json()["detail"] == "Signal not found."

    def test_a_store_that_cannot_be_read_is_a_503_not_a_missing_signal(self, api):
        client, store = api
        share_id = self.shared(client)
        store.fail_get = True
        r = client.get(f"/share/{share_id}")
        assert r.status_code == 503 and "could not be read" in r.json()["detail"]

    def test_no_store_at_all_is_a_503(self, api, monkeypatch):
        client, _ = api
        monkeypatch.setattr(community, "_get_redis", lambda: None)
        assert client.get("/share/anything").status_code == 503

    def test_a_view_that_could_not_be_counted_still_shows_the_signal(self, api):
        client, store = api
        share_id = self.shared(client)
        store.fail_set = True
        r = client.get(f"/share/{share_id}")
        assert r.status_code == 200 and r.json()["signal"]["symbol"] == "NVDA"

    @pytest.mark.parametrize("stored", ["{not json", json.dumps(["a", "list"]), json.dumps("a string")])
    def test_a_stored_value_that_is_not_a_signal_is_a_503(self, api, stored):
        client, store = api
        store.data["mse:share:bad"] = stored
        assert client.get("/share/bad").status_code == 503

    @pytest.mark.parametrize("views, shown", [("5", 1), (None, 1), ([], 1), (True, 1), (4, 5), (4.0, 5)])
    def test_a_view_count_that_is_not_a_number_counts_from_nothing(self, api, views, shown):
        client, store = api
        store.data["mse:share:odd"] = json.dumps({"id": "odd", "signal": {"symbol": "NVDA"}, "views": views})
        r = client.get("/share/odd")
        assert r.status_code == 200 and r.json()["views"] == shown

    def test_the_list_route_is_not_taken_for_an_id(self, api):
        client, _ = api
        self.shared(client)
        r = client.get("/share/recent/list")
        assert r.status_code == 200 and isinstance(r.json(), list) and len(r.json()) == 1
