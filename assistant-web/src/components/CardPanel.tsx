import { Bookmark, MessageCircle, Plus } from 'lucide-react';
import { useEffect, useState } from 'react';
import { call } from '@/lib/api';
import type { CardFacts, ChatCard } from '@/lib/assistant';
import { inr } from '@/lib/format';
import { CardArt } from './CardArt';
import { Panel } from './Panel';

interface Props {
  slug: string;
  onClose: () => void;
  onAsk: (card: ChatCard) => void;
  /** Sends a message to the chat, which then shows the form to confirm. */
  onSay: (text: string) => void;
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-6 py-2.5 text-sm">
      <dt className="text-soft">{label}</dt>
      <dd className="text-right font-medium">{children}</dd>
    </div>
  );
}

const fee = (value: number | null) =>
  value === null ? 'Not listed' : value === 0 ? 'Free' : `${inr(value)} + GST`;

export function CardPanel({ slug, onClose, onAsk, onSay }: Props) {
  const [facts, setFacts] = useState<CardFacts | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    call<CardFacts>(`/ai/cards/${slug}`).then(setFacts, (e: Error) => setError(e.message));
  }, [slug]);

  const card = facts?.card;
  return (
    <Panel title={card?.name ?? 'Card details'} onClose={onClose}>
      {error && (
        <p role="alert" className="text-sm text-bad">
          {error}
        </p>
      )}
      {!facts && !error && <div className="h-64 animate-pulse rounded-2xl bg-gold-dim" />}
      {facts && card && (
        <>
          <div className="mb-4 flex justify-center rounded-2xl bg-gold-dim py-5">
            <CardArt url={card.image_url} size="lg" />
          </div>
          {!facts.open_to_new_applicants && (
            <p className="mb-3 rounded-xl bg-warn-dim px-3 py-2 text-sm text-warn">
              This card is closed to new applicants.
            </p>
          )}
          <div className="mb-4 grid grid-cols-2 gap-2">
            <button type="button" className="btn-gold" onClick={() => onAsk(card)}>
              <MessageCircle size={16} /> Ask about it
            </button>
            <button
              type="button"
              className="btn-plain"
              onClick={() => onSay(`Add ${card.name} to my wallet`)}
            >
              <Plus size={16} /> I have this card
            </button>
            <button
              type="button"
              className="btn-plain col-span-2"
              onClick={() => onSay(`Save ${card.name} for later`)}
            >
              <Bookmark size={16} /> Save for later
            </button>
          </div>
          {facts.overview && <p className="mb-2 text-sm leading-6 text-soft">{facts.overview}</p>}

          <dl className="divide-y divide-line">
            <Fact label="Joining fee">{fee(card.joining_fee)}</Fact>
            <Fact label="Renewal fee">{fee(card.renewal_fee)}</Fact>
            {!!card.renewal_fee && (
              <Fact label="Renewal fee waived at">
                {facts.waiver_spend ? `${inr(facts.waiver_spend)} a year` : 'Not listed'}
              </Fact>
            )}
            <Fact label="Forex markup">
              {facts.forex_percent === null ? 'Not listed' : `${facts.forex_percent}% + GST`}
            </Fact>
            <Fact label="Lounges">{facts.lounges.join(', ') || 'None listed'}</Fact>
            {facts.interest_percent !== null && (
              <Fact label="Interest on unpaid bills">{facts.interest_percent}% a year</Fact>
            )}
            {facts.salary_income !== null && (
              <Fact label="Typical salary">{inr(facts.salary_income)} a year</Fact>
            )}
            {facts.min_score !== null && <Fact label="Typical credit score">{facts.min_score}+</Fact>}
            {facts.needs_deposit && <Fact label="Fixed deposit">Needed</Fact>}
          </dl>

          {facts.earn.length > 0 && (
            <>
              <h3 className="mb-1 mt-5 font-semibold">What it earns</h3>
              <ul className="divide-y divide-line">
                {facts.earn.map((row, i) => (
                  <li key={i} className="flex justify-between gap-4 py-2.5 text-sm">
                    <span>
                      <span className="block font-medium">{row.name}</span>
                      <span className="text-soft">{row.earns}</span>
                      {row.cap && <span className="block text-xs text-muted">{row.cap}</span>}
                    </span>
                    {row.percent !== null && (
                      <span className="shrink-0 font-semibold tabular-nums">
                        {row.is_estimate && '~'}
                        {row.percent}%
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
          {facts.earn_hidden > 0 && (
            <p className="mt-2 text-sm text-muted">
              {facts.earn_hidden} more earn {facts.earn_hidden === 1 ? 'rate exists' : 'rates exist'} that our
              data does not list. Check the bank’s site.
            </p>
          )}
          {facts.exclusions.length > 0 && (
            <>
              <h3 className="mb-1.5 mt-5 font-semibold">Earns nothing on</h3>
              <p className="text-sm leading-6 text-soft">{facts.exclusions.join(', ')}</p>
            </>
          )}
          <p className="mt-5 text-xs text-muted">~ marks an estimate. Fees do not include 18% GST.</p>
        </>
      )}
    </Panel>
  );
}
