import {
  BookOpen,
  Check,
  Copy,
  CreditCard,
  RotateCcw,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  TriangleAlert,
} from 'lucide-react';
import { useState } from 'react';
import type { ActionItem, ChatSource } from '@/lib/assistant';
import { seconds } from '@/lib/format';
import type { ChatMessage } from '@/lib/useChat';
import { ActionCard } from './ActionCard';
import { Answer } from './Answer';
import { CardList } from './CardList';
import { WalletList } from './WalletList';

interface Props {
  message: ChatMessage;
  isLast: boolean;
  isAnswering: boolean;
  showDetails: boolean;
  onSend: (text: string) => void;
  onRetry: (message: ChatMessage) => void;
  onUseAi: (message: ChatMessage, always: boolean) => void;
  onRate: (message: ChatMessage, rating: 1 | -1) => void;
  onDecide: (message: ChatMessage, decision: 'confirm' | 'cancel', items: ActionItem[]) => Promise<void>;
  onOpenCard: (slug: string) => void;
  onOpenWallet: () => void;
  onSignIn: () => void;
}

export function Reply(props: Props) {
  const { message, isLast, isAnswering, showDetails, onOpenCard } = props;
  const [isCopied, setIsCopied] = useState(false);
  const { meta, done, state, text } = message;
  const isOver = state !== 'waiting' && state !== 'writing';
  const cited = meta?.sources.filter((s) => done?.cited.includes(s.n)) ?? [];
  const sourceId = (n: number) => `${message.id}-source-${n}`;

  function showSource(n: number) {
    const source = document.getElementById(sourceId(n));
    source?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    source?.querySelector<HTMLElement>('button, a')?.focus({ preventScroll: true });
  }

  return (
    <article className="space-y-4" aria-busy={!isOver}>
      {state === 'waiting' && (
        <p role="status" className="flex items-center gap-2.5 text-[15px] text-muted">
          <Sparkles size={16} className="animate-pulse text-gold" />
          {meta ? 'Writing your answer…' : 'Looking through the cards…'}
        </p>
      )}
      {text && <Answer text={text} sourceNumbers={meta?.sources.map((s) => s.n) ?? []} onCite={showSource} />}
      {state === 'stopped' && <p className="text-sm text-muted">You stopped this answer.</p>}
      {state === 'failed' && (
        <div
          role="alert"
          className="card-box flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-sm"
        >
          <span className="text-bad">{message.error}</span>
          <button
            type="button"
            className="btn-plain"
            disabled={isAnswering}
            onClick={() => props.onRetry(message)}
          >
            <RotateCcw size={15} /> Try again
          </button>
        </div>
      )}

      {state === 'done' && meta?.action && (
        <ActionCard
          key={meta.action.status}
          action={meta.action}
          onDecide={(decision, items) => props.onDecide(message, decision, items)}
          onSignIn={props.onSignIn}
        />
      )}
      {isOver && meta && meta.wallet.length > 0 && (
        <WalletList cards={meta.wallet} onOpen={props.onOpenWallet} />
      )}
      {isOver && meta && meta.cards.length > 0 && <CardList cards={meta.cards} onOpen={onOpenCard} />}

      {done?.notices.map((notice) => (
        <p
          key={notice}
          className="flex gap-2.5 rounded-xl bg-warn-dim px-3.5 py-2.5 text-sm leading-5 text-warn"
        >
          <TriangleAlert size={16} className="mt-0.5 shrink-0" />
          {notice}
        </p>
      ))}

      {isOver && meta?.needs_wallet && isLast && (
        <div className="card-box flex flex-wrap items-center gap-x-4 gap-y-3 px-4 py-3 text-sm">
          <p className="min-w-52 flex-1 leading-5 text-soft">
            This came straight from your card data. An AI answer can explain more. It sees only the names of
            your cards.
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              className="btn-plain"
              disabled={isAnswering}
              onClick={() => props.onUseAi(message, false)}
            >
              Just once
            </button>
            <button
              type="button"
              className="btn-plain"
              disabled={isAnswering}
              onClick={() => props.onUseAi(message, true)}
            >
              Always allow
            </button>
          </div>
        </div>
      )}

      {isOver && text && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {cited.length > 0 && (
            <ol className="flex min-w-0 flex-1 flex-wrap gap-1.5" aria-label="Sources">
              {cited.map((source) => (
                <li key={source.n} id={sourceId(source.n)}>
                  <SourceChip source={source} onOpenCard={onOpenCard} />
                </li>
              ))}
            </ol>
          )}
          <div className="-mx-2 flex">
            <button
              type="button"
              className="btn-icon"
              aria-label="Copy answer"
              onClick={async () => {
                await navigator.clipboard.writeText(text.replace(/\s*\[\d+(?:,\s*\d+)*\]/g, ''));
                setIsCopied(true);
                setTimeout(() => setIsCopied(false), 1500);
              }}
            >
              {isCopied ? <Check size={16} /> : <Copy size={16} />}
            </button>
            {done?.message_id && !meta?.action && (
              <>
                <button
                  type="button"
                  className={`btn-icon ${message.rating === 1 ? 'text-good' : ''}`}
                  aria-label="Good answer"
                  aria-pressed={message.rating === 1}
                  onClick={() => props.onRate(message, 1)}
                >
                  <ThumbsUp size={16} />
                </button>
                <button
                  type="button"
                  className={`btn-icon ${message.rating === -1 ? 'text-bad' : ''}`}
                  aria-label="Bad answer"
                  aria-pressed={message.rating === -1}
                  onClick={() => props.onRate(message, -1)}
                >
                  <ThumbsDown size={16} />
                </button>
              </>
            )}
          </div>
        </div>
      )}

      {showDetails && message.request && <Details message={message} />}

      {isLast && !isAnswering && done && done.suggestions.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {done.suggestions.map((s) => (
            <button key={s} type="button" className="chip" onClick={() => props.onSend(s)}>
              {s}
            </button>
          ))}
        </div>
      )}
    </article>
  );
}

function SourceChip({ source, onOpenCard }: { source: ChatSource; onOpenCard: (slug: string) => void }) {
  const shape =
    'inline-flex max-w-64 items-center gap-1.5 rounded-lg border border-line px-2 py-1 text-xs text-soft';
  const active = `${shape} transition-colors hover:border-strong hover:text-ink`;
  const label = (
    <>
      {source.type === 'card' ? (
        <CreditCard size={13} className="shrink-0" />
      ) : (
        <BookOpen size={13} className="shrink-0" />
      )}
      <span className="truncate">{source.title}</span>
      <span className="font-semibold text-gold">{source.n}</span>
    </>
  );
  if (source.type === 'card' && source.card_slug) {
    return (
      <button type="button" className={active} onClick={() => onOpenCard(source.card_slug!)}>
        {label}
      </button>
    );
  }
  if (source.url) {
    return (
      <a href={source.url} target="_blank" rel="noreferrer" className={active}>
        {label}
      </a>
    );
  }
  return <span className={shape}>{label}</span>;
}

const MODES = { llm: 'AI model', cached: 'Saved AI answer', basic: 'No AI used' };

/** What the backend sent, for checking the API while building the app. */
function Details({ message }: { message: ChatMessage }) {
  const { request, meta, done, firstTextMs, totalMs, state } = message;
  const facts = [
    done && MODES[done.mode],
    firstTextMs !== undefined && `first words after ${seconds(firstTextMs)}`,
    totalMs !== undefined && `finished in ${seconds(totalMs)}`,
    meta && `sources: ${meta.sources.length} sent, ${done?.cited.length ?? 0} used`,
  ].filter(Boolean);
  const empty = state === 'waiting' ? 'Waiting for the backend' : 'No answer received';
  return (
    <details className="rounded-xl border border-dashed border-strong px-3 py-2 text-xs text-soft">
      <summary className="cursor-pointer">{facts.join(' · ') || empty}</summary>
      <pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap leading-5">
        {JSON.stringify({ request, meta, done }, null, 2)}
      </pre>
    </details>
  );
}
