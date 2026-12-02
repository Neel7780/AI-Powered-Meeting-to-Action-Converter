import { useEffect, useState, useMemo } from 'react';
import { Users } from 'lucide-react';
import type { UserProfile } from '../../types/workspaceChat';

interface MentionPickerProps {
  query: string;
  members: UserProfile[];
  onSelect: (member: UserProfile) => void;
  allowEveryone?: boolean;
  onSelectEveryone?: () => void;
  onClose: () => void;
}

type MentionOption =
  | { kind: 'everyone'; id: '__everyone__' }
  | { kind: 'member'; id: string; member: UserProfile };

export default function MentionPicker({
  query,
  members,
  onSelect,
  allowEveryone = false,
  onSelectEveryone,
  onClose,
}: MentionPickerProps) {
  const [selectedIndex, setSelectedIndex] = useState(0);

  const showEveryoneOption = useMemo(() => {
    if (!allowEveryone || !onSelectEveryone) return false;
    const q = query.trim().toLowerCase();
    if (!q) return true;
    return 'everyone'.includes(q) || 'all'.includes(q);
  }, [allowEveryone, onSelectEveryone, query]);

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

  const options = useMemo<MentionOption[]>(() => {
    const list: MentionOption[] = [];
    if (showEveryoneOption) {
      list.push({ kind: 'everyone', id: '__everyone__' });
    }
    for (const member of filteredMembers) {
      list.push({ kind: 'member', id: member.id, member });
    }
    return list;
  }, [showEveryoneOption, filteredMembers]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [options]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (options.length === 0) return;

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev + 1) % options.length);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev - 1 + options.length) % options.length);
      } else if (e.key === 'Enter' || e.key === 'Tab') {
        const choice = options[selectedIndex];
        if (choice) {
          e.preventDefault();
          if (choice.kind === 'everyone') {
            onSelectEveryone?.();
          } else {
            onSelect(choice.member);
          }
        }
      } else if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };

    window.addEventListener('keydown', handleKeyDown, true);
    return () => window.removeEventListener('keydown', handleKeyDown, true);
  }, [options, selectedIndex, onSelect, onSelectEveryone, onClose]);

  if (options.length === 0) {
    return null;
  }

  return (
    <div
      role="listbox"
      aria-label="Mention members"
      className="chat-popover absolute bottom-full left-4 z-50 mb-2 max-h-60 w-72 overflow-y-auto rounded-lg border p-1.5 text-white shadow-2xl"
    >
      <div className="eyebrow px-2 py-1">Mention Member</div>
      {options.map((opt, index) => {
        const isSelected = index === selectedIndex;

        if (opt.kind === 'everyone') {
          return (
            <button
              key={opt.id}
              type="button"
              role="option"
              aria-selected={isSelected}
              onClick={() => onSelectEveryone?.()}
              onMouseEnter={() => setSelectedIndex(index)}
              className={`mb-0.5 flex w-full items-center gap-2.5 rounded-md border px-2.5 py-2 text-left text-xs transition-colors ${
                isSelected ? 'chat-row-active font-medium' : 'chat-row-idle text-neutral-300'
              }`}
            >
              <div className="chat-mention-me flex size-6 shrink-0 items-center justify-center rounded-md border">
                <Users className="size-3.5" />
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5">
                  <p className="truncate font-semibold text-white">@everyone</p>
                  <span className="chat-pill rounded border px-1 py-0.2 font-mono text-[9px]">
                    @all
                  </span>
                </div>
                <p className="truncate text-[10px] text-neutral-500">
                  Notify everyone in this conversation
                </p>
              </div>
            </button>
          );
        }

        const member = opt.member;
        const displayName = member.display_name || member.email?.split('@')[0] || 'Member';
        const initial = displayName.charAt(0).toUpperCase();

        return (
          <button
            key={opt.id}
            type="button"
            role="option"
            aria-selected={isSelected}
            onClick={() => onSelect(member)}
            onMouseEnter={() => setSelectedIndex(index)}
            className={`flex w-full items-center gap-2.5 rounded-md border px-2.5 py-2 text-left text-xs transition-colors ${
              isSelected ? 'chat-row-active font-medium' : 'chat-row-idle text-neutral-300'
            }`}
          >
            {member.avatar_url ? (
              <img
                src={member.avatar_url}
                alt={displayName}
                className="size-6 rounded-full border border-white/10 object-cover"
              />
            ) : (
              <div className="chat-avatar-fallback flex size-6 shrink-0 items-center justify-center rounded-md border text-[10px] font-semibold">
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
