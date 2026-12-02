import { useState, useEffect, useRef } from 'react';
import { Search, X, Hash, MessageSquare, Loader2, Calendar } from 'lucide-react';
import { useChat } from '../../context/ChatContext';
import { sanitizeConversationLabel } from '../../utils/chatHelpers';
import type { ChatMessageSearchResult } from '../../types/workspaceChat';
import ChatModalShell from './ChatModalShell';

interface ChatSearchModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export default function ChatSearchModal({
  isOpen,
  onClose,
}: ChatSearchModalProps) {
  const { activeConversation, conversations, searchMessages, setActiveConversationId } = useChat();

  const [query, setQuery] = useState('');
  const [scopeToCurrent, setScopeToCurrent] = useState(false);
  const [results, setResults] = useState<ChatMessageSearchResult[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);

  const inputRef = useRef<HTMLInputElement>(null);
  const searchTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (isOpen) {
      const focusTimer = setTimeout(() => inputRef.current?.focus(), 50);
      return () => clearTimeout(focusTimer);
    } else {
      setQuery('');
      setResults([]);
      setHasSearched(false);
    }
  }, [isOpen]);

  useEffect(() => {
    if (searchTimeoutRef.current) {
      clearTimeout(searchTimeoutRef.current);
    }

    const trimmed = query.trim();
    if (!trimmed) {
      setResults([]);
      setIsSearching(false);
      setHasSearched(false);
      return;
    }

    setIsSearching(true);
    searchTimeoutRef.current = setTimeout(async () => {
      try {
        const convId = scopeToCurrent && activeConversation ? activeConversation.id : undefined;
        const res = await searchMessages(trimmed, convId);
        setResults(res);
        setHasSearched(true);
      } catch (err) {
        console.error('Search failed:', err);
        setResults([]);
        setHasSearched(true);
      } finally {
        setIsSearching(false);
      }
    }, 250);

    return () => {
      if (searchTimeoutRef.current) {
        clearTimeout(searchTimeoutRef.current);
      }
    };
  }, [query, scopeToCurrent, activeConversation, searchMessages]);

  const handleSelectResult = (result: ChatMessageSearchResult) => {
    setActiveConversationId(result.conversation_id);
    onClose();
  };

  const highlightMatch = (text: string, term: string) => {
    if (!term.trim()) return text;
    const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const regex = new RegExp(`(${escaped})`, 'gi');
    const parts = text.split(regex);
    return parts.map((part, i) =>
      part.toLowerCase() === term.trim().toLowerCase() ? (
        <mark
          key={i}
          className="rounded bg-white/20 px-0.5 font-semibold text-white"
        >
          {part}
        </mark>
      ) : (
        part
      )
    );
  };

  const formatResultTime = (isoString: string) => {
    const d = new Date(isoString);
    return d.toLocaleDateString(undefined, {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  };

  return (
    <ChatModalShell
      isOpen={isOpen}
      onClose={onClose}
      ariaLabel="Search messages"
      maxWidthClass="max-w-2xl"
      alignTop
    >
        {/* Top Input Bar */}
        <div className="flex items-center gap-3 border-b border-white/[0.08] p-4">
          <Search className="size-4 shrink-0 text-neutral-400" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search messages, files, keywords across workspace..."
            className="flex-1 bg-transparent text-sm text-white placeholder-neutral-500 outline-none"
          />
          {isSearching && <Loader2 className="size-4 animate-spin text-neutral-300" />}
          {query && !isSearching && (
            <button
              type="button"
              onClick={() => setQuery('')}
              className="rounded p-1 text-neutral-400 hover:bg-white/[0.07] hover:text-white"
              aria-label="Clear search"
            >
              <X className="size-4" />
            </button>
          )}
        </div>

        {/* Scope Selector Filters */}
        <div className="chat-toolbar flex flex-wrap items-center justify-between gap-2 border-b px-4 py-2 text-xs">
          <div className="flex items-center gap-2">
            <span className="eyebrow">Scope</span>
            <button
              type="button"
              onClick={() => setScopeToCurrent(false)}
              className={`rounded-md border px-2.5 py-1 font-medium transition-colors ${
                !scopeToCurrent
                  ? 'border-white/20 bg-white/[0.09] text-white'
                  : 'border-transparent text-neutral-400 hover:bg-white/[0.05] hover:text-neutral-200'
              }`}
            >
              Entire Workspace
            </button>
            {activeConversation && (
              <button
                type="button"
                onClick={() => setScopeToCurrent(true)}
                className={`flex items-center gap-1 rounded-md border px-2.5 py-1 font-medium transition-colors ${
                  scopeToCurrent
                    ? 'border-white/20 bg-white/[0.09] text-white'
                    : 'border-transparent text-neutral-400 hover:bg-white/[0.05] hover:text-neutral-200'
                }`}
              >
                {activeConversation.type === 'channel' ? (
                  <Hash className="size-3" />
                ) : (
                  <MessageSquare className="size-3" />
                )}
                <span>
                  {sanitizeConversationLabel(
                    activeConversation.name,
                    activeConversation.type,
                    activeConversation.type === 'channel' ? 'channel' : 'Direct Message'
                  )}
                </span>
              </button>
            )}
          </div>
          <span className="font-mono text-[10px] text-neutral-500">
            {hasSearched ? `${results.length} result${results.length === 1 ? '' : 's'}` : 'ESC to close'}
          </span>
        </div>

        {/* Results List */}
        <div className="max-h-96 overflow-y-auto p-2">
          {!query.trim() ? (
            <div className="py-12 text-center text-xs text-neutral-500">
              Type keywords above to search accessible conversations.
            </div>
          ) : isSearching && results.length === 0 ? (
            <div className="flex items-center justify-center py-12 text-xs text-neutral-400">
              <Loader2 className="mr-2 size-4 animate-spin text-neutral-300" />
              Searching messages...
            </div>
          ) : results.length === 0 && hasSearched ? (
            <div className="py-12 text-center text-xs text-neutral-500">
              No messages found matching &quot;{query}&quot;.
            </div>
          ) : (
            <div className="space-y-1">
              {results.map((res) => (
                <button
                  key={res.id}
                  type="button"
                  onClick={() => handleSelectResult(res)}
                  className="flex w-full items-start gap-3 rounded-lg border border-transparent p-3 text-left transition-colors hover:border-white/10 hover:bg-white/[0.04]"
                >
                  <div className="chat-avatar-fallback flex size-8 shrink-0 select-none items-center justify-center rounded-md border text-xs font-semibold">
                    {res.sender_name.charAt(0).toUpperCase()}
                  </div>

                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 truncate">
                        <span className="text-xs font-semibold text-white">
                          {res.sender_name}
                        </span>
                        <span className="flex items-center gap-1 rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 text-[10px] font-medium text-neutral-300">
                          {res.conversation_type === 'channel' ? (
                            <Hash className="size-2.5 text-neutral-400" />
                          ) : (
                            <MessageSquare className="size-2.5 text-neutral-400" />
                          )}
                          {conversations.find((c) => c.id === res.conversation_id)?.name ||
                            sanitizeConversationLabel(
                              res.conversation_name,
                              res.conversation_type
                            )}
                        </span>
                      </div>
                      <span className="flex shrink-0 items-center gap-1 font-mono text-[10px] text-neutral-500">
                        <Calendar className="size-2.5" />
                        {formatResultTime(res.created_at)}
                      </span>
                    </div>

                    <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-neutral-300">
                      {highlightMatch(res.content, query)}
                    </p>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
    </ChatModalShell>
  );
}
