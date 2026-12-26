"""What every way to sign in is. It proves who somebody is, however it likes, and hands over a
`Proof`; the service makes of it an identity, a visitor and a session
(`takeone_visitors.api.door.let_in`). So a method knows nothing of sessions or cookies, and
nobody else knows of its codes, passwords or providers."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass

from ninja import Router
from takeone_core.contracts.declaration import Setting


@dataclass(frozen=True)
class Proof:
    """What a method proved: its `subject` (what the method knows the person by: an email, or a
    provider's id), and an `email` that is surely theirs, or None.

    Profiles are joined by email: whoever proves it gets the profile that has it. So a method
    gives one only when it has seen that the person reads that inbox, or when a provider says it
    has verified it. An email that somebody merely typed is never a proof."""

    subject: str
    email: str | None


class SignInMethod(ABC):
    # In its addresses (`/_tk/api/visitors/sign-in/<name>…`), on the identities it makes, and the
    # name of its form in the kit. For good: a visitor's identity has it.
    name: str
    # The owner's switch.
    setting: Setting
    # Its own tables that a download of the visitors leaves out, each with the reason; and those
    # of them that also stay behind when the website moves (declaration.Data.stays).
    private: Mapping[str, str] = {}
    stays: Mapping[str, str] = {}

    @abstractmethod
    def router(self) -> Router:
        """Its addresses, each behind `takeone_visitors.api.door.method_door`."""

    def delete_expired(self) -> None:
        """What of its own is over and may go; asked every day."""
        return

    def delete_all(self) -> None:
        """Everything of its own that doesn't go with the visitors, when the owner deletes the
        module's data."""
        return
