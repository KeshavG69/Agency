"""The one-time copy must refuse anywhere it could damage live data or expose copied accounts."""
import pytest

from utils import copy_from_live as c

SRC = "mongodb://user:pw@maglev.proxy.rlwy.net:1234/"
DST = "mongodb://agency-mongodb:27017"


def test_host_of_drops_the_login():
    assert c.host_of(SRC) == "maglev.proxy.rlwy.net"
    assert c.host_of("mongodb+srv://a:b@Cluster0.x.mongodb.net/db?x=1") == "cluster0.x.mongodb.net"
    assert c.host_of(DST) == "agency-mongodb"


@pytest.mark.parametrize("src,dst,secret,role,word", [
    ("", DST, "s3cret", "web", "empty"),
    (SRC, SRC, "s3cret", "web", "same"),
    ("mongodb://other-host:27017", SRC, "s3cret", "web", "Railway"),
    (SRC, "mongodb://mongodb.railway.internal:27017", "s3cret", "web", "Railway"),
    (SRC, DST, "", "web", "SECRET_KEY"),
    (SRC, DST, c.PLACEHOLDER_SECRET, "web", "SECRET_KEY"),
    (SRC, DST, "s3cret", "all", "SERVICE_ROLE"),
    (SRC, DST, "s3cret", "worker", "SERVICE_ROLE"),
])
def test_refuses_when_unsafe(src, dst, secret, role, word):
    assert word in c.refusal(src, dst, secret, role)


def test_allows_a_safe_new_host():
    assert c.refusal(SRC, DST, "s3cret", "web") == ""


def test_order_skips_leftovers_and_puts_the_big_list_last():
    names = ["companies", "users", "refresh_tokens", "opportunities", "organizations", "invitations", "system.views"]
    assert c.order(names, set()) == ["organizations", "users", "opportunities", "companies"]
    assert c.order(names, {"users"}) == ["users"]


def test_copy_keeps_ids_never_replaces_and_resumes():
    mongomock = pytest.importorskip("mongomock")
    source, destination = mongomock.MongoClient()["s"], mongomock.MongoClient()["d"]
    source["bids"].insert_many([{"_id": i, "v": i} for i in range(25)])
    destination["bids"].insert_one({"_id": 3, "v": "mine"})  # already here: must be left alone
    assert c.copy_collection(source, destination, "bids", limit=10)[0] >= 10
    assert not (destination[c.STATE].find_one({"_id": "bids"}) or {}).get("done")
    here, there = c.copy_collection(source, destination, "bids")
    assert (here, there) == (25, 25)
    assert destination["bids"].find_one({"_id": 3})["v"] == "mine"
    assert destination["bids"].find_one({"_id": 24})["v"] == 24
    assert source["bids"].count_documents({}) == 25
    # A third run does nothing.
    assert c.copy_collection(source, destination, "bids") == (25, 25)
