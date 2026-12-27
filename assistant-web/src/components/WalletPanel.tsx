import { ArrowLeft, Plus, Trash2, Wallet } from 'lucide-react';
import { useEffect, useState } from 'react';
import { call } from '@/lib/api';
import type { WalletCard, WalletFields } from '@/lib/assistant';
import { CardArt } from './CardArt';
import { CardFields, digitsAreValid } from './CardFields';
import { Panel } from './Panel';
import { WalletList } from './WalletList';

interface Suggestion {
  id: number;
  title: string;
  card_image_url: string | null;
}

interface SavedCard {
  id: number;
  card_id: number;
  card: { slug: string; title: string; card_image_url: string | null };
}

interface Props {
  cards: WalletCard[];
  onChanged: () => Promise<void>;
  onOpenCard: (slug: string) => void;
  onClose: () => void;
}

const shortName = (title: string) => title.replace(/ credit card$/i, '');

export function WalletPanel({ cards, onChanged, onOpenCard, onClose }: Props) {
  const [tab, setTab] = useState<'mine' | 'saved'>('mine');
  const [editing, setEditing] = useState<WalletCard | null>(null);

  return (
    <Panel title={editing ? 'Edit card' : 'Cards'} onClose={onClose}>
      {editing ? (
        <EditCard
          item={editing}
          onBack={() => setEditing(null)}
          onSaved={async () => {
            await onChanged();
            setEditing(null);
          }}
        />
      ) : (
        <>
          <div role="tablist" className="mb-4 grid grid-cols-2 rounded-xl bg-canvas p-1 text-sm font-medium">
            {(['mine', 'saved'] as const).map((name) => (
              <button
                key={name}
                type="button"
                role="tab"
                aria-selected={tab === name}
                onClick={() => setTab(name)}
                className={`min-h-9 rounded-lg ${tab === name ? 'bg-raised text-ink shadow-sm' : 'text-soft'}`}
              >
                {name === 'mine' ? 'My wallet' : 'Saved for later'}
              </button>
            ))}
          </div>
          {tab === 'mine' ? (
            <Mine cards={cards} onChanged={onChanged} onEdit={setEditing} />
          ) : (
            <Saved onOpenCard={onOpenCard} />
          )}
        </>
      )}
    </Panel>
  );
}

interface MineProps {
  cards: WalletCard[];
  onChanged: () => Promise<void>;
  onEdit: (card: WalletCard) => void;
}

function Mine({ cards, onChanged, onEdit }: MineProps) {
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<Suggestion[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const text = query.trim();
    let isCurrent = true;
    const timer = setTimeout(async () => {
      const list =
        text.length < 2
          ? null
          : await call<Suggestion[]>(`/search/suggest?q=${encodeURIComponent(text)}`).catch(() => []);
      if (isCurrent) setFound(list);
    }, 220);
    return () => {
      isCurrent = false;
      clearTimeout(timer);
    };
  }, [query]);

  async function add(card: Suggestion) {
    setError('');
    try {
      await call('/user-cards', 'POST', { card_id: card.id, nickname: shortName(card.title) });
      setQuery('');
      await onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <>
      <input
        className="field"
        type="search"
        placeholder="Add a card: type its name"
        aria-label="Search for a card to add"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
      />
      {found && (
        <ul className="card-box mt-2 max-h-72 divide-y divide-line overflow-y-auto">
          {found.map((card) => (
            <li key={card.id}>
              <button
                type="button"
                onClick={() => add(card)}
                className="flex w-full items-center gap-3 px-3 py-2.5 text-left text-sm hover:bg-gold-dim"
              >
                <CardArt url={card.card_image_url} />
                <span className="min-w-0 flex-1 font-medium">{shortName(card.title)}</span>
                <Plus size={16} className="text-gold" />
              </button>
            </li>
          ))}
          {found.length === 0 && (
            <li className="px-3 py-3 text-sm text-muted">No card found. Try the bank’s name.</li>
          )}
        </ul>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
      <div className="mt-4">
        {cards.length > 0 ? (
          <WalletList cards={cards} onOpen={onEdit} />
        ) : (
          <div className="rounded-2xl border border-dashed border-strong px-5 py-8 text-center">
            <Wallet size={24} className="mx-auto mb-2 text-gold" />
            <p className="font-semibold">No cards yet</p>
            <p className="mt-1 text-sm leading-6 text-soft">
              Search above, or tell the assistant: “Add HDFC Millennia ending 1234, due on the 5th”.
            </p>
          </div>
        )}
      </div>
    </>
  );
}

interface EditProps {
  item: WalletCard;
  onBack: () => void;
  onSaved: () => Promise<void>;
}

function EditCard({ item, onBack, onSaved }: EditProps) {
  const [fields, setFields] = useState<WalletFields>({
    nickname: item.card.nickname,
    last_4_digits: item.card.last_4_digits,
    statement_day: item.statement_day,
    due_day: item.due_day,
    anniversary_month: null,
  });
  const [isRemoving, setIsRemoving] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const [error, setError] = useState('');
  const path = `/user-cards/${item.user_card_id}`;

  async function run(work: Promise<unknown>) {
    setIsBusy(true);
    setError('');
    try {
      await work;
      await onSaved();
    } catch (e) {
      setError((e as Error).message);
      setIsBusy(false);
    }
  }

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const filled = Object.fromEntries(Object.entries(fields).filter(([, v]) => v !== null));
        void run(call(path, 'PATCH', filled));
      }}
    >
      <button type="button" className="chip" onClick={onBack}>
        <ArrowLeft size={15} /> All cards
      </button>
      <div className="flex items-center gap-3">
        <CardArt url={item.card.image_url} size="md" />
        <p className="font-semibold">{item.card.name}</p>
      </div>
      <CardFields fields={fields} suggestedName={item.card.name} onChange={setFields} />
      {error && (
        <p role="alert" className="text-sm text-bad">
          {error}
        </p>
      )}
      <button type="submit" className="btn-gold w-full" disabled={isBusy || !digitsAreValid(fields)}>
        Save changes
      </button>
      {isRemoving ? (
        <div className="flex gap-2">
          <button
            type="button"
            className="btn flex-1 border border-bad text-bad"
            disabled={isBusy}
            onClick={() => run(call(path, 'DELETE'))}
          >
            Yes, remove it
          </button>
          <button type="button" className="btn-plain flex-1" onClick={() => setIsRemoving(false)}>
            Keep it
          </button>
        </div>
      ) : (
        <button type="button" className="btn w-full text-bad" onClick={() => setIsRemoving(true)}>
          <Trash2 size={16} /> Remove from wallet
        </button>
      )}
    </form>
  );
}

function Saved({ onOpenCard }: { onOpenCard: (slug: string) => void }) {
  const [cards, setCards] = useState<SavedCard[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    call<SavedCard[]>('/saved-cards').then(setCards, (e: Error) => setError(e.message));
  }, []);

  async function remove(item: SavedCard) {
    try {
      await call(`/saved-cards/${item.card_id}`, 'DELETE');
      setCards((list) => list!.filter((c) => c.id !== item.id));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (error) {
    return (
      <p role="alert" className="text-sm text-bad">
        {error}
      </p>
    );
  }
  if (!cards) return <div className="h-24 animate-pulse rounded-2xl bg-gold-dim" />;
  if (cards.length === 0) {
    return (
      <p className="rounded-2xl border border-dashed border-strong px-5 py-8 text-center text-sm leading-6 text-soft">
        Cards you might apply for appear here. Open a card in any answer and choose “Save for later”.
      </p>
    );
  }
  return (
    <ul className="card-box divide-y divide-line">
      {cards.map((item) => (
        <li key={item.id} className="flex items-center gap-1 pr-1">
          <button
            type="button"
            className="flex min-w-0 flex-1 items-center gap-3 px-3 py-3 text-left hover:bg-gold-dim"
            onClick={() => onOpenCard(item.card.slug)}
          >
            <CardArt url={item.card.card_image_url} />
            <span className="font-medium">{shortName(item.card.title)}</span>
          </button>
          <button
            type="button"
            className="btn-icon"
            aria-label={`Remove ${shortName(item.card.title)}`}
            onClick={() => remove(item)}
          >
            <Trash2 size={16} />
          </button>
        </li>
      ))}
    </ul>
  );
}
