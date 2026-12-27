import { Bookmark, Check, CircleSlash, LogIn, Pencil, Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';
import type { ActionCard as Card, ActionItem, ActionType, ChatAction, WalletFields } from '@/lib/assistant';
import { nth } from '@/lib/format';
import { CardArt } from './CardArt';
import { CardFields, digitsAreValid } from './CardFields';

interface Props {
  action: ChatAction;
  onDecide: (decision: 'confirm' | 'cancel', items: ActionItem[]) => Promise<void>;
  onSignIn: () => void;
}

const TEXT: Record<ActionType, { title: string; confirm: string; done: string; icon: React.ReactNode }> = {
  wallet_add: {
    title: 'Add to your wallet',
    confirm: 'Add card',
    done: 'Added to your wallet',
    icon: <Plus size={16} />,
  },
  wallet_update: {
    title: 'Update your card',
    confirm: 'Save changes',
    done: 'Changes saved',
    icon: <Pencil size={16} />,
  },
  wallet_remove: {
    title: 'Remove from your wallet',
    confirm: 'Remove card',
    done: 'Removed from your wallet',
    icon: <Trash2 size={16} />,
  },
  shortlist_add: {
    title: 'Save for later',
    confirm: 'Save card',
    done: 'Saved for later',
    icon: <Bookmark size={16} />,
  },
  shortlist_remove: {
    title: 'Remove from saved cards',
    confirm: 'Remove',
    done: 'Removed from saved cards',
    icon: <Trash2 size={16} />,
  },
};

function summary(card: Card, fields: WalletFields): string {
  const digits = fields.last_4_digits ?? card.last_4_digits;
  return [
    digits ? `•• ${digits}` : card.bank,
    fields.statement_day && `bill on the ${nth(fields.statement_day)}`,
    fields.due_day && `due on the ${nth(fields.due_day)}`,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** A change the assistant proposes. The person can edit it, and only they can confirm it. */
export function ActionCard({ action, onDecide, onSignIn }: Props) {
  const [items, setItems] = useState(action.items);
  const [isBusy, setIsBusy] = useState(false);
  const [error, setError] = useState('');
  const text = TEXT[action.type];
  const { status } = action;

  if (status === 'replaced' || (status === 'needs_card' && items.length === 0)) return null;
  if (status === 'cancelled') {
    return (
      <p className="flex items-center gap-2 text-sm text-muted">
        <CircleSlash size={15} /> Cancelled. Nothing was changed.
      </p>
    );
  }

  const isDone = status === 'done';
  const isOpen = status === 'proposed' || status === 'needs_card';
  const hasForm = action.type === 'wallet_add' || action.type === 'wallet_update';
  const hasChanges =
    action.type !== 'wallet_update' || items.some((i) => Object.values(i.fields).some((v) => v !== null));
  const isReady = hasChanges && items.every((i) => i.card && digitsAreValid(i.fields));

  const setItem = (index: number, change: Partial<ActionItem>) =>
    setItems((list) => list.map((item, i) => (i === index ? { ...item, ...change } : item)));

  async function decide(decision: 'confirm' | 'cancel') {
    setIsBusy(true);
    setError('');
    try {
      await onDecide(decision, decision === 'confirm' ? items : []);
    } catch (e) {
      setError((e as Error).message);
      setIsBusy(false);
    }
  }

  return (
    <section
      aria-label={isDone ? text.done : text.title}
      className={`card-box animate-rise ${isDone ? '' : 'border-strong'}`}
    >
      <h3
        className={`flex items-center gap-2 px-4 pt-3.5 text-sm font-semibold ${isDone ? 'text-good' : 'text-gold'}`}
      >
        {isDone ? <Check size={16} /> : text.icon}
        {isDone ? text.done : text.title}
      </h3>
      <div className="divide-y divide-line">
        {(isOpen ? items : action.items).map((item, index) => (
          <div key={index} className="space-y-3 px-4 py-3.5">
            {item.card ? (
              <div className="flex items-center gap-3">
                <CardArt url={item.card.image_url} size="md" />
                <div className="min-w-0 flex-1">
                  <p className="font-semibold leading-snug">
                    {(action.type !== 'wallet_add' || isDone) && item.card.nickname
                      ? item.card.nickname
                      : item.card.name}
                  </p>
                  <p className="text-sm text-soft">{summary(item.card, item.fields)}</p>
                </div>
              </div>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2" role="group" aria-label="Choose a card">
                {item.options.map((option) => (
                  <button
                    key={`${option.id}-${option.user_card_id}`}
                    type="button"
                    onClick={() => setItem(index, { card: option })}
                    className="flex items-center gap-3 rounded-xl border border-line p-2.5 text-left hover:border-gold"
                  >
                    <CardArt url={option.image_url} />
                    <span className="min-w-0 text-sm">
                      <span className="block font-semibold leading-snug">{option.nickname ?? option.name}</span>
                      <span className="text-soft">
                        {option.last_4_digits ? `•• ${option.last_4_digits}` : option.bank}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            )}
            {item.note && <p className="text-sm text-warn">{item.note}</p>}
            {isOpen && item.card && hasForm && (
              <>
                {action.type === 'wallet_add' && item.options.length > 1 && (
                  <label className="block text-xs font-medium text-soft">
                    Version of this card
                    <select
                      className="field mt-1"
                      value={item.card.id}
                      onChange={(e) =>
                        setItem(index, { card: item.options.find((o) => o.id === Number(e.target.value))! })
                      }
                    >
                      {item.options.map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <CardFields
                  fields={item.fields}
                  current={item.current}
                  suggestedName={item.card.name}
                  onChange={(fields) => setItem(index, { fields })}
                />
              </>
            )}
          </div>
        ))}
      </div>
      {error && (
        <p role="alert" className="px-4 pb-3 text-sm text-bad">
          {error}
        </p>
      )}
      {isOpen && (
        <div className="flex gap-2 border-t border-line px-4 py-3">
          <button
            type="button"
            className={action.type === 'wallet_remove' ? 'btn border border-bad text-bad' : 'btn-gold'}
            disabled={!isReady || isBusy}
            onClick={() => decide('confirm')}
          >
            {isBusy
              ? 'Saving…'
              : action.type === 'wallet_add' && items.length > 1
                ? `Add ${items.length} cards`
                : text.confirm}
          </button>
          <button type="button" className="btn-plain" disabled={isBusy} onClick={() => decide('cancel')}>
            Cancel
          </button>
        </div>
      )}
      {status === 'needs_sign_in' && (
        <div className="border-t border-line px-4 py-3">
          <button type="button" className="btn-gold" onClick={onSignIn}>
            <LogIn size={16} /> Sign in to continue
          </button>
        </div>
      )}
    </section>
  );
}
