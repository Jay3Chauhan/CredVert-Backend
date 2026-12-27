"""
Smart Advisor Recommendation Engine.
Solves: "I have 5+ cards. Which card should I use right now for this purchase?"
Ranks user's cards based on category multipliers, base returns, exclusions, and forex markups.
"""

from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.card import CreditCard
from app.models.user_card import UserCard
from app.schemas.advisor import (
    CardRecommendationRequest,
    CardRecommendationResponse,
    RecommendedCardItem,
)
from app.services.ai.catalog import APP_CATEGORIES, GST, CatalogSnapshot, Filters, catalog_cache


class AdvisorService:
    """Intelligent recommendation engine for card selection."""

    @staticmethod
    def _evaluate_card_return(
        snapshot: CatalogSnapshot,
        card: CreditCard,
        category_slug: str,
        spend_amount: float,
        is_international: bool = False,
    ) -> tuple[float, float, float, str, Optional[str], float]:
        """
        Uses the assistant's estimate, so the app and the chat always give the same number.
        Returns: (reward_points, net_reward_value_inr, effective_return_pct, highlight, exclusion_note, forex_markup_applied)
        """
        facts = snapshot.by_id.get(card.id)
        if facts is None:  # Added since the catalog was last loaded.
            return 0.0, 0.0, 0.0, "Reward details are not available yet", None, 0.0

        forex = round(facts.forex * GST, 2) if is_international and facts.forex else 0.0
        estimate = snapshot.estimate(facts, APP_CATEGORIES.get(category_slug.lower()))
        if estimate.basis == "excluded":
            note = f"Category '{category_slug}' is an excluded spend on this card (0 rewards)."
            return 0.0, 0.0, 0.0, "Zero rewards on this category", note, forex
        points = round(spend_amount * estimate.points_per_100 / 100, 1)
        if estimate.rate is None:
            return points, 0.0, 0.0, f"{estimate.label}. Rupee value not published", None, forex

        reward = estimate.reward_on(spend_amount) or 0.0
        net = round(max(0.0, reward - spend_amount * forex / 100), 2)
        percent = round(100 * net / spend_amount, 2)
        highlight = f"{'Base rate' if estimate.basis == 'base' else 'Special rate'}: {estimate.label}"
        if reward == estimate.monthly_cap:
            highlight += " (limited by the monthly cap)"
        if forex:
            highlight += f" (net of {forex}% forex markup)"
        return points, net, percent, highlight, None, forex

    @staticmethod
    async def best_in_market(
        db: AsyncSession, snapshot: CatalogSnapshot, category_slug: str, spend_amount: float
    ) -> Optional[CreditCard]:
        """
        Best card for a category after caps and fees. It used to be the card with the highest
        advertised maximum, whatever the category, which promised savings nobody would see.
        """
        found = snapshot.search(
            Filters(category=APP_CATEGORIES.get(category_slug.lower())),
            limit=1,
            amount=spend_amount,
            # A full year's fee against one purchase would favour free cards every time.
            monthly=True,
        )
        if not found:
            return None
        return await db.scalar(
            select(CreditCard)
            .options(selectinload(CreditCard.bank))
            .where(CreditCard.id == found[0][0].id)
        )

    async def get_recommendation_for_user(
        self,
        db: AsyncSession,
        user_id: int,
        req: CardRecommendationRequest,
    ) -> CardRecommendationResponse:
        evaluated_items: List[RecommendedCardItem] = []
        insights: List[str] = []
        snapshot = await catalog_cache.get(db)

        # Case A: Explicit card IDs passed in request (e.g. Guest mode or explicit card selection)
        if req.card_ids:
            stmt = (
                select(CreditCard)
                .options(selectinload(CreditCard.bank))
                .where(CreditCard.id.in_(req.card_ids))
            )
            cards = (await db.execute(stmt)).scalars().all()

            # If user is authenticated, also check if user has custom nicknames for these cards
            user_holdings_map: Dict[int, UserCard] = {}
            if user_id > 0:
                uc_stmt = (
                    select(UserCard)
                    .where(UserCard.user_id == user_id, UserCard.card_id.in_(req.card_ids))
                )
                user_cards = (await db.execute(uc_stmt)).scalars().all()
                for uc in user_cards:
                    user_holdings_map[uc.card_id] = uc

            for c in cards:
                pts, val, eff_pct, highlight, excl, forex_applied = self._evaluate_card_return(
                    snapshot,
                    card=c,
                    category_slug=req.category_slug,
                    spend_amount=req.spend_amount,
                    is_international=req.is_international,
                )

                uc = user_holdings_map.get(c.id)
                evaluated_items.append(
                    RecommendedCardItem(
                        user_card_id=uc.id if uc else None,
                        card_id=c.id,
                        card_title=c.title,
                        card_slug=c.slug,
                        bank_name=c.bank.name if c.bank else "Bank",
                        bank_logo_url=c.bank.logo_url if c.bank else None,
                        card_image_url=c.card_image_url or c.web_logo_url,
                        nickname=uc.nickname if uc and uc.nickname else c.display_name,
                        last_4_digits=uc.last_4_digits if uc else None,
                        rank=1,
                        estimated_reward_points=pts,
                        estimated_reward_value_inr=val,
                        effective_return_percent=eff_pct,
                        forex_markup_applied=forex_applied,
                        reward_type="cashback" if "cashback" in c.slug else "points",
                        benefit_highlight=highlight,
                        notes_or_exclusions=excl,
                    )
                )

        # Case B: Authenticated user querying their stored wallet cards
        elif user_id > 0:
            stmt = (
                select(UserCard)
                .options(
                    selectinload(UserCard.card).selectinload(CreditCard.bank),
                )
                .where(UserCard.user_id == user_id, UserCard.is_active == True)
            )
            user_cards = (await db.execute(stmt)).scalars().all()

            if not user_cards:
                insights.append(
                    "You haven't added any cards to your wallet yet. Displaying market benchmark recommendations."
                )
            else:
                for uc in user_cards:
                    c = uc.card
                    pts, val, eff_pct, highlight, excl, forex_applied = self._evaluate_card_return(
                        snapshot,
                        card=c,
                        category_slug=req.category_slug,
                        spend_amount=req.spend_amount,
                        is_international=req.is_international,
                    )

                    evaluated_items.append(
                        RecommendedCardItem(
                            user_card_id=uc.id,
                            card_id=c.id,
                            card_title=c.title,
                            card_slug=c.slug,
                            bank_name=c.bank.name if c.bank else "Bank",
                            bank_logo_url=c.bank.logo_url if c.bank else None,
                            card_image_url=c.card_image_url or c.web_logo_url,
                            nickname=uc.nickname or c.display_name,
                            last_4_digits=uc.last_4_digits,
                            rank=1,
                            estimated_reward_points=pts,
                            estimated_reward_value_inr=val,
                            effective_return_percent=eff_pct,
                            forex_markup_applied=forex_applied,
                            reward_type="cashback" if "cashback" in c.slug else "points",
                            benefit_highlight=highlight,
                            notes_or_exclusions=excl,
                        )
                    )

        # Case C: Unauthenticated guest without explicit card_ids
        else:
            insights.append(
                "Guest recommendation mode. Add cards to your wallet or supply card_ids to rank your cards."
            )

        # Sort evaluated cards by estimated monetary return descending
        evaluated_items.sort(key=lambda x: x.estimated_reward_value_inr, reverse=True)
        for i, item in enumerate(evaluated_items):
            item.rank = i + 1

        top_rec = evaluated_items[0] if evaluated_items else None
        alternatives = evaluated_items[1:] if len(evaluated_items) > 1 else []

        if top_rec:
            insights.append(
                f"Use '{top_rec.nickname}' for a projected return of ₹{top_rec.estimated_reward_value_inr:.2f} ({top_rec.effective_return_percent}% effective return)."
            )
            if req.is_international and top_rec.forex_markup_applied > 0:
                insights.append(
                    f"Deducted {top_rec.forex_markup_applied}% forex markup (inclusive of 18% GST) for foreign currency spend."
                )

        # 2. Find Overall Market Benchmark Card
        best_m = await self.best_in_market(db, snapshot, req.category_slug, req.spend_amount)
        market_benchmark: Optional[RecommendedCardItem] = None
        if best_m:
            m_pts, m_val, m_eff_pct, m_hl, _, m_forex = self._evaluate_card_return(
                snapshot, best_m, req.category_slug, req.spend_amount, req.is_international
            )
            market_benchmark = RecommendedCardItem(
                card_id=best_m.id,
                card_title=best_m.title,
                card_slug=best_m.slug,
                bank_name=best_m.bank.name if best_m.bank else "Bank",
                bank_logo_url=best_m.bank.logo_url if best_m.bank else None,
                card_image_url=best_m.card_image_url or best_m.web_logo_url,
                rank=1,
                estimated_reward_points=m_pts,
                estimated_reward_value_inr=m_val,
                effective_return_percent=m_eff_pct,
                forex_markup_applied=m_forex,
                benefit_highlight=m_hl,
            )

        return CardRecommendationResponse(
            category_slug=req.category_slug,
            spend_amount=req.spend_amount,
            top_recommendation=top_rec,
            alternative_cards=alternatives,
            market_benchmark_card=market_benchmark,
            insights=insights,
        )


# Global Singleton Advisor Service
advisor_service = AdvisorService()
