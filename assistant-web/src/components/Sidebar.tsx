import { LogIn, LogOut, Moon, Plus, Sun, Trash2 } from 'lucide-react';
import type { Conversation } from '@/lib/assistant';
import { dayGroup } from '@/lib/format';
import type { User } from './AuthDialog';

interface Props {
  user: User | null;
  chats: Conversation[] | null;
  currentId: string | null;
  shareWallet: boolean;
  showDetails: boolean;
  onNew: () => void;
  onOpen: (id: string) => void;
  onDelete: (chat: Conversation) => void;
  onSignIn: () => void;
  onSignOut: () => void;
  onShareWallet: (on: boolean) => void;
  onShowDetails: (on: boolean) => void;
}

function toggleTheme() {
  const root = document.documentElement;
  root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
  localStorage.setItem('credvert_theme', root.dataset.theme);
}

function byDay(chats: Conversation[]): [string, Conversation[]][] {
  const groups = new Map<string, Conversation[]>();
  for (const chat of chats) {
    const name = dayGroup(chat.updated_at);
    groups.set(name, [...(groups.get(name) ?? []), chat]);
  }
  return [...groups];
}

interface ToggleProps {
  label: string;
  checked: boolean;
  onChange: (on: boolean) => void;
}

function Toggle({ label, checked, onChange }: ToggleProps) {
  return (
    <label className="flex min-h-9 cursor-pointer items-center justify-between gap-3 text-sm text-soft hover:text-ink">
      {label}
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="h-4 w-4 accent-[#d4a853]"
      />
    </label>
  );
}

export function Sidebar(props: Props) {
  const { user, chats, currentId } = props;
  return (
    <div className="flex h-full flex-col gap-4 p-3.5">
      <div className="flex items-center gap-2.5 px-1.5 pt-1">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/icon.png" alt="" className="h-8 w-8 rounded-lg" />
        <p className="font-display text-lg font-semibold">credVert.</p>
      </div>
      <button type="button" className="btn-plain justify-start bg-raised" onClick={props.onNew}>
        <Plus size={16} className="text-gold" /> New chat
      </button>

      <nav aria-label="Your chats" className="min-h-0 flex-1 overflow-y-auto">
        {!user && (
          <p className="px-1.5 text-sm leading-6 text-muted">
            Sign in to keep your chats and manage your cards by asking.
          </p>
        )}
        {user && chats === null && <div className="h-20 animate-pulse rounded-xl bg-gold-dim" />}
        {user && chats?.length === 0 && <p className="px-1.5 text-sm text-muted">Your chats appear here.</p>}
        {byDay(chats ?? []).map(([name, list]) => (
          <section key={name} className="mb-4">
            <h2 className="px-1.5 pb-1 text-xs font-medium text-muted">{name}</h2>
            <ul>
              {list.map((chat) => {
                const isCurrent = chat.id === currentId;
                return (
                  <li
                    key={chat.id}
                    className={`group flex items-center rounded-xl hover:bg-gold-dim ${isCurrent ? 'bg-gold-dim' : ''}`}
                  >
                    <button
                      type="button"
                      aria-current={isCurrent}
                      onClick={() => props.onOpen(chat.id)}
                      title={chat.title}
                      className={`min-h-10 min-w-0 flex-1 truncate px-2.5 text-left text-sm ${isCurrent ? 'font-medium text-ink' : 'text-soft'}`}
                    >
                      {chat.title}
                    </button>
                    <button
                      type="button"
                      className="btn-icon text-muted focus-visible:opacity-100 lg:opacity-0 lg:group-hover:opacity-100"
                      aria-label={`Delete chat: ${chat.title}`}
                      onClick={() => props.onDelete(chat)}
                    >
                      <Trash2 size={15} />
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
      </nav>

      <div className="space-y-1 border-t border-line px-1.5 pt-3">
        {user && (
          <Toggle label="AI may see my card names" checked={props.shareWallet} onChange={props.onShareWallet} />
        )}
        <Toggle label="Developer details" checked={props.showDetails} onChange={props.onShowDetails} />
        <div className="flex items-center justify-between gap-1 pt-1">
          {user ? (
            <span className="min-w-0 truncate text-sm font-medium" title={user.email}>
              {user.full_name || user.email}
            </span>
          ) : (
            <button type="button" className="btn-gold flex-1" onClick={props.onSignIn}>
              <LogIn size={16} /> Sign in
            </button>
          )}
          <span className="flex">
            <button type="button" className="btn-icon" aria-label="Switch theme" onClick={toggleTheme}>
              <Sun size={17} className="hidden [[data-theme=dark]_&]:block" />
              <Moon size={17} className="[[data-theme=dark]_&]:hidden" />
            </button>
            {user && (
              <button type="button" className="btn-icon" aria-label="Sign out" onClick={props.onSignOut}>
                <LogOut size={16} />
              </button>
            )}
          </span>
        </div>
      </div>
    </div>
  );
}
