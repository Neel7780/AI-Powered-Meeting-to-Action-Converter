import { X, AtSign, ArrowRight } from 'lucide-react';
import { useChat } from '../../context/ChatContext';

export default function ChatNotificationToast() {
  const { toastNotifications, dismissToast, setActiveConversationId } = useChat();

  if (toastNotifications.length === 0) return null;

  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-full max-w-sm flex-col gap-2"
    >
      {toastNotifications.map((toast) => (
        <div
          key={toast.id}
          className="pointer-events-auto flex items-start gap-3 rounded-xl border border-white/15 bg-[#0b0b0e]/95 p-3.5 text-white shadow-2xl backdrop-blur-md transition-all duration-300"
        >
          <div className="flex size-8 shrink-0 items-center justify-center rounded-md border border-white/10 bg-[#15151b] text-xs font-semibold text-white">
            {toast.sender_name.charAt(0).toUpperCase()}
          </div>

          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              <span className="truncate text-xs font-semibold text-white">
                {toast.sender_name}
              </span>
              <span className="truncate text-[10px] text-neutral-500">
                in {toast.conversation_name}
              </span>
              {toast.is_mention && (
                <span className="inline-flex items-center gap-0.5 rounded border border-amber-500/30 bg-amber-500/15 px-1.5 py-0.2 font-mono text-[9px] font-medium text-amber-200">
                  <AtSign className="size-2.5" /> mention
                </span>
              )}
            </div>

            <p className="mt-0.5 line-clamp-2 text-xs text-neutral-300">
              {toast.content}
            </p>

            <button
              type="button"
              onClick={() => {
                setActiveConversationId(toast.conversation_id);
                dismissToast(toast.id);
              }}
              className="mt-2 inline-flex items-center gap-1 text-[11px] font-semibold text-white transition-colors hover:text-neutral-300"
            >
              View Conversation <ArrowRight className="size-3" />
            </button>
          </div>

          <button
            type="button"
            onClick={() => dismissToast(toast.id)}
            className="rounded p-1 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white"
            aria-label="Dismiss notification"
          >
            <X className="size-4" />
          </button>
        </div>
      ))}
    </div>
  );
}
