'use client';

import { ArrowDown, Menu, Plus, Wallet } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { call, session, SIGNED_OUT } from '@/lib/api';
import type { AssistantStatus, ChatCard, Conversation, WalletCard } from '@/lib/assistant';
import { dueText } from '@/lib/format';
import { useChat } from '@/lib/useChat';
import { usePersisted } from '@/lib/usePersisted';
import { AuthDialog, type User } from './AuthDialog';
import { CardPanel } from './CardPanel';
import { Composer } from './Composer';
import { Reply } from './Reply';
import { Sidebar } from './Sidebar';
import { WalletPanel } from './WalletPanel';
import { Welcome } from './Welcome';

type Open = { kind: 'auth' } | { kind: 'wallet' } | { kind: 'card'; slug: string } | null;

export function Assistant() {
  const [status, setStatus] = useState<AssistantStatus | null>(null);
  const [statusError, setStatusError] = useState('');
  const [user, setUser] = useState<User | null>(null);
  const [chats, setChats] = useState<Conversation[] | null>(null);
  const [wallet, setWallet] = useState<WalletCard[]>([]);
  const [card, setCard] = useState<ChatCard | null>(null);
  const [open, setOpen] = useState<Open>(null);
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [shareWallet, setShareWallet] = usePersisted('credvert_share_wallet');
  const [showDetails, setShowDetails] = usePersisted('credvert_details');
  const [pageError, setPageError] = useState('');

  const loadStatus = useCallback(async () => {
    setStatusError('');
    try {
      setStatus(await call<AssistantStatus>('/ai/status'));
    } catch (e) {
      setStatusError((e as Error).message);
    }
  }, []);

  const loadChats = useCallback(async () => {
    if (!session.token) return;
    // The list is a convenience. The chat still works without it.
    setChats(await call<Conversation[]>('/ai/conversations').catch(() => []));
  }, []);

  const loadWallet = useCallback(async () => {
    if (!session.token) return;
    setWallet(await call<WalletCard[]>('/ai/wallet').catch(() => []));
    void loadStatus(); // The starter questions depend on the wallet.
  }, [loadStatus]);

  const chat = useChat({ card, shareWallet, onSaved: loadChats, onWalletChanged: loadWallet });
  const { messages, isAnswering } = chat;

  useEffect(() => {
    void loadStatus();
    if (!session.token) return;
    call<User>('/auth/me')
      .then((me) => {
        setUser(me);
        void loadChats();
        void loadWallet();
      })
      .catch(() => undefined); // An expired session is handled just below.
  }, [loadStatus, loadChats, loadWallet]);

  useEffect(() => {
    const onSignedOut = () => {
      setUser(null);
      setChats(null);
      setWallet([]);
      void loadStatus();
    };
    window.addEventListener(SIGNED_OUT, onSignedOut);
    return () => window.removeEventListener(SIGNED_OUT, onSignedOut);
  }, [loadStatus]);

  // Follows the answer down, unless the reader has scrolled up.
  const scroller = useRef<HTMLDivElement>(null);
  const [isAtEnd, setIsAtEnd] = useState(true);
  useEffect(() => {
    const el = scroller.current;
    if (el && isAtEnd) el.scrollTop = el.scrollHeight;
  }, [messages, isAtEnd]);

  function sendMessage(text: string) {
    setIsAtEnd(true);
    setPageError('');
    void chat.send(text);
  }

  function newChat() {
    chat.reset();
    setCard(null);
    setIsMenuOpen(false);
    setPageError('');
  }

  async function openChat(id: string) {
    setIsMenuOpen(false);
    setCard(null);
    setPageError('');
    setIsAtEnd(true);
    try {
      await chat.open(id);
    } catch (e) {
      setPageError((e as Error).message);
      void loadChats();
    }
  }

  async function deleteChat(item: Conversation) {
    if (!confirm(`Delete “${item.title}”? This cannot be undone.`)) return;
    try {
      await call(`/ai/conversations/${item.id}`, 'DELETE');
      if (item.id === chat.conversationId) newChat();
    } catch (e) {
      setPageError((e as Error).message);
    }
    void loadChats();
  }

  function signOut() {
    session.token = null;
    setUser(null);
    setChats(null);
    setWallet([]);
    newChat();
    void loadStatus();
  }

  function signedIn(me: User) {
    setUser(me);
    setOpen(null);
    void loadChats();
    void loadWallet();
    // "Add my card" asked for a sign-in. Pick up where it stopped.
    const last = messages.at(-1);
    if (last?.meta?.action?.status === 'needs_sign_in') {
      void chat.send(last.question, { replace: last.id });
    }
  }

  const sidebar = (
    <Sidebar
      user={user}
      chats={chats}
      currentId={chat.conversationId}
      shareWallet={shareWallet}
      showDetails={showDetails}
      onNew={newChat}
      onOpen={openChat}
      onDelete={deleteChat}
      onSignIn={() => {
        setIsMenuOpen(false);
        setOpen({ kind: 'auth' });
      }}
      onSignOut={signOut}
      onShareWallet={setShareWallet}
      onShowDetails={setShowDetails}
    />
  );
  const lastReply = messages.at(-1);
  const soonest = Math.min(...wallet.map((w) => w.days_until_due ?? Infinity));

  return (
    <div className="flex h-dvh">
      <aside className="hidden w-[17rem] shrink-0 border-r border-line bg-side lg:block">{sidebar}</aside>
      {isMenuOpen && (
        <div className="fixed inset-0 z-20 bg-black/50 lg:hidden" onClick={() => setIsMenuOpen(false)}>
          <aside className="h-full w-72 bg-side" onClick={(e) => e.stopPropagation()}>
            {sidebar}
          </aside>
        </div>
      )}

      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-1.5 px-2.5 py-2.5 sm:px-5">
          <button
            type="button"
            className="btn-icon lg:hidden"
            aria-label="Menu"
            aria-expanded={isMenuOpen}
            onClick={() => setIsMenuOpen(true)}
          >
            <Menu size={19} />
          </button>
          <h1 className="mr-auto font-display text-lg font-semibold">Assistant</h1>
          {messages.length > 0 && (
            <button type="button" className="btn-icon lg:hidden" aria-label="New chat" onClick={newChat}>
              <Plus size={19} />
            </button>
          )}
          <button
            type="button"
            className="btn-plain bg-raised"
            onClick={() => setOpen({ kind: user ? 'wallet' : 'auth' })}
          >
            <Wallet size={16} className="text-gold" />
            My cards
            {wallet.length > 0 && <span className="text-muted">{wallet.length}</span>}
            {soonest <= 5 && (
              <span className="hidden rounded-full bg-warn-dim px-2 py-0.5 text-xs font-semibold text-warn sm:inline">
                {dueText(soonest)}
              </span>
            )}
          </button>
        </header>

        <div
          ref={scroller}
          className="min-h-0 flex-1 overflow-y-auto"
          onScroll={(e) => {
            const el = e.currentTarget;
            setIsAtEnd(el.scrollHeight - el.scrollTop - el.clientHeight < 80);
          }}
        >
          <div className="mx-auto max-w-[46rem] space-y-8 px-4 pb-10 pt-4 sm:px-6">
            {statusError && (
              <div role="alert" className="card-box flex flex-wrap items-center gap-3 px-4 py-3 text-sm">
                <span className="flex-1 text-bad">
                  {statusError} Start it with <code>./start.sh</code> in the project folder.
                </span>
                <button type="button" className="btn-plain" onClick={loadStatus}>
                  Try again
                </button>
              </div>
            )}
            {status?.enabled === false && (
              <p className="text-sm text-warn">The assistant is switched off right now.</p>
            )}
            {showDetails && status?.mode === 'basic' && (
              <p className="card-box px-4 py-3 text-sm text-soft">
                No AI key is set on the backend, so answers come straight from the card data.
              </p>
            )}
            {pageError && (
              <p role="alert" className="text-sm text-bad">
                {pageError}
              </p>
            )}

            {messages.length === 0 && !statusError && status?.enabled !== false && (
              <Welcome
                name={user?.full_name ?? null}
                suggestions={status?.suggestions ?? null}
                onSend={sendMessage}
              />
            )}

            {messages.map((message, index) =>
              message.role === 'user' ? (
                <div key={message.id} className="flex animate-rise justify-end">
                  <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-3xl rounded-br-lg bg-gold-dim px-4 py-2.5 text-[15.5px] leading-7">
                    {message.text}
                  </p>
                </div>
              ) : (
                <Reply
                  key={message.id}
                  message={message}
                  isLast={index === messages.length - 1}
                  isAnswering={isAnswering}
                  showDetails={showDetails}
                  onSend={sendMessage}
                  onRetry={(m) => chat.send(m.question, { useWallet: m.usedWallet, replace: m.id })}
                  onUseAi={(m, always) => {
                    if (always) setShareWallet(true);
                    void chat.send(m.question, { useWallet: true, replace: m.id });
                  }}
                  onRate={chat.rate}
                  onDecide={chat.decide}
                  onOpenCard={(slug) => setOpen({ kind: 'card', slug })}
                  onOpenWallet={() => setOpen({ kind: 'wallet' })}
                  onSignIn={() => setOpen({ kind: 'auth' })}
                />
              ),
            )}
          </div>
        </div>

        {/* Screen readers hear the finished answer once, not every word. */}
        <p className="sr-only" aria-live="polite">
          {lastReply?.role === 'assistant' && lastReply.state === 'done' ? lastReply.text : ''}
        </p>

        <div className="relative mx-auto w-full max-w-[46rem] px-3 pb-3 sm:px-6">
          {!isAtEnd && messages.length > 0 && (
            <button
              type="button"
              className="absolute -top-12 left-1/2 flex h-10 w-10 -translate-x-1/2 items-center justify-center rounded-full border border-line bg-raised shadow-panel"
              aria-label="Go to the latest message"
              onClick={() => setIsAtEnd(true)}
            >
              <ArrowDown size={16} />
            </button>
          )}
          <Composer
            isAnswering={isAnswering}
            isReady={status?.enabled === true}
            maxLength={status?.max_message_chars ?? 1000}
            card={card}
            onClearCard={() => setCard(null)}
            onSend={sendMessage}
            onStop={chat.stop}
          />
          <p className="mt-2 px-2 text-center text-xs text-muted">{status?.disclaimer}</p>
        </div>
      </main>

      {open?.kind === 'auth' && <AuthDialog onClose={() => setOpen(null)} onSignedIn={signedIn} />}
      {open?.kind === 'wallet' && (
        <WalletPanel
          cards={wallet}
          onChanged={loadWallet}
          onOpenCard={(slug) => setOpen({ kind: 'card', slug })}
          onClose={() => setOpen(null)}
        />
      )}
      {open?.kind === 'card' && (
        <CardPanel
          key={open.slug}
          slug={open.slug}
          onClose={() => setOpen(null)}
          onAsk={(c) => {
            setCard(c);
            setOpen(null);
          }}
          onSay={(text) => {
            setOpen(null);
            sendMessage(text);
          }}
        />
      )}
    </div>
  );
}
