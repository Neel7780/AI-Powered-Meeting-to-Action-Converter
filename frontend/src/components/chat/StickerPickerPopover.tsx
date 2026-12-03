import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { STICKER_LIST } from './stickers';

interface StickerPickerPopoverProps {
  isOpen: boolean;
  onClose: () => void;
  onSelect: (stickerCode: string) => void;
}

export default function StickerPickerPopover({
  isOpen,
  onClose,
  onSelect,
}: StickerPickerPopoverProps) {
  const popoverRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (popoverRef.current && !popoverRef.current.contains(event.target as Node)) {
        onClose();
      }
    }
    if (isOpen) {
      document.addEventListener('mousedown', handleClickOutside);
    }
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      ref={popoverRef}
      className="absolute bottom-14 right-2 z-50 w-[min(18rem,calc(100vw-1rem))] rounded-xl border border-white/12 bg-[#0d0d11] p-3 text-white shadow-2xl sm:right-16"
    >
      <div className="flex items-center justify-between border-b border-white/[0.08] pb-2">
        <span className="eyebrow">Work Stickers</span>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-1 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white"
          aria-label="Close stickers"
        >
          <X className="size-3.5" />
        </button>
      </div>

      <div className="mt-3 grid max-h-60 grid-cols-2 gap-2 overflow-y-auto p-1">
        {STICKER_LIST.map((sticker) => (
          <button
            key={sticker.id}
            type="button"
            onClick={() => {
              onSelect(sticker.id);
              onClose();
            }}
            className={`group flex flex-col items-center justify-center rounded-lg border border-white/10 bg-gradient-to-br ${sticker.color} p-2.5 text-center shadow-sm transition-transform hover:scale-[1.03] active:scale-95`}
          >
            <span className={`text-xs font-bold ${sticker.textClass}`}>
              {sticker.label}
            </span>
            <span className={`mt-1 text-[10px] ${sticker.descClass} line-clamp-1`}>
              {sticker.desc}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}
