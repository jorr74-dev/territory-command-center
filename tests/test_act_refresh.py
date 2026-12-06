from __future__ import annotations

import json

import pandas as pd

from refresh_data import current_contact_ids_from_master
from territory_command_center.act_client import (
    authorize,
    load_env_file,
    refresh_note_cache,
    refresh_task_cache,
    refresh_zone_cache,
)


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.ok = True

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def test_note_refresh_ids_come_directly_from_shipping_master():
    master = pd.DataFrame({"ACT Contact ID": ["guid-b", "", None, "guid-a", "guid-b"]})

    assert current_contact_ids_from_master(master) == ["guid-a", "guid-b"]


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if "/groups/phx/contacts" in url:
            return FakeResponse([{"id": "one", "company": "One"}])
        if "/groups/phx-child/contacts" in url:
            return FakeResponse({"value": [{"id": "one", "company": "Duplicate"}, {"id": "two", "company": "Two"}]})
        raise AssertionError(url)


def test_refresh_zone_cache_uses_read_only_get_and_deduplicates_descendants(tmp_path):
    groups = [
        {"id": "phx", "name": "Phoenix", "parentID": ""},
        {"id": "phx-child", "name": "AZ Humidors", "parentID": "phx"},
    ]
    session = FakeSession()

    result = refresh_zone_cache(
        groups=groups,
        cache_dir=tmp_path,
        token="secret-token",
        database="DEMO01",
        base_url="https://act.example",
        session=session,
        refreshed_at="2026-08-22T12:00:00-07:00",
    )

    assert result == {"Phoenix": 2}
    assert len(session.calls) == 2
    assert all(call[0].startswith("https://act.example/api/groups/") for call in session.calls)
    assert all(call[1]["headers"]["Act-Database-Name"] == "DEMO01" for call in session.calls)
    payload = json.loads((tmp_path / "Phoenix.json").read_text(encoding="utf-8"))
    assert payload["zone"] == "Phoenix"
    assert payload["source_group_ids"] == ["phx", "phx-child"]
    assert [row["id"] for row in payload["contacts"]] == ["one", "two"]
    assert "secret-token" not in (tmp_path / "Phoenix.json").read_text(encoding="utf-8")


def test_env_loader_and_authorize_keep_credentials_out_of_returned_metadata(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\ufeff# comment\nACT_USERNAME='jimmy@example.com'\nACT_PASSWORD=secret\nACT_DATABASE=DEMO01\n",
        encoding="utf-8",
    )
    values = load_env_file(env_path)

    class AuthSession:
        def __init__(self):
            self.seen = None

        def get(self, url, **kwargs):
            self.seen = (url, kwargs)
            return FakeResponse("bearer-token")

    session = AuthSession()
    token, database = authorize(
        values,
        base_url="https://act.example",
        session=session,
    )

    assert token == "bearer-token"
    assert database == "DEMO01"
    assert session.seen[1]["auth"] == ("jimmy@example.com", "secret")
    assert session.seen[1]["headers"] == {"Act-Database-Name": "DEMO01"}


def test_authorize_accepts_act_plain_text_token_response():
    class PlainResponse:
        text = '"plain-token"'

        def raise_for_status(self):
            return None

        def json(self):
            raise ValueError("not json")

    class PlainSession:
        @staticmethod
        def get(url, **kwargs):
            return PlainResponse()

    token, database = authorize(
        {"ACT_USERNAME": "jimmy", "ACT_PASSWORD": "secret", "ACT_DATABASE": "DEMO01"},
        base_url="https://act.example",
        session=PlainSession(),
    )

    assert token == "plain-token"
    assert database == "DEMO01"


def test_refresh_paginates_group_membership_until_short_page(tmp_path):
    groups = [{"id": "phx", "name": "Phoenix", "parentID": ""}]

    class PagingSession:
        def __init__(self):
            self.urls = []

        def get(self, url, **kwargs):
            self.urls.append(url)
            if "$skip=0" in url:
                return FakeResponse([{"id": "one"}, {"id": "two"}])
            if "$skip=2" in url:
                return FakeResponse([{"id": "three"}])
            raise AssertionError(url)

    session = PagingSession()
    result = refresh_zone_cache(
        groups=groups,
        cache_dir=tmp_path,
        token="token",
        database="DEMO01",
        base_url="https://act.example",
        session=session,
        refreshed_at="2026-08-22T12:00:00-07:00",
        page_size=2,
    )

    assert result == {"Phoenix": 3}
    assert any("$skip=0" in url for url in session.urls)
    assert any("$skip=2" in url for url in session.urls)


def test_refresh_task_cache_uses_get_only_and_paginates(tmp_path):
    class TaskSession:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            skip = kwargs["params"]["$skip"]
            if skip == 0:
                return FakeResponse([{"id": "one"}, {"id": "two"}])
            if skip == 2:
                return FakeResponse({"value": [{"id": "three"}]})
            raise AssertionError(skip)

    session = TaskSession()
    path = tmp_path / "schedule.json"
    count = refresh_task_cache(
        cache_path=path,
        token="secret-token",
        database="DEMO01",
        base_url="https://act.example",
        owner_id="00000000-0000-4000-8000-000000000001",
        start_utc="2026-08-22T00:00:00Z",
        end_utc="2027-08-23T00:00:00Z",
        refreshed_at="2026-08-22T17:00:00-07:00",
        session=session,
        page_size=2,
    )

    assert count == 3
    assert len(session.calls) == 2
    assert all(call[0] == "https://act.example/api/tasks" for call in session.calls)
    assert all(call[1]["params"]["$filter"].startswith("scheduledForId eq 00000000-0000-4000-8000-000000000001") for call in session.calls)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert [row["id"] for row in payload["tasks"]] == ["one", "two", "three"]
    assert payload["window"] == {"start_utc": "2026-08-22T00:00:00Z", "end_utc": "2027-08-23T00:00:00Z"}
    assert "secret-token" not in path.read_text(encoding="utf-8")


def test_refresh_note_cache_paginates_each_contact_and_keeps_contact_provenance(tmp_path):
    class NoteSession:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append((url, kwargs))
            contact_id = url.split("/contacts/")[1].split("/notes")[0]
            skip = kwargs["params"]["$skip"]
            if contact_id == "contact-a" and skip == 0:
                return FakeResponse([{"id": "a1"}, {"id": "a2"}])
            if contact_id == "contact-a" and skip == 2:
                return FakeResponse([{"id": "a3"}])
            if contact_id == "contact-b" and skip == 0:
                return FakeResponse({"value": [{"id": "b1"}]})
            raise AssertionError((contact_id, skip))

    session = NoteSession()
    path = tmp_path / "notes.json"
    counts = refresh_note_cache(
        cache_path=path,
        contact_ids=["contact-b", "contact-a", "contact-a"],
        token="secret-token",
        database="DEMO01",
        base_url="https://act.example",
        refreshed_at="2026-08-22T18:00:00-07:00",
        session=session,
        page_size=2,
    )

    assert counts == {"contact-a": 3, "contact-b": 1}
    assert len(session.calls) == 3
    assert all(call[0].endswith("/notes") for call in session.calls)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert [row["id"] for row in payload["notes_by_contact"]["contact-a"]] == ["a1", "a2", "a3"]
    assert [row["id"] for row in payload["notes_by_contact"]["contact-b"]] == ["b1"]
    assert "secret-token" not in path.read_text(encoding="utf-8")
