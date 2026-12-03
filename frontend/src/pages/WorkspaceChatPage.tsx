import { useState, useEffect } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { Loader2, MessageSquare } from 'lucide-react';
import '@fontsource-variable/dm-sans';
import '@fontsource-variable/manrope';
import '../dashboard-theme.css';
import '../dashboard-layout.css';
import Navbar from '../components/layout/Navbar';
import Sidebar, { useSidebarCollapsed } from '../components/layout/Sidebar';
import { ChatProvider, useChat } from '../context/ChatContext';
import { useAuth } from '../context/AuthContext';
import { DashboardLightContext, useDashboardTheme } from '../context/DashboardThemeContext';
import { useWorkspace } from '../context/WorkspaceContext';
import ChatSidebar from '../components/chat/ChatSidebar';
import ConversationHeader from '../components/chat/ConversationHeader';
import MessageList from '../components/chat/MessageList';
import MessageComposer from '../components/chat/MessageComposer';
import ConversationDetailsDrawer from '../components/chat/ConversationDetailsDrawer';
import ChatSearchModal from '../components/chat/ChatSearchModal';
import ChatNotificationToast from '../components/chat/ChatNotificationToast';
import CreateChannelModal from '../components/chat/CreateChannelModal';
import { BrowseChannelsView } from '../components/chat/BrowseChannelsModal';
import NewDmModal from '../components/chat/NewDmModal';
import type { WorkspaceMessage } from '../types/workspaceChat';

export type DetailsDrawerTab = 'about' | 'members' | 'files' | 'pinned';

function WorkspaceChatInner() {
  const { conversationId } = useParams<{ conversationId?: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const { currentWorkspace, loading: workspaceLoading } = useWorkspace();
  const {
    conversations,
    loadingConversations,
    activeConversation,
    setActiveConversationId,
    jumpToMessage,
  } = useChat();

  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [showCreateChannelModal, setShowCreateChannelModal] = useState(false);
  const [showBrowseChannels, setShowBrowseChannels] = useState(false);
  const [showNewDmModal, setShowNewDmModal] = useState(false);
  const [showMobileChannels, setShowMobileChannels] = useState(false);

  useEffect(() => {
    setShowBrowseChannels(false);
    setShowDetails(false);
  }, [currentWorkspace?.id]);
  const [showDetails, setShowDetails] = useState(false);
  const [detailsTab, setDetailsTab] = useState<DetailsDrawerTab>('about');
  const [replyingTo, setReplyingTo] = useState<{
    id: string;
    senderName: string;
    excerpt: string;
  } | null>(null);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setIsSearchOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  useEffect(() => {
    if (!conversationId || loadingConversations || conversations.length === 0) {
      return;
    }

    const targetMessageId = searchParams.get('messageId');
    const isAccessible = conversations.some((c) => c.id === conversationId);
    if (isAccessible) {
      if (targetMessageId) {
        jumpToMessage(conversationId, targetMessageId);
        const nextParams = new URLSearchParams(searchParams);
        nextParams.delete('messageId');
        setSearchParams(nextParams, { replace: true });
      } else {
        setActiveConversationId(conversationId);
      }
    } else {
      // Invalid, nonexistent, cross-workspace, or inaccessible conversation ID:
      // never query/subscribe to it; cleanly fall back to /workspace-chat.
      navigate('/workspace-chat', { replace: true });
    }
  }, [
    conversationId,
    conversations,
    loadingConversations,
    setActiveConversationId,
    jumpToMessage,
    searchParams,
    setSearchParams,
    navigate,
  ]);

  const handleReply = (message: WorkspaceMessage) => {
    setReplyingTo({
      id: message.id,
      senderName: message.sender?.display_name || 'Member',
      excerpt: message.content.slice(0, 100),
    });
  };

  const openDetailsTab = (tab: DetailsDrawerTab) => {
    if (showDetails && detailsTab === tab) {
      setShowDetails(false);
    } else {
      setDetailsTab(tab);
      setShowDetails(true);
    }
  };

  if (workspaceLoading) {
    return (
      <div className="chat-stage flex h-full w-full items-center justify-center text-white">
        <div className="text-center">
          <div className="chat-icon-box mx-auto flex size-10 items-center justify-center rounded-lg border">
            <Loader2 className="size-5 animate-spin text-neutral-300" />
          </div>
          <p className="mt-3 font-mono text-[11px] uppercase tracking-wider text-neutral-500">
            Loading workspace chat
          </p>
        </div>
      </div>
    );
  }

  if (!currentWorkspace) {
    return (
      <div className="chat-stage relative flex h-full w-full items-center justify-center p-6 text-center text-white">
        <div aria-hidden="true" className="hero-atmosphere pointer-events-none absolute inset-0 opacity-40" />
        <div className="panel relative max-w-md p-6">
          <div className="chat-icon-box mx-auto mb-3 flex size-10 items-center justify-center rounded-lg border text-neutral-300">
            <MessageSquare className="size-5" />
          </div>
          <h2 className="text-base font-semibold tracking-tight text-white">
            No workspace selected
          </h2>
          <p className="mt-1.5 text-sm text-neutral-400">
            Create or select a workspace from the navigation sidebar to open Workspace Chat.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="chat-stage relative flex h-full flex-1 overflow-hidden text-white">
      {/* Subtle ActionPulse grid atmosphere behind conversation stage */}
      <div
        aria-hidden="true"
        className="app-grid pointer-events-none absolute inset-0 opacity-50"
      />

      {/* Desktop Chat Sidebar */}
      <div className="relative z-10 hidden lg:block lg:shrink-0">
        <ChatSidebar
          onSelectConversation={() => setShowBrowseChannels(false)}
          onOpenSearch={() => setIsSearchOpen(true)}
          onOpenBrowseChannels={() => setShowBrowseChannels(true)}
          onOpenCreateChannel={() => setShowCreateChannelModal(true)}
          onOpenNewDm={() => setShowNewDmModal(true)}
        />
      </div>

      {/* Mobile Chat Sidebar Overlay */}
      {showMobileChannels && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <button
            type="button"
            aria-label="Close channels sidebar"
            className="dashboard-scrim absolute inset-0 bg-black/75 backdrop-blur-sm"
            onClick={() => setShowMobileChannels(false)}
          />
          <div className="chat-sidebar relative z-10 h-full w-72 border-r shadow-2xl">
            <ChatSidebar
              onSelectConversation={() => {
                setShowMobileChannels(false);
                setShowBrowseChannels(false);
              }}
              onOpenSearch={() => {
                setShowMobileChannels(false);
                setIsSearchOpen(true);
              }}
              onOpenBrowseChannels={() => {
                setShowMobileChannels(false);
                setShowBrowseChannels(true);
              }}
              onOpenCreateChannel={() => {
                setShowMobileChannels(false);
                setShowCreateChannelModal(true);
              }}
              onOpenNewDm={() => {
                setShowMobileChannels(false);
                setShowNewDmModal(true);
              }}
            />
          </div>
        </div>
      )}

      {/* Center Conversation / Channel Discovery Area */}
      <div className="relative z-10 flex min-w-0 flex-1 flex-col overflow-hidden bg-transparent">
        {showBrowseChannels ? (
          <BrowseChannelsView
            isOpen={showBrowseChannels}
            onClose={() => setShowBrowseChannels(false)}
            onCreateChannel={() => {
              setShowBrowseChannels(false);
              setShowCreateChannelModal(true);
            }}
            onOpenSidebar={() => setShowMobileChannels(true)}
            variant="panel"
          />
        ) : (
          <>
            {activeConversation && (
              <ConversationHeader
                onToggleSidebar={() => setShowMobileChannels((v) => !v)}
                onToggleDetails={() => {
                  setDetailsTab('about');
                  setShowDetails((v) => !v);
                }}
                onOpenPinned={() => openDetailsTab('pinned')}
                onOpenMembers={() => openDetailsTab('members')}
                isDetailsOpen={showDetails}
                onOpenSearch={() => setIsSearchOpen(true)}
              />
            )}

            <MessageList
              onReply={handleReply}
              onOpenSidebar={() => setShowMobileChannels(true)}
              onOpenBrowseChannels={() => setShowBrowseChannels(true)}
              onOpenNewDm={() => setShowNewDmModal(true)}
            />

            {activeConversation && (
              <MessageComposer
                replyingTo={replyingTo}
                onCancelReply={() => setReplyingTo(null)}
              />
            )}
          </>
        )}
      </div>

      {/* Right Details Panel — Desktop side panel & Mobile slide-over overlay */}
      {showDetails && !showBrowseChannels && (
        <>
          <div className="relative z-10 hidden lg:block lg:shrink-0">
            <ConversationDetailsDrawer
              isOpen={showDetails}
              onClose={() => setShowDetails(false)}
              activeTab={detailsTab}
              onTabChange={setDetailsTab}
            />
          </div>

          <div className="fixed inset-0 z-50 flex justify-end lg:hidden">
            <button
              type="button"
              aria-label="Close conversation details"
              className="dashboard-scrim absolute inset-0 bg-black/75 backdrop-blur-sm"
              onClick={() => setShowDetails(false)}
            />
            <div className="chat-drawer relative z-10 h-full max-w-[90vw] border-l shadow-2xl">
              <ConversationDetailsDrawer
                isOpen={showDetails}
                onClose={() => setShowDetails(false)}
                activeTab={detailsTab}
                onTabChange={setDetailsTab}
              />
            </div>
          </div>
        </>
      )}

      {/* Modals (portaled to document.body via ChatModalShell) */}
      <ChatSearchModal
        isOpen={isSearchOpen}
        onClose={() => setIsSearchOpen(false)}
      />

      <CreateChannelModal
        isOpen={showCreateChannelModal}
        onClose={() => setShowCreateChannelModal(false)}
      />

      <NewDmModal
        isOpen={showNewDmModal}
        onClose={() => setShowNewDmModal(false)}
      />

      {/* In-app Toast Notification Container */}
      <ChatNotificationToast />
    </div>
  );
}

export default function WorkspaceChatPage() {
  const { user } = useAuth();
  const { currentWorkspace } = useWorkspace();
  const { light, toggleTheme } = useDashboardTheme();
  const chatScope = `${user?.id ?? ''}/${currentWorkspace?.id ?? ''}`;
  const [showMobileSidebar, setShowMobileSidebar] = useState(false);
  const { collapsed: sidebarCollapsed, toggleCollapsed: toggleSidebar } = useSidebarCollapsed();

  return (
    <DashboardLightContext.Provider value={light}>
      <div
        className="app-canvas flex h-screen overflow-hidden text-white"
        data-dashboard-theme={light ? 'light' : 'dark'}
      >
        <aside
          className={`sticky top-0 hidden h-screen shrink-0 border-r border-white/[0.06] transition-[width] duration-200 lg:block ${
            sidebarCollapsed ? 'w-[68px]' : 'w-64'
          }`}
        >
          <Sidebar collapsed={sidebarCollapsed} onToggleCollapse={toggleSidebar} />
        </aside>

        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <Navbar
            onMenuClick={() => setShowMobileSidebar((v) => !v)}
            dashboardTheme={{ light, toggle: toggleTheme }}
          />

          {/* Main App Mobile Sidebar */}
          {showMobileSidebar && (
            <div className="fixed inset-0 z-50 lg:hidden">
              <button
                type="button"
                aria-label="Close navigation"
                className="dashboard-scrim absolute inset-0 bg-black/75 backdrop-blur-sm"
                onClick={() => setShowMobileSidebar(false)}
              />
              <aside className="rise-in relative z-10 h-full w-72 border-r border-white/10 shadow-2xl">
                <Sidebar onClose={() => setShowMobileSidebar(false)} />
              </aside>
            </div>
          )}

          {/* Workspace Chat Main Content Area */}
          <main className="flex min-h-0 min-w-0 flex-1 overflow-hidden">
            <ChatProvider key={chatScope}>
              <WorkspaceChatInner />
            </ChatProvider>
          </main>
        </div>
      </div>
    </DashboardLightContext.Provider>
  );
}
