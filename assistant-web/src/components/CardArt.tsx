import { CreditCard } from 'lucide-react';
import { useState } from 'react';

const SIZES = {
  sm: 'h-9 w-14 rounded-md',
  md: 'h-12 w-[76px] rounded-lg',
  lg: 'h-40 w-64 rounded-2xl',
};

/** The bank's card picture, or a plain card when there is none. Some catalog links are dead. */
export function CardArt({ url, size = 'sm' }: { url: string | null; size?: keyof typeof SIZES }) {
  const [failed, setFailed] = useState<string | null>(null);
  return (
    <span
      className={`${SIZES[size]} flex shrink-0 items-center justify-center overflow-hidden bg-gold-dim text-gold`}
    >
      {url && failed !== url ? (
        // eslint-disable-next-line @next/next/no-img-element -- bank art from many hosts
        <img
          src={url}
          alt=""
          loading="lazy"
          className="h-full w-full object-cover"
          onError={() => setFailed(url)}
        />
      ) : (
        <CreditCard size={size === 'lg' ? 40 : 18} />
      )}
    </span>
  );
}
