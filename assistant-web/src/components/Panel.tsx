import { X } from 'lucide-react';
import { useEffect, useRef } from 'react';

interface Props {
  title: string;
  onClose: () => void;
  /** A side panel (a sheet on phones), or a small dialog in the middle. */
  variant?: 'side' | 'center';
  children: React.ReactNode;
}

/** Built on the browser's own dialog, which handles focus, Escape, and the background. */
export function Panel({ title, onClose, variant = 'side', children }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    dialog.querySelector('h2')?.focus();
    return () => dialog.close();
  }, []);

  const shape =
    variant === 'side'
      ? 'panel'
      : 'm-auto w-[min(25rem,calc(100vw-2rem))] rounded-3xl border border-line animate-rise';
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onMouseDown={(e) => e.target === ref.current && onClose()}
      className={`${shape} overflow-hidden bg-raised p-0 shadow-panel`}
    >
      <div className="flex h-full max-h-[88dvh] flex-col sm:max-h-none">
        <div className="flex items-center justify-between gap-3 px-5 pb-2 pt-4">
          {/* Takes the first focus, so the close button does not open with a ring around it. */}
          <h2 tabIndex={-1} className="font-display text-xl font-semibold outline-none">
            {title}
          </h2>
          <button type="button" className="btn-icon -mr-2" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6">{children}</div>
      </div>
    </dialog>
  );
}
