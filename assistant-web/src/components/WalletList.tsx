import type { WalletCard } from '@/lib/assistant';
import { dueText, nth } from '@/lib/format';
import { CardArt } from './CardArt';

interface Props {
  cards: WalletCard[];
  onOpen: (card: WalletCard) => void;
}

/** The person's own cards, soonest payment first. */
export function WalletList({ cards, onOpen }: Props) {
  const sorted = [...cards].sort((a, b) => (a.days_until_due ?? 99) - (b.days_until_due ?? 99));
  return (
    <ul className="card-box divide-y divide-line">
      {sorted.map((item) => {
        const { card, days_until_due: days } = item;
        const facts = [
          card.last_4_digits && `•• ${card.last_4_digits}`,
          item.statement_day && `bill on the ${nth(item.statement_day)}`,
          item.due_day ? `due on the ${nth(item.due_day)}` : 'no due day yet',
        ].filter(Boolean);
        return (
          <li key={item.user_card_id}>
            <button
              type="button"
              className="flex w-full items-center gap-3 px-3 py-3 text-left transition-colors hover:bg-gold-dim sm:px-4"
              onClick={() => onOpen(item)}
            >
              <CardArt url={card.image_url} />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-semibold leading-snug">
                  {card.nickname ?? card.name}
                </span>
                <span className="block text-sm text-soft">{facts.join(' · ')}</span>
              </span>
              {days !== null && (
                <span
                  className={`shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${
                    days <= 3 ? 'bg-warn-dim text-warn' : 'bg-good-dim text-good'
                  }`}
                >
                  {dueText(days)}
                </span>
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}
