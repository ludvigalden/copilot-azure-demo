"""Ticket numbers and the three stores."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import httpx
import pytest

from itsupport.contract import Person
from itsupport.identity import Caller, guest
from itsupport.tickets import (
    PATTERN,
    MemoryTicketStore,
    ServiceNowTicketStore,
    TableTicketStore,
    new_number,
    odata_quote,
)

ADA = Caller(kind="user", person=Person(display_name="Ada", email="Ada@Example.com"))
BOB = Caller(kind="user", person=Person(display_name="Bob", email="bob@example.com"))


def test_numbers_follow_the_documented_pattern():
    when = datetime(2026, 12, 12, tzinfo=UTC)
    numbers = {new_number(when) for _ in range(200)}
    assert all(re.fullmatch(PATTERN, n) for n in numbers)
    assert all(n.startswith("IT-20261212-") for n in numbers)
    assert len(numbers) > 150  # random suffix, not a counter


def test_odata_quote_doubles_single_quotes():
    assert odata_quote("o'brien@example.com") == "'o''brien@example.com'"
    assert odata_quote("x' or OwnerKey ne '") == "'x'' or OwnerKey ne '''"


def test_guest_session_header_is_validated():
    assert guest("abcdefgh").guest_session == "abcdefgh"
    assert guest("short").guest_session is None
    assert guest("bad session!").guest_session is None
    assert guest(None).owner_key is None
    assert guest("abcdefgh").owner_key == "guest:abcdefgh"
    assert ADA.owner_key == "ada@example.com"


async def test_memory_store_scopes_by_owner():
    store = MemoryTicketStore()
    mine = await store.create(ADA, "Printer jams", None, "normal")
    await store.create(BOB, "VPN", None, "high")
    assert [t.number for t in await store.list(ADA)] == [mine.number]
    assert await store.get(BOB, mine.number) is None


class FakeTable:
    """The slice of the async TableClient the store uses."""

    def __init__(self):
        self.entities: dict[tuple[str, str], dict] = {}
        self.filters: list[str] = []

    async def create_entity(self, entity):
        from azure.core.exceptions import ResourceExistsError

        key = (entity["PartitionKey"], entity["RowKey"])
        if key in self.entities:
            raise ResourceExistsError("exists")
        self.entities[key] = dict(entity)

    def query_entities(self, query_filter):
        self.filters.append(query_filter)
        match = re.fullmatch(r"OwnerKey eq '((?:[^']|'')*)'", query_filter)
        assert match, query_filter
        owner = match.group(1).replace("''", "'")

        async def rows():
            for entity in self.entities.values():
                if entity["OwnerKey"] == owner:
                    yield entity

        return rows()

    async def get_entity(self, partition_key, row_key):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return self.entities[(partition_key, row_key)]
        except KeyError:
            raise ResourceNotFoundError("missing") from None


class FakeService:
    def __init__(self):
        self.table = FakeTable()

    async def create_table_if_not_exists(self, name):
        assert name == "tickets"
        return self.table


async def test_table_store_round_trip_and_owner_scope():
    service = FakeService()
    store = TableTicketStore(service)
    created = await store.create(ADA, "Laptop slow", "since Monday", "low")
    entity = next(iter(service.table.entities.values()))
    assert entity["PartitionKey"] == created.number[3:11]
    assert entity["OwnerKey"] == "ada@example.com"
    assert entity["Urgency"] == "low" and entity["Status"] == "new"
    listed = await store.list(ADA)
    assert [t.number for t in listed] == [created.number]
    assert listed[0].description == "since Monday"
    assert await store.get(ADA, created.number) is not None
    assert await store.get(BOB, created.number) is None
    assert await store.list(BOB) == []
    assert await store.list(guest(None)) == []


async def test_table_store_quotes_the_owner_key():
    service = FakeService()
    store = TableTicketStore(service)
    sneaky = Caller(
        kind="user", person=Person(display_name="x", email="x' or OwnerKey ne '")
    )
    await store.create(ADA, "Mine", None, "normal")
    assert await store.list(sneaky) == []
    assert service.table.filters[-1] == "OwnerKey eq 'x'' or ownerkey ne '''"


def servicenow(handler) -> ServiceNowTicketStore:
    return ServiceNowTicketStore(
        "https://dev.service-now.com",
        "svc",
        "pw",
        transport=httpx.MockTransport(handler),
    )


async def test_servicenow_create_maps_fields_and_tags_guests():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "result": {
                    "number": "INC0010001",
                    "sys_id": "abc123",
                    "state": "1",
                    "urgency": "1",
                    "sys_created_on": "2026-12-12 10:00:00",
                }
            },
        )

    store = servicenow(handler)
    ticket = await store.create(guest("session-1234"), "Wi-Fi down", "floor 3", "high")
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/api/now/table/incident"
    assert seen[0].headers["authorization"].startswith("Basic ")
    assert body == {
        "short_description": "Wi-Fi down",
        "caller_id": "guest@example.com",
        "urgency": "1",
        "description": "floor 3",
        "correlation_id": "guest:session-1234",
    }
    assert ticket.number == "INC0010001"
    assert ticket.urgency == "high"
    assert ticket.url is not None and ticket.url.endswith("sys_id%3Dabc123")


async def test_servicenow_list_queries_by_caller_and_maps_state():
    queries = []

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(request.url.params["sysparm_query"])
        return httpx.Response(
            200,
            json={
                "result": [
                    {"number": "INC1", "state": "2", "urgency": "3"},
                    {"number": "INC2", "state": "7", "urgency": "2"},
                ]
            },
        )

    store = servicenow(handler)
    tickets = await store.list(ADA)
    assert queries == ["caller_id.email=Ada@Example.com^ORDERBYDESCsys_created_on"]
    assert [(t.status, t.urgency) for t in tickets] == [
        ("in_progress", "low"),
        ("closed", "normal"),
    ]
    await store.list(guest("session-1234"))
    assert queries[-1].startswith("correlation_id=guest:session-1234^")


@pytest.mark.parametrize(
    ("caller", "number"),
    [
        (ADA, "INC1^ORnumber!=x"),
        (Caller(kind="user", person=Person(display_name="x", email="a^ORb@x")), "INC1"),
        (guest(None), "INC1"),
    ],
)
async def test_servicenow_refuses_values_that_widen_the_query(caller, number):
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no request expected")

    store = servicenow(handler)
    assert await store.get(caller, number) is None


async def test_servicenow_errors_surface():
    store = servicenow(lambda request: httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        await store.create(ADA, "x", None, "normal")
