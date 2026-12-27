import { ChevronRight } from 'lucide-react';
import type { ChatCard } from '@/lib/assistant';
import { feeText, inr, reward } from '@/lib/format';
import { CardArt } from './CardArt';

/** The cards in an answer. Each row opens the card's details. */
export function CardList({ cards, onOpen }: { cards: ChatCard[]; onOpen: (slug: string) => void }) {
  return (
    <ul className="card-box divide-y divide-line">
      {cards.map((card) => {
        const { value, note } = reward(card);
        return (
          <li key={card.id}>
            <button
              type="button"
              onClick={() => onOpen(card.slug)}
              className="flex w-full items-center gap-3 px-3 py-3 text-left transition-colors hover:bg-gold-dim sm:px-4"
            >
              <CardArt url={card.image_url} size="md" />
              <span className="min-w-0 flex-1">
                <span className="block font-semibold leading-snug">{card.name}</span>
                <span className="mt-0.5 block text-sm text-soft">
                  {feeText(card)}
                  {card.estimated_reward !== null && ` · earns about ${inr(card.estimated_reward)}`}
                </span>
              </span>
              <span className="shrink-0 text-right">
                <span className="block font-semibold tabular-nums">{value}</span>
                <span className="block text-xs text-muted">{note}</span>
              </span>
              <ChevronRight size={16} className="shrink-0 text-muted" />
            </button>
          </li>
        );
      })}
    </ul>
  );
}
