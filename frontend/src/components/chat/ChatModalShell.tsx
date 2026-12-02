import { useEffect, useEffectEvent, useRef, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useDashboardLight } from '../../context/DashboardThemeContext';

interface ChatModalShellProps {
  isOpen: boolean;
  onClose: () => void;
  ariaLabel: string;
  maxWidthClass?: string;
  containerClassName?: string;
  disableClose?: boolean;
  alignTop?: boolean;
  children: ReactNode;
}

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

const openPanels: HTMLDivElement[] = [];
let previousBodyOverflow = '';

/**
 * Renders workspace chat modals via a document.body portal with an opaque dark backdrop,
 * Escape-to-close, backdrop click dismissal, focus trapping/restoration, and body scroll locking.
 */
export default function ChatModalShell({
  isOpen,
  onClose,
  ariaLabel,
  maxWidthClass = 'max-w-md',
  containerClassName = '',
  disableClose = false,
  alignTop = false,
  children,
}: ChatModalShellProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const light = useDashboardLight();
  const dismiss = useEffectEvent((event: KeyboardEvent) => {
    if (disableClose) return;
    event.stopPropagation();
    onClose();
  });

  useEffect(() => {
    const panel = panelRef.current;
    if (!isOpen || !panel) return;

    if (openPanels.length === 0) {
      previousBodyOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    }
    openPanels.push(panel);

    const previousFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const rafId = window.requestAnimationFrame(() => {
      if (openPanels.at(-1) !== panel || panel.contains(document.activeElement)) return;
      const firstFocusable = panel.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      (firstFocusable ?? panel).focus();
    });

    const handleKeyDown = (e: KeyboardEvent) => {
      if (openPanels.at(-1) !== panel) return;
      if (e.key === 'Escape') {
        dismiss(e);
        return;
      }

      if (e.key === 'Tab') {
        const focusables = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
          (el) => el.offsetParent !== null
        );
        if (focusables.length === 0) {
          e.preventDefault();
          panel.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (e.shiftKey && (active === first || !panel.contains(active))) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && (active === last || !panel.contains(active))) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener('keydown', handleKeyDown);
      const wasTop = openPanels.at(-1) === panel;
      openPanels.splice(openPanels.indexOf(panel), 1);
      if (openPanels.length === 0) {
        document.body.style.overflow = previousBodyOverflow;
      }
      if (wasTop && previousFocus?.isConnected) {
        previousFocus.focus();
      }
    };
  }, [isOpen]);

  if (!isOpen) return null;

  const modalContent = (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={ariaLabel}
      data-dashboard-theme={light ? 'light' : 'dark'}
      className={`dashboard-scrim fixed inset-0 z-[100] flex justify-center bg-black/80 p-3 backdrop-blur-sm sm:p-4 ${
        alignTop ? 'items-start pt-[8vh] sm:pt-[10vh]' : 'items-center'
      }`}
      onClick={() => {
        if (!disableClose) onClose();
      }}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        className={`chat-surface relative w-full ${maxWidthClass} overflow-hidden rounded-xl border text-white shadow-2xl outline-none ${containerClassName}`}
        onClick={(e) => e.stopPropagation()}
      >
        {children}
      </div>
    </div>
  );

  if (typeof document !== 'undefined') {
    return createPortal(modalContent, document.body);
  }
  return modalContent;
}
