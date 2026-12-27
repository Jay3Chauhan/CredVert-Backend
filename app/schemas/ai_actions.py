"""Changes to the wallet or shortlist that a person asks for in chat."""

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class WalletFields(BaseModel):
    """What the wallet stores about a card. Never a full number, CVV, or expiry."""

    nickname: Optional[str] = Field(None, max_length=40)
    last_4_digits: Optional[str] = Field(None, pattern=r"^\d{4}$")
    statement_day: Optional[int] = Field(None, ge=1, le=31)
    due_day: Optional[int] = Field(None, ge=1, le=31)
    anniversary_month: Optional[int] = Field(None, ge=1, le=12)

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class ActionCard(BaseModel):
    id: int = Field(..., description="Catalog card id")
    slug: str
    name: str
    bank: str
    image_url: Optional[str] = None
    network: Optional[str] = None
    user_card_id: Optional[int] = Field(None, description="Set when this is a card in the wallet")
    nickname: Optional[str] = None
    last_4_digits: Optional[str] = None


class ActionItem(BaseModel):
    card: Optional[ActionCard] = Field(None, description="Null when the person must pick one")
    options: list[ActionCard] = Field([], description="Other matches or network versions")
    fields: WalletFields = Field(default_factory=WalletFields, description="Values to save")
    current: Optional[WalletFields] = Field(None, description="Values now, for an update")
    note: Optional[str] = None


ActionType = Literal[
    "wallet_add", "wallet_update", "wallet_remove", "shortlist_add", "shortlist_remove"
]
ActionStatus = Literal[
    "proposed",  # waiting for confirm or cancel
    "needs_card",  # the person must name or pick a card
    "needs_sign_in",
    "done",
    "cancelled",
    "replaced",  # a later message changed it
]


class ChatAction(BaseModel):
    type: ActionType
    status: ActionStatus
    items: list[ActionItem] = []


class ActionChoice(BaseModel):
    """The person's final values for one item. They may have edited the form."""

    card_id: int
    user_card_id: Optional[int] = None
    fields: WalletFields = Field(default_factory=WalletFields)


class ActionDecision(BaseModel):
    decision: Literal["confirm", "cancel"]
    items: list[ActionChoice] = Field([], description="Omit to accept the proposal as it is")


class ActionResult(BaseModel):
    action: ChatAction
    message: str


class ActionUpdate(BaseModel):
    """Tells the app that an earlier message's action has changed."""

    message_id: int
    status: ActionStatus


class WalletCardView(BaseModel):
    user_card_id: int
    card: ActionCard
    statement_day: Optional[int] = None
    due_day: Optional[int] = None
    days_until_due: Optional[int] = None
    renewal_fee: Optional[float] = Field(None, description="Null when not published")
