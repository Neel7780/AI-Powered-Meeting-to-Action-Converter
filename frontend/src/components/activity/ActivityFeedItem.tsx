import React from 'react';
import { AtSign, Check, Clock, Hash, MessageSquare, Video } from 'lucide-react';
import type { ActivityItem } from '../../types/activity';

interface ActivityFeedItemProps {
  item: ActivityItem;
  isSelected: boolean;
  onSelect: (item: ActivityItem) => void;
}

export const ActivityFeedItem: React.FC<ActivityFeedItemProps> = ({ item, isSelected, onSelect }) => {
  // Highlight @mentions in snippet
  const renderFormattedSnippet = (text: string) => {
    const parts = text.split(/(@[a-zA-Z0-9_\-\s]+?(?=[,.:;\s]|$))/g);
    return parts.map((part, index) => {
      if (part.startsWith('@')) {
        return (
          <span
            key={index}
            className="rounded bg-sky-500/20 px-1 py-0.5 font-medium text-sky-400 dark:bg-sky-500/20 dark:text-sky-300"
          >
            {part}
          </span>
        );
      }
      return <span key={index}>{part}</span>;
    });
  };

  const getSourceIcon = () => {
    switch (item.type) {
      case 'mention':
        return <AtSign className="size-3.5 text-sky-400" />;
      case 'meeting':
        return <Video className="size-3.5 text-emerald-400" />;
      case 'deadline':
        return <Clock className="size-3.5 text-rose-400" />;
      case 'thread':
        return <MessageSquare className="size-3.5 text-purple-400" />;
      case 'chat':
        return <MessageSquare className="size-3.5 text-indigo-400" />;
      default:
        return <Hash className="size-3.5 text-neutral-400" />;
    }
  };

  return (
    <button
      type="button"
      onClick={() => onSelect(item)}
      className={`group relative flex w-full items-start gap-3 p-3.5 text-left transition-all ${
        isSelected
          ? 'border-r-[3px] border-amber-500 font-medium'
          : 'hover:opacity-100'
      } ${!item.isRead ? 'font-medium' : 'opacity-90'}`}
      style={{
        backgroundColor: isSelected
          ? 'var(--dashboard-hover, rgba(245, 158, 11, 0.12))'
          : 'transparent',
        borderBottom: '1px solid var(--dashboard-line, rgba(255, 255, 255, 0.05))',
        color: 'var(--dashboard-ink, inherit)',
      }}
    >
      {/* Unread indicator dot */}
      {!item.isRead && (
        <span
          className="absolute left-1 top-4 size-1.5 rounded-full bg-blue-500"
          title="Unread"
        />
      )}

      {/* Avatar */}
      <div
        className={`flex size-9 shrink-0 items-center justify-center rounded-lg text-sm font-bold shadow-sm ${
          item.actor.color || 'bg-indigo-600 text-white'
        }`}
      >
        {item.actor.avatarUrl ? (
          <img
            src={item.actor.avatarUrl}
            alt={item.actor.name}
            className="size-full rounded-lg object-cover"
          />
        ) : (
          item.actor.initials || item.actor.name.charAt(0).toUpperCase()
        )}
      </div>

      {/* Feed Content */}
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-1.5">
          <span className="truncate text-xs font-semibold" style={{ color: 'var(--dashboard-ink, inherit)' }}>
            {item.actor.name}
          </span>
          <span className="shrink-0 text-[11px]" style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}>
            {item.displayTime}
          </span>
        </div>

        {/* Snippet */}
        <p className="mt-1 line-clamp-2 text-xs leading-relaxed" style={{ color: 'var(--dashboard-copy, #d4c8d3)' }}>
          {renderFormattedSnippet(item.content)}
        </p>

        {/* Source context badge */}
        <div className="mt-2 flex items-center gap-1.5 text-[11px]" style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}>
          <span className="shrink-0">{getSourceIcon()}</span>
          <span className="truncate">{item.sourceContext.label}</span>
          {item.isRead && item.type === 'thread' && (
            <Check className="size-3 text-neutral-400" />
          )}
        </div>
      </div>
    </button>
  );
};
