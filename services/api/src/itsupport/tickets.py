"""Ticket stores: Azure Table Storage (Azurite locally) or ServiceNow.

ADR 0003: ``ServiceNow__InstanceUrl`` selects ServiceNow; otherwise the
built-in ``tickets`` table. Every ticket records an owner key that decides
who may list it: the signed-in caller's email, or ``guest:<session>`` for
a guest ticket opened under an ``X-Guest-Session``. A guest without a
session can open a ticket but lists none, and the caller recorded on a
guest ticket is always the fixed guest person.
"""

from __future__ import annotations

import base64
import re
import secrets
from datetime import UTC, datetime
from typing import Literal, Protocol

import httpx

from .contract import Person, Ticket
from .identity import Caller

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
NUMBER = r"IT-\d{8}-[0-9A-HJKMNP-TV-Z]{4}"
PATTERN = rf"^{NUMBER}$"
TABLE_NAME = "tickets"
MAX_ATTEMPTS = 5
LIST_LIMIT = 20

System = Literal["table_storage", "servicenow"]

AZURITE_ENDPOINT = "http://127.0.0.1:10002/devstoreaccount1"
# The well-known Azurite development account key (public, documented by
# Microsoft); Azurite does not speak Entra.
AZURITE_KEY = "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="


def new_number(when: datetime) -> str:
    """IT-yyyyMMdd-XXXX with four Crockford base32 characters."""
    suffix = "".join(secrets.choice(ALPHABET) for _ in range(4))
    return f"IT-{when:%Y%m%d}-{suffix}"


class TicketStore(Protocol):
    @property
    def system(self) -> System: ...

    async def create(
        self,
        caller: Caller,
        short_description: str,
        description: str | None,
        urgency: str,
    ) -> Ticket: ...

    async def list(self, caller: Caller) -> list[Ticket]: ...

    async def get(self, caller: Caller, number: str) -> Ticket | None: ...


def _ticket(
    number: str,
    short: str,
    description: str | None,
    caller: Person,
    created: datetime,
    status: str = "new",
    urgency: str = "normal",
    url: str | None = None,
) -> Ticket:
    # Status and urgency come from the store as text: validate them.
    return Ticket.model_validate(
        {
            "number": number,
            "short_description": short,
            "description": description or None,
            "caller": caller,
            "created_at": created,
            "status": status,
            "urgency": urgency,
            "url": url,
        }
    )


class MemoryTicketStore:
    """An in-process store for the tests; never selected by configuration."""

    system: System = "table_storage"

    def __init__(self) -> None:
        self.rows: list[tuple[str | None, Ticket]] = []

    async def create(self, caller, short_description, description, urgency):
        ticket = _ticket(
            new_number(datetime.now(UTC)),
            short_description,
            description,
            caller.person,
            datetime.now(UTC),
            urgency=urgency,
        )
        self.rows.append((caller.owner_key, ticket))
        return ticket

    async def list(self, caller):
        if caller.owner_key is None:
            return []
        mine = [t for owner, t in self.rows if owner == caller.owner_key]
        return sorted(mine, key=lambda t: t.created_at, reverse=True)[:LIST_LIMIT]

    async def get(self, caller, number):
        return next((t for t in await self.list(caller) if t.number == number), None)


def odata_quote(value: str) -> str:
    """An OData string literal: single quotes doubled."""
    return "'" + value.replace("'", "''") + "'"


class TableTicketStore:
    """One Azure Storage table: PartitionKey yyyyMMdd, RowKey the number."""

    system: System = "table_storage"

    def __init__(self, service) -> None:
        self.service = service
        self._table = None

    @classmethod
    def for_endpoint(cls, uri: str) -> TableTicketStore:
        from azure.data.tables.aio import TableServiceClient
        from azure.identity.aio import DefaultAzureCredential

        return cls(
            TableServiceClient(endpoint=uri, credential=DefaultAzureCredential())
        )

    @classmethod
    def for_azurite(cls) -> TableTicketStore:
        from azure.core.credentials import AzureNamedKeyCredential
        from azure.data.tables.aio import TableServiceClient

        credential = AzureNamedKeyCredential("devstoreaccount1", AZURITE_KEY)
        return cls(TableServiceClient(endpoint=AZURITE_ENDPOINT, credential=credential))

    async def _client(self):
        if self._table is None:
            # Created on first use, so the app starts without the store.
            self._table = await self.service.create_table_if_not_exists(TABLE_NAME)
        return self._table

    async def create(self, caller, short_description, description, urgency):
        from azure.core.exceptions import ResourceExistsError

        table = await self._client()
        created = datetime.now(UTC)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            number = new_number(created)
            entity = {
                "PartitionKey": f"{created:%Y%m%d}",
                "RowKey": number,
                "ShortDescription": short_description,
                "Description": description or "",
                "CallerName": caller.person.display_name,
                "CallerEmail": caller.person.email,
                "CreatedAt": created.isoformat(),
                "Status": "new",
                "Urgency": urgency,
                "OwnerKey": caller.owner_key or "",
            }
            try:
                await table.create_entity(entity)
            except ResourceExistsError:
                if attempt == MAX_ATTEMPTS:
                    raise
                continue
            return _ticket(
                number,
                short_description,
                description,
                caller.person,
                created,
                urgency=urgency,
            )
        raise RuntimeError("unreachable")

    @staticmethod
    def _from_entity(entity) -> Ticket:
        return _ticket(
            entity["RowKey"],
            entity.get("ShortDescription", ""),
            entity.get("Description") or None,
            Person(
                display_name=entity.get("CallerName", ""),
                email=entity.get("CallerEmail", ""),
            ),
            datetime.fromisoformat(entity["CreatedAt"]),
            status=entity.get("Status") or "new",
            urgency=entity.get("Urgency") or "normal",
        )

    async def list(self, caller):
        if caller.owner_key is None:
            return []
        table = await self._client()
        rows = []
        async for entity in table.query_entities(
            f"OwnerKey eq {odata_quote(caller.owner_key)}"
        ):
            rows.append(self._from_entity(entity))
        return sorted(rows, key=lambda t: t.created_at, reverse=True)[:LIST_LIMIT]

    async def get(self, caller, number):
        if caller.owner_key is None or len(number) != 16:
            return None
        from azure.core.exceptions import ResourceNotFoundError

        table = await self._client()
        try:
            entity = await table.get_entity(partition_key=number[3:11], row_key=number)
        except ResourceNotFoundError:
            return None
        if entity.get("OwnerKey") != caller.owner_key:
            return None
        return self._from_entity(entity)


SERVICENOW_STATES = {
    "1": "new",
    "2": "in_progress",
    "3": "on_hold",
    "6": "resolved",
    "7": "closed",
}
_QUERY_SAFE = re.compile(r"[\w.@+:\-]{1,128}")
_NUMBER_SAFE = re.compile(r"[A-Z0-9\-]{3,32}")
SERVICENOW_URGENCY = {"high": "1", "normal": "2", "low": "3"}
SERVICENOW_URGENCY_BACK = {value: key for key, value in SERVICENOW_URGENCY.items()}


class ServiceNowTicketStore:
    """ServiceNow incidents through the Table API, with basic authentication.

    A guest incident carries its guest session in ``correlation_id``, which
    scopes listing exactly as the table store's owner key does.
    """

    system: System = "servicenow"
    FIELDS = "number,sys_id,short_description,description,state,urgency,sys_created_on"

    def __init__(
        self, instance_url: str, username: str = "", password: str = "", transport=None
    ):
        self.base = instance_url.rstrip("/") + "/"
        headers = {"Accept": "application/json"}
        if username:
            token = base64.b64encode(f"{username}:{password}".encode()).decode()
            headers["Authorization"] = f"Basic {token}"
        self.client = httpx.AsyncClient(
            headers=headers, transport=transport, timeout=20.0
        )

    def _url(self, sys_id: str | None) -> str | None:
        if not sys_id:
            return None
        return f"{self.base}nav_to.do?uri=incident.do%3Fsys_id%3D{sys_id}"

    def _from_row(self, row: dict, caller: Person) -> Ticket:
        created = row.get("sys_created_on") or ""
        try:
            when = datetime.fromisoformat(created.replace(" ", "T")).replace(tzinfo=UTC)
        except ValueError:
            when = datetime.now(UTC)
        return _ticket(
            row.get("number", ""),
            row.get("short_description", ""),
            row.get("description") or None,
            caller,
            when,
            status=SERVICENOW_STATES.get(str(row.get("state", "1")), "new"),
            urgency=SERVICENOW_URGENCY_BACK.get(str(row.get("urgency", "2")), "normal"),
            url=self._url(row.get("sys_id")),
        )

    async def create(self, caller, short_description, description, urgency):
        body: dict[str, str] = {
            "short_description": short_description,
            "caller_id": caller.person.email,
            "urgency": SERVICENOW_URGENCY.get(urgency, "2"),
        }
        if description:
            body["description"] = description
        if caller.kind == "guest" and caller.guest_session:
            body["correlation_id"] = f"guest:{caller.guest_session}"
        response = await self.client.post(
            f"{self.base}api/now/table/incident", json=body
        )
        response.raise_for_status()
        result = (response.json() or {}).get("result") or {}
        ticket = self._from_row(result, caller.person)
        return ticket.model_copy(
            update={
                "short_description": short_description,
                "description": description or None,
                "urgency": urgency,
                "created_at": datetime.now(UTC),
            }
        )

    def _query(self, caller: Caller) -> str | None:
        # An encoded query joins terms with ^, so a value that carries one
        # could widen the query; such a caller lists nothing.
        if caller.owner_key is None or not _QUERY_SAFE.fullmatch(caller.owner_key):
            return None
        if caller.kind == "guest":
            return f"correlation_id={caller.owner_key}"
        return f"caller_id.email={caller.person.email}"

    async def list(self, caller):
        query = self._query(caller)
        if query is None:
            return []
        response = await self.client.get(
            f"{self.base}api/now/table/incident",
            params={
                "sysparm_query": f"{query}^ORDERBYDESCsys_created_on",
                "sysparm_limit": str(LIST_LIMIT),
                "sysparm_fields": self.FIELDS,
            },
        )
        response.raise_for_status()
        return [
            self._from_row(row, caller.person)
            for row in (response.json() or {}).get("result", [])
        ]

    async def get(self, caller, number):
        query = self._query(caller)
        if query is None or not _NUMBER_SAFE.fullmatch(number):
            return None
        response = await self.client.get(
            f"{self.base}api/now/table/incident",
            params={
                "sysparm_query": f"{query}^number={number}",
                "sysparm_limit": "1",
                "sysparm_fields": self.FIELDS,
            },
        )
        response.raise_for_status()
        rows = (response.json() or {}).get("result", [])
        return self._from_row(rows[0], caller.person) if rows else None
