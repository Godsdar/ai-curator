"""What the rest of the application knows about a CRM.

Business code depends only on this file. Which CRM it is, only worker.py knows.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Contact:
    full_name: str
    email: str
    phone: str


@dataclass(frozen=True)
class Deal:
    # Our own number of the deal. A search by it answers "was it created already?".
    origin_id: str
    title: str
    contact_id: str
    # A person who is in the CRM already may have given another phone this time.
    comment: str
    # Empty means the default of the CRM.
    pipeline_id: int | None = None
    stage_id: str | None = None
    responsible_id: int | None = None


class CrmError(Exception):
    """The code goes to the logs and to the administrator. The CRM's own text may quote the data."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class CrmUnavailable(CrmError):
    """Network, overload, a limit. Another attempt may help."""


class CrmRejected(CrmError):
    """A wrong address, missing rights, a wrong setting. The same request will fail again."""


class Crm(Protocol):
    async def find_deal(self, origin_id: str) -> str | None: ...

    async def create_deal(self, deal: Deal) -> str: ...

    async def find_contact(self, contact: Contact) -> str | None: ...

    async def create_contact(self, contact: Contact, *, origin_id: str) -> str: ...
