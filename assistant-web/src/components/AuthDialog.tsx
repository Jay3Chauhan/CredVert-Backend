import { Eye, EyeOff } from 'lucide-react';
import { useState } from 'react';
import { ApiError, call, isTestServer, session } from '@/lib/api';
import { Panel } from './Panel';

export interface User {
  id: number;
  email: string;
  full_name: string | null;
}

interface Props {
  onClose: () => void;
  onSignedIn: (user: User) => void;
}

export function AuthDialog({ onClose, onSignedIn }: Props) {
  const [isNew, setIsNew] = useState(isTestServer);
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');
  const [hint, setHint] = useState<'create' | 'sign-in' | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const login = { email: form.get('email'), password: form.get('password') };
    setIsBusy(true);
    setError('');
    setHint(null);
    try {
      if (isNew) await call('/auth/register', 'POST', { ...login, full_name: form.get('name') || null });
      const { access_token } = await call<{ access_token: string }>('/auth/login', 'POST', login);
      session.token = access_token;
      onSignedIn(await call<User>('/auth/me'));
    } catch (e) {
      setError((e as Error).message);
      if (e instanceof ApiError && e.status === 401) setHint('create');
      if (e instanceof ApiError && e.status === 409) setHint('sign-in');
      setIsBusy(false);
    }
  }

  function switchTo(create: boolean) {
    setIsNew(create);
    setError('');
    setHint(null);
  }

  return (
    <Panel variant="center" title={isNew ? 'Create your account' : 'Welcome back'} onClose={onClose}>
      {isTestServer && (
        <p className="mb-4 rounded-xl bg-gold-dim px-3 py-2.5 text-sm leading-5 text-soft">
          This is a test version with its own accounts, so your app login does not work here. Create a new
          one. Any email will do.
        </p>
      )}
      <form onSubmit={submit} className="space-y-3">
        {isNew && (
          <label className="block text-sm font-medium text-soft">
            Name
            <input name="name" className="field mt-1" autoComplete="name" />
          </label>
        )}
        <label className="block text-sm font-medium text-soft">
          Email
          <input name="email" type="email" required className="field mt-1" autoComplete="email" />
        </label>
        <div>
          <label htmlFor="password" className="block text-sm font-medium text-soft">
            Password
          </label>
          <span className="relative mt-1 block">
            <input
              id="password"
              name="password"
              type={showPassword ? 'text' : 'password'}
              required
              minLength={isNew ? 8 : undefined}
              placeholder={isNew ? 'At least 8 characters' : undefined}
              className="field pr-11"
              autoComplete={isNew ? 'new-password' : 'current-password'}
            />
            <button
              type="button"
              className="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-muted hover:text-ink"
              aria-label={showPassword ? 'Hide password' : 'Show password'}
              onClick={() => setShowPassword(!showPassword)}
            >
              {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
            </button>
          </span>
        </div>
        {error && (
          <p role="alert" className="text-sm text-bad">
            {error}{' '}
            {hint && (
              <button
                type="button"
                className="font-semibold underline underline-offset-4"
                onClick={() => switchTo(hint === 'create')}
              >
                {hint === 'create' ? 'Create an account instead' : 'Sign in instead'}
              </button>
            )}
          </p>
        )}
        <button type="submit" className="btn-gold w-full" disabled={isBusy}>
          {isBusy ? 'One moment…' : isNew ? 'Create account' : 'Sign in'}
        </button>
      </form>
      <p className="mt-4 text-center text-sm text-soft">
        {isNew ? 'Already have an account?' : 'New here?'}{' '}
        <button
          type="button"
          className="font-semibold text-gold underline-offset-4 hover:underline"
          onClick={() => switchTo(!isNew)}
        >
          {isNew ? 'Sign in' : 'Create an account'}
        </button>
      </p>
    </Panel>
  );
}
