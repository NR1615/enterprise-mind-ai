"""Saved conversations: the DynamoDB store (on moto) and the history API."""

import uuid

import pytest

from app.services import conversations as store

ALICE = ("acme", "user-123")  # the as_user fixture
BOB = ("acme", "bob")
ALICE_AT_GLOBEX = ("globex", "user-123")


# --- the store ---------------------------------------------------------------------


def test_conversations_are_listed_most_recently_used_first(conversation_table):
    old = store.create_conversation(*ALICE, "Old chat")
    new = store.create_conversation(*ALICE, "New chat")
    store.add_message(*ALICE, old["id"], "user", "back to the old one")

    assert [c["title"] for c in store.list_conversations(*ALICE)] == ["Old chat", "New chat"]
    assert new["id"] != old["id"]


def test_messages_come_back_in_order_with_their_sources(conversation_table):
    chat = store.create_conversation(*ALICE, "Chat")
    store.add_message(*ALICE, chat["id"], "user", "Q1")
    store.add_message(
        *ALICE, chat["id"], "assistant", "A1 [1]", [{"source": "a.pdf", "score": 0.5}]
    )
    store.add_message(*ALICE, chat["id"], "user", "Q2")

    messages = store.list_messages(*ALICE, chat["id"])

    assert [m["content"] for m in messages] == ["Q1", "A1 [1]", "Q2"]
    assert messages[1]["sources"] == [{"source": "a.pdf", "score": 0.5}]


@pytest.mark.parametrize("other", [BOB, ALICE_AT_GLOBEX])
def test_another_user_cannot_see_or_change_a_conversation(conversation_table, other):
    chat = store.create_conversation(*ALICE, "Private chat")
    store.add_message(*ALICE, chat["id"], "user", "secret question")

    assert store.get_conversation(*other, chat["id"]) is None
    assert store.list_conversations(*other) == []
    assert store.list_messages(*other, chat["id"]) == []
    assert store.rename_conversation(*other, chat["id"], "hacked") is False
    assert store.delete_conversation(*other, chat["id"]) is False
    # ...and Alice's copy is untouched.
    assert store.get_conversation(*ALICE, chat["id"])["title"] == "Private chat"


def test_renaming_a_missing_conversation_does_not_create_one(conversation_table):
    missing = str(uuid.uuid4())

    assert store.rename_conversation(*ALICE, missing, "New") is False
    assert store.list_conversations(*ALICE) == []


def test_deleting_removes_the_conversation_and_all_its_messages_only(conversation_table):
    doomed = store.create_conversation(*ALICE, "Doomed")
    kept = store.create_conversation(*ALICE, "Kept")
    for i in range(30):  # more than one batch of 25 deletes
        store.add_message(*ALICE, doomed["id"], "user", f"m{i}")
    store.add_message(*ALICE, kept["id"], "user", "stay")

    assert store.delete_conversation(*ALICE, doomed["id"]) is True

    assert [c["title"] for c in store.list_conversations(*ALICE)] == ["Kept"]
    assert store.list_messages(*ALICE, doomed["id"]) == []
    assert len(store.list_messages(*ALICE, kept["id"])) == 1


def test_titles_are_capped(conversation_table):
    chat = store.create_conversation(*ALICE, "x" * 200)

    assert len(chat["title"]) == store.TITLE_MAX_CHARS


@pytest.mark.parametrize(
    ("tenant_id", "user_id"),
    [("", "u1"), ("acme", ""), ("acme#x", "u1"), ("acme", "u1#bob")],
)
def test_odd_ids_never_become_a_key(tenant_id, user_id):
    # "#" is the key separator: "acme", "u1#bob" must not reach another partition.
    with pytest.raises(ValueError):
        store.owner_key(tenant_id, user_id)


def test_long_queries_are_followed_to_the_end(monkeypatch):
    pages = [
        {"Items": [{"n": 1}], "LastEvaluatedKey": {"k": 1}},
        {"Items": [{"n": 2}]},
    ]
    calls = []

    class PagedTable:
        def query(self, **kwargs):
            calls.append(kwargs.get("ExclusiveStartKey"))
            return pages[len(calls) - 1]

    monkeypatch.setattr(store, "_table", lambda: PagedTable())

    assert store._query_all(KeyConditionExpression="x") == [{"n": 1}, {"n": 2}]
    assert calls == [None, {"k": 1}]


# --- the API -------------------------------------------------------------------------


def test_the_history_api_needs_a_token(client):
    assert client.get("/api/conversations").status_code == 401


def test_list_open_rename_and_delete(client, as_user, conversation_table):
    chat = store.create_conversation(*ALICE, "First")
    store.add_message(*ALICE, chat["id"], "user", "Q")

    listed = client.get("/api/conversations").json()["conversations"]
    assert [c["id"] for c in listed] == [chat["id"]]

    opened = client.get(f"/api/conversations/{chat['id']}").json()
    assert opened["title"] == "First" and opened["messages"][0]["content"] == "Q"

    renamed = client.patch(f"/api/conversations/{chat['id']}", json={"title": "  Renamed  "})
    assert renamed.status_code == 200 and renamed.json()["title"] == "Renamed"

    assert client.delete(f"/api/conversations/{chat['id']}").status_code == 204
    assert client.get(f"/api/conversations/{chat['id']}").status_code == 404


def test_another_users_conversation_is_a_404_everywhere(client, as_user, conversation_table):
    bobs = store.create_conversation(*BOB, "Bob's")
    url = f"/api/conversations/{bobs['id']}"

    assert client.get(url).status_code == 404
    assert client.patch(url, json={"title": "x"}).status_code == 404
    assert client.delete(url).status_code == 404
    assert store.get_conversation(*BOB, bobs["id"])["title"] == "Bob's"


def test_malformed_ids_are_rejected_before_any_lookup(client, as_user, conversation_table):
    assert client.get("/api/conversations/not-a-uuid").status_code == 422


def test_empty_titles_are_rejected(client, as_user, conversation_table):
    chat = store.create_conversation(*ALICE, "First")

    assert client.patch(f"/api/conversations/{chat['id']}", json={"title": ""}).status_code == 422


def test_store_errors_are_hidden(client, as_user, monkeypatch):
    def boom(*args):
        raise RuntimeError("secret table detail")

    monkeypatch.setattr(store, "list_conversations", boom)

    response = client.get("/api/conversations")

    assert response.status_code == 502
    assert "secret" not in response.text
