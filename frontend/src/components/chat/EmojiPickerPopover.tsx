import { useState, useRef, useEffect } from 'react';

interface EmojiPickerPopoverProps {
  isOpen: boolean;
  onClose: () => void;
  onSelect: (emoji: string) => void;
}

const EMOJI_CATEGORIES = [
  {
    name: 'Frequently Used',
    emojis: ['👍', '❤️', '🔥', '🚀', '🎉', '😂', '👀', '👏', '💯', '✅', '🙌', '✨'],
  },
  {
    name: 'Smileys & People',
    emojis: [
      '😀', '😃', '😄', '😁', '😆', '😅', '🤣', '😂', '🙂', '😉', '😊', '😇',
      '🥰', '😍', '🤩', '😘', '😋', '😜', '🤪', '😎', '🤓', '🧐', '🥳', '😏',
      '🤔', '🤫', '🤭', '🥱', '😴', '😷', '🤒', '🤯', '🤠', '🥳', '🥺', '😭',
    ],
  },
  {
    name: 'Gestures & Reactions',
    emojis: [
      '👍', '👎', '👌', '✌️', '🤞', '🤟', '🤙', '👈', '👉', '👆', '👇', '☝️',
      '👏', '🙌', '👐', '🤲', '🤝', '🙏', '💪', '🧠', '👀', '👁️', '👂', '👃',
    ],
  },
  {
    name: 'Objects & Symbols',
    emojis: [
      '🔥', '⭐', '🌟', '✨', '⚡', '💡', '💬', '📢', '🎯', '🚀', '🎉', '🏆',
      '🥇', '🎖️', '❤️', '🧡', '💛', '💚', '💙', '💜', '🖤', '🤍', '💯', '⚠️',
      '✅', '❌', '❓', '❗', '📌', '📎', '🔒', '🔑', '📊', '📈', '📦', '💻',
    ],
  },
];

export default function EmojiPickerPopover({
  isOpen,
  onClose,
  onSelect,
}: EmojiPickerPopoverProps) {
  const [activeTab, setActiveTab] = useState(0);
  const [filter, setFilter] = useState('');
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

  const currentCategory = EMOJI_CATEGORIES[activeTab];
  const displayedEmojis = filter.trim()
    ? EMOJI_CATEGORIES.flatMap((c) => c.emojis).filter((e) => e.includes(filter.trim()))
    : currentCategory.emojis;

  return (
    <div
      ref={popoverRef}
      className="absolute bottom-14 right-2 z-50 w-[min(20rem,calc(100vw-1rem))] rounded-xl border border-white/12 bg-[#0d0d11] p-3 text-white shadow-2xl sm:right-4 sm:w-88"
    >
      {/* Category Tabs */}
      <div className="flex border-b border-white/[0.08] pb-2">
        {EMOJI_CATEGORIES.map((cat, idx) => (
          <button
            key={cat.name}
            type="button"
            onClick={() => {
              setActiveTab(idx);
              setFilter('');
            }}
            className={`flex-1 py-1 text-xs font-medium transition-colors ${
              activeTab === idx && !filter
                ? 'border-b-2 border-white font-semibold text-white'
                : 'text-neutral-500 hover:text-neutral-200'
            }`}
          >
            {cat.name.split(' ')[0]}
          </button>
        ))}
      </div>

      {/* Emoji Grid */}
      <div className="mt-3 grid max-h-56 grid-cols-8 gap-1 overflow-y-auto p-1">
        {displayedEmojis.map((emoji, index) => (
          <button
            key={index}
            type="button"
            onClick={() => {
              onSelect(emoji);
              onClose();
            }}
            className="flex size-9 items-center justify-center rounded-md text-xl transition-transform hover:scale-110 hover:bg-white/[0.08] active:scale-95"
          >
            {emoji}
          </button>
        ))}
      </div>

      {/* Footer */}
      <div className="mt-2 flex items-center justify-between border-t border-white/[0.08] pt-2 text-[11px] text-neutral-500">
        <span>Click emoji to insert</span>
        <button
          type="button"
          onClick={onClose}
          className="text-neutral-400 transition-colors hover:text-white"
        >
          Close
        </button>
      </div>
    </div>
  );
}
