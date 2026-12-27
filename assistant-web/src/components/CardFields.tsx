import { useId } from 'react';
import type { WalletFields } from '@/lib/assistant';
import { nth } from '@/lib/format';

interface Props {
  fields: WalletFields;
  /** What is saved now, shown as hints when only some values change. */
  current?: WalletFields | null;
  suggestedName: string;
  onChange: (fields: WalletFields) => void;
}

const DAYS = Array.from({ length: 31 }, (_, i) => i + 1);

export const digitsAreValid = (f: WalletFields) =>
  f.last_4_digits === null || f.last_4_digits.length === 4;

/** The details the wallet keeps. There is no field for a full number or CVV on purpose. */
export function CardFields({ fields, current, suggestedName, onChange }: Props) {
  const id = useId();
  const set = (change: Partial<WalletFields>) => onChange({ ...fields, ...change });
  const day = (key: 'statement_day' | 'due_day', label: string) => {
    const saved = current?.[key];
    return (
      <label className="block text-xs font-medium text-soft">
        {label}
        <select
          className="field mt-1"
          value={fields[key] ?? ''}
          onChange={(e) => set({ [key]: e.target.value ? Number(e.target.value) : null })}
        >
          <option value="">{saved ? `${nth(saved)} (now)` : 'Not set'}</option>
          {DAYS.map((d) => (
            <option key={d} value={d}>
              {nth(d)}
            </option>
          ))}
        </select>
      </label>
    );
  };
  return (
    <div className="grid grid-cols-2 gap-3">
      <label className="block text-xs font-medium text-soft">
        Last 4 digits
        <input
          className="field mt-1 tabular-nums"
          inputMode="numeric"
          autoComplete="off"
          maxLength={4}
          aria-describedby={id}
          placeholder={current?.last_4_digits ?? 'Optional'}
          value={fields.last_4_digits ?? ''}
          onChange={(e) => set({ last_4_digits: e.target.value.replace(/\D/g, '') || null })}
        />
      </label>
      <label className="block text-xs font-medium text-soft">
        Nickname
        <input
          className="field mt-1"
          maxLength={40}
          placeholder={current?.nickname ?? suggestedName}
          value={fields.nickname ?? ''}
          onChange={(e) => set({ nickname: e.target.value || null })}
        />
      </label>
      {day('statement_day', 'Bill is made on the')}
      {day('due_day', 'Payment is due on the')}
      <p id={id} className="col-span-2 text-xs text-muted">
        Never enter a full card number or CVV here.
      </p>
    </div>
  );
}
