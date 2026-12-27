"""AI assistant request and response schemas."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.ai_actions import ActionUpdate, ChatAction, WalletCardView


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1000)
    conversation_id: Optional[str] = Field(
        None, max_length=36, description="Omit to start a new chat"
    )
    card_id: Optional[int] = Field(
        None, description="The card on screen, for 'ask about this card'"
    )
    use_wallet: bool = Field(
        False,
        description="The user agreed to share the names of their wallet cards for this question",
    )

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Message cannot be blank")
        return value.strip()


class ChatCard(BaseModel):
    id: int
    slug: str
    name: str
    bank: str
    image_url: Optional[str] = None
    network: Optional[str] = None
    joining_fee: Optional[float] = Field(None, description="Null when not published")
    renewal_fee: Optional[float] = Field(None, description="Null when not published")
    lifetime_free: bool
    rate_percent: Optional[float] = Field(
        None, description="Estimated return for the question's category"
    )
    rate_label: Optional[str] = None
    rate_is_estimate: bool = Field(True, description="False for cashback and stated point values")
    rate_up_to: Optional[float] = Field(
        None, description="Set when better rates exist but our data does not say on which spends"
    )
    estimated_reward: Optional[float] = Field(None, description="Rupees on the amount asked about")


class EarnRow(BaseModel):
    name: str
    earns: str = Field(..., description="As published, such as '5 Reward Points per ₹150'")
    percent: Optional[float] = Field(None, description="Null when the value is not known")
    is_estimate: bool = True
    cap: Optional[str] = None


class CardFactsResponse(BaseModel):
    """One card as the assistant knows it. Null means the source does not say."""

    card: ChatCard
    overview: Optional[str] = None
    best_suited: Optional[str] = None
    waiver_spend: Optional[float] = None
    forex_percent: Optional[float] = Field(None, description="Before 18% GST")
    interest_percent: Optional[float] = None
    lounges: list[str] = []
    salary_income: Optional[float] = None
    min_score: Optional[float] = None
    needs_deposit: bool = False
    open_to_new_applicants: bool = True
    earn: list[EarnRow] = []
    earn_hidden: int = Field(0, description="Earn rates that exist but are not in our data")
    exclusions: list[str] = []


class ChatSource(BaseModel):
    n: int = Field(..., description="Matches [n] in the answer")
    title: str
    type: Literal["card", "guide"]
    card_slug: Optional[str] = None
    url: Optional[str] = None


class ChatAnswer(BaseModel):
    conversation_id: str
    message_id: Optional[int] = Field(None, description="Null if the reply could not be saved")
    answer: str = Field(..., description="Markdown")
    mode: Literal["llm", "cached", "basic"]
    cards: list[ChatCard] = []
    sources: list[ChatSource] = []
    cited: list[int] = Field([], description="Source numbers the answer used")
    suggestions: list[str] = []
    notices: list[str] = Field([], description="Short warnings to show under the answer")
    needs_wallet: bool = Field(
        False,
        description="Answered from the wallet without AI. Resend with use_wallet for an AI answer",
    )
    action: Optional[ChatAction] = Field(None, description="A change to confirm, edit, or cancel")
    wallet: list[WalletCardView] = Field([], description="The person's own cards, when asked for")
    updated_action: Optional[ActionUpdate] = None


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    rating: Optional[int] = None
    cards: list[ChatCard] = []
    sources: list[ChatSource] = []
    cited: list[int] = []
    suggestions: list[str] = []
    notices: list[str] = []
    needs_wallet: bool = False
    action: Optional[ChatAction] = None
    wallet: list[WalletCardView] = []


class ConversationDetail(ConversationSummary):
    messages: list[MessageResponse]


class FeedbackRequest(BaseModel):
    rating: Literal[-1, 1]
    comment: Optional[str] = Field(None, max_length=500)


class AssistantStatus(BaseModel):
    enabled: bool
    mode: Literal["llm", "basic"]
    max_message_chars: int = 1000
    suggestions: list[str]
    disclaimer: str


class IndexStats(BaseModel):
    passages: int
    embedded: int
    last_updated: Optional[datetime] = None
    embeddings_configured: bool
    llm_configured: bool
    llm_calls_today: int
    llm_daily_limit: int
    ratings_up: int
    ratings_down: int
