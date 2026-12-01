import { useEffect, useState, useMemo } from 'react';
import type { UserProfile } from '../../types/workspaceChat';

interface MentionPickerProps {
  query: string;
  members: UserProfile[];
  onSelect: (member: UserProfile) => void;
  onClose: () => void;
}

export default function MentionPicker({
  query,
  members,
  onSelect,
  onClose,
}: MentionPickerProps) {
  const [selectedIndex, setSelectedIndex] = useState(0);

  const filteredMembers = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return members.slice(0, 8);
    return members
      .filter((m) => {
        const name = (m.display_name || '').toLowerCase();
        const email = (m.email || '').toLowerCase();
        return name.includes(q) || email.includes(q);
      })
      .slice(0, 8);
  }, [members, query]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [filteredMembers]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (filteredMembers.length === 0) return;

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev + 1) % filteredMembers.length);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev - 1 + filteredMembers.length) % filteredMembers.length);
      } else if (e.key === 'Enter' || e.key === 'Tab') {
        if (filteredMembers[selectedIndex]) {
          e.preventDefault();
          onSelect(filteredMembers[selectedIndex]);
        }
      } else if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };

    window.addEventListener('keydown', handleKeyDown, true);
    return () => window.removeEventListener('keydown', handleKeyDown, true);
  }, [filteredMembers, selectedIndex, onSelect, onClose]);

  if (filteredMembers.length === 0) {
    return null;
  }

  return (
    <div
      role="listbox"
      aria-label="Mention members"
      className="absolute bottom-full left-4 z-50 mb-2 max-h-56 w-64 overflow-y-auto rounded-lg border border-white/12 bg-[#0d0d11] p-1.5 text-white shadow-2xl"
    >
      <div className="eyebrow px-2 py-1">Mention Member</div>
      {filteredMembers.map((member, index) => {
        const isSelected = index === selectedIndex;
        const displayName = member.display_name || member.email?.split('@')[0] || 'Member';
        const initial = displayName.charAt(0).toUpperCase();

        return (
          <button
            key={member.id}
            type="button"
            role="option"
            aria-selected={isSelected}
            onClick={() => onSelect(member)}
            onMouseEnter={() => setSelectedIndex(index)}
            className={`flex w-full items-center gap-2.5 rounded-md border px-2.5 py-2 text-left text-xs transition-colors ${
              isSelected
                ? 'border-white/15 bg-white/[0.08] font-medium text-white'
                : 'border-transparent text-neutral-300 hover:bg-white/[0.04]'
            }`}
          >
            {member.avatar_url ? (
              <img
                src={member.avatar_url}
                alt={displayName}
                className="size-6 rounded-full border border-white/10 object-cover"
              />
            ) : (
              <div className="flex size-6 shrink-0 items-center justify-center rounded-md border border-white/10 bg-[#15151b] text-[10px] font-semibold text-white">
                {initial}
              </div>
            )}
            <div className="min-w-0 flex-1">
              <p className="truncate font-medium text-white">{displayName}</p>
              {member.email && (
                <p className="truncate text-[10px] text-neutral-500">{member.email}</p>
              )}
            </div>
          </button>
        );
      })}
    </div>
  );
}
