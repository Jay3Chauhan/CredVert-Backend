import { ArrowUp, CreditCard, ShieldCheck, Square, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { ChatCard } from '@/lib/assistant';
import { sanitize } from '@/lib/sanitize';

interface Props {
  isAnswering: boolean;
  isReady: boolean;
  maxLength: number;
  card: ChatCard | null;
  onClearCard: () => void;
  onSend: (text: string) => void;
  onStop: () => void;
}

export function Composer(props: Props) {
  const { isAnswering, isReady, maxLength, card } = props;
  const [text, setText] = useState('');
  const box = useRef<HTMLTextAreaElement>(null);
  const hasSecrets = sanitize(text).removed;

  useEffect(() => {
    if (card) box.current?.focus();
  }, [card]);

  // "/" jumps to the message box, as in most chat and search tools.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== '/' || (e.target as HTMLElement).closest('input, textarea, select, dialog')) return;
      e.preventDefault();
      box.current?.focus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Grows with the text, up to about six lines.
  useEffect(() => {
    const el = box.current!;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [text]);

  function submit() {
    const safe = sanitize(text).text;
    if (!safe || isAnswering || !isReady) return;
    props.onSend(safe);
    setText('');
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      className="rounded-3xl border border-line bg-raised p-2 shadow-panel transition-colors focus-within:border-gold"
    >
      {card && (
        <span className="mb-1 ml-1 inline-flex items-center gap-2 rounded-full bg-gold-dim py-0.5 pl-3 text-sm font-medium text-gold">
          <CreditCard size={14} /> {card.name}
          <button
            type="button"
            className="flex h-8 w-8 items-center justify-center"
            aria-label={`Stop asking about ${card.name}`}
            onClick={props.onClearCard}
          >
            <X size={14} />
          </button>
        </span>
      )}
      {hasSecrets && (
        <p role="status" className="mb-1 flex items-start gap-2 px-3 pt-1 text-sm text-warn">
          <ShieldCheck size={16} className="mt-0.5 shrink-0" />
          Card numbers, CVV, and expiry are removed before sending. Only the last 4 digits are kept.
        </p>
      )}
      <div className="flex items-end gap-2">
        <textarea
          ref={box}
          rows={1}
          value={text}
          maxLength={maxLength}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
          aria-label="Your message"
          placeholder={card ? 'What is the yearly fee?' : 'Ask, or say “Add my HDFC Millennia”'}
          className="min-h-11 flex-1 resize-none bg-transparent px-3 py-2.5 text-base text-ink placeholder:text-muted focus-visible:outline-none sm:text-[15px]"
        />
        {isAnswering ? (
          <button
            type="button"
            className="btn-gold h-11 w-11 rounded-2xl px-0"
            onClick={props.onStop}
            aria-label="Stop"
          >
            <Square size={14} fill="currentColor" />
          </button>
        ) : (
          <button
            type="submit"
            className="btn-gold h-11 w-11 rounded-2xl px-0"
            disabled={!text.trim() || !isReady}
            aria-label="Send"
          >
            <ArrowUp size={19} />
          </button>
        )}
      </div>
      {text.length > maxLength * 0.8 && (
        <p className="px-3 pt-1 text-right text-xs text-muted">
          {text.length} of {maxLength}
        </p>
      )}
    </form>
  );
}
