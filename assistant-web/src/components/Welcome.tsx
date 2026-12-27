import { CalendarClock, type LucideIcon, Plus, Scale, Search } from 'lucide-react';

interface Props {
  name: string | null;
  suggestions: string[] | null; // null while loading
  onSend: (text: string) => void;
}

function iconFor(text: string): LucideIcon {
  if (/^add /i.test(text)) return Plus;
  if (/compare/i.test(text)) return Scale;
  if (/due|payment|minimum/i.test(text)) return CalendarClock;
  return Search;
}

export function Welcome({ name, suggestions, onSend }: Props) {
  const first = name?.trim().split(/\s+/)[0];
  return (
    <section className="animate-rise pt-4 sm:pt-16">
      <h2 className="font-display text-3xl font-semibold leading-tight sm:text-[2.6rem]">
        {first ? `Hi ${first}, which card today?` : 'Which card should you use?'}
      </h2>
      <p className="mt-3 max-w-xl text-[15.5px] leading-7 text-soft">
        Ask about any of 849 Indian credit cards. Every figure in an answer is checked against credVert’s own
        card data. You can also add your cards and see what is due, just by asking.
      </p>
      <div className="mt-7 grid gap-2.5 sm:grid-cols-2">
        {!suggestions &&
          [1, 2, 3, 4].map((n) => <div key={n} className="h-16 animate-pulse rounded-2xl bg-gold-dim" />)}
        {suggestions?.map((s) => {
          const Icon = iconFor(s);
          return (
            <button
              key={s}
              type="button"
              onClick={() => onSend(s)}
              className="card-box flex min-h-16 items-center gap-3 px-4 py-3 text-left text-[15px] font-medium leading-snug transition-colors hover:border-strong"
            >
              <Icon size={18} className="shrink-0 text-gold" />
              {s}
            </button>
          );
        })}
      </div>
      <p className="mt-7 max-w-xl text-sm leading-6 text-muted">
        For adults only. Your question may go to an AI provider, which may review it to improve its service.
        Never share a card number, OTP, or password.
      </p>
    </section>
  );
}
