import { useState, useEffect } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Loader2, MessageSquare } from 'lucide-react';
import Navbar from '../components/layout/Navbar';
import Sidebar, { useSidebarCollapsed } from '../components/layout/Sidebar';
import { ChatProvider, useChat } from '../context/ChatContext';
import { useAuth } from '../context/AuthContext';
import { useWorkspace } from '../context/WorkspaceContext';
import ChatSidebar from '../components/chat/ChatSidebar';
import ConversationHeader from '../components/chat/ConversationHeader';
import MessageList from '../components/chat/MessageList';
import MessageComposer from '../components/chat/MessageComposer';
import ConversationDetailsDrawer from '../components/chat/ConversationDetailsDrawer';
import ChatSearchModal from '../components/chat/ChatSearchModal';
import ChatNotificationToast from '../components/chat/ChatNotificationToast';
import CreateChannelModal from '../components/chat/CreateChannelModal';
import BrowseChannelsModal from '../components/chat/BrowseChannelsModal';
import NewDmModal from '../components/chat/NewDmModal';
import type { WorkspaceMessage } from '../types/workspaceChat';

export type DetailsDrawerTab = 'about' | 'members' | 'files' | 'pinned';

function WorkspaceChatInner() {
  const { conversationId } = useParams<{ conversationId?: string }>();
  const navigate = useNavigate();
  const { currentWorkspace, loading: workspaceLoading } = useWorkspace();
  const {
    conversations,
    loadingConversations,
    activeConversation,
    setActiveConversationId,
  } = useChat();

  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [showCreateChannelModal, setShowCreateChannelModal] = useState(false);
  const [showBrowseChannelsModal, setShowBrowseChannelsModal] = useState(false);
  const [showNewDmModal, setShowNewDmModal] = useState(false);
  const [showMobileChannels, setShowMobileChannels] = useState(false);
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

    const isAccessible = conversations.some((c) => c.id === conversationId);
    if (isAccessible) {
      setActiveConversationId(conversationId);
    } else {
      // Invalid, nonexistent, cross-workspace, or inaccessible conversation ID:
      // never query/subscribe to it; cleanly fall back to /workspace-chat.
      navigate('/workspace-chat', { replace: true });
    }
  }, [conversationId, conversations, loadingConversations, setActiveConversationId, navigate]);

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
      <div className="flex h-full w-full items-center justify-center bg-[#050507] text-white">
        <div className="text-center">
          <div className="mx-auto flex size-10 items-center justify-center rounded-lg border border-white/10 bg-[#0b0b0e]">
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
      <div className="relative flex h-full w-full items-center justify-center bg-[#050507] p-6 text-center text-white">
        <div aria-hidden="true" className="hero-atmosphere pointer-events-none absolute inset-0 opacity-40" />
        <div className="panel relative max-w-md p-6">
          <div className="mx-auto mb-3 flex size-10 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-neutral-300">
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
    <div className="relative flex h-full flex-1 overflow-hidden bg-[#050507] text-white">
      {/* Subtle ActionPulse grid atmosphere behind conversation stage */}
      <div
        aria-hidden="true"
        className="app-grid pointer-events-none absolute inset-0 opacity-50"
      />

      {/* Desktop Chat Sidebar */}
      <div className="relative z-10 hidden lg:block lg:shrink-0">
        <ChatSidebar
          onOpenSearch={() => setIsSearchOpen(true)}
          onOpenBrowseChannels={() => setShowBrowseChannelsModal(true)}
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
            className="absolute inset-0 bg-black/75 backdrop-blur-sm"
            onClick={() => setShowMobileChannels(false)}
          />
          <div className="relative z-10 h-full w-72 border-r border-white/10 bg-[#070709] shadow-2xl">
            <ChatSidebar
              onSelectConversation={() => setShowMobileChannels(false)}
              onOpenSearch={() => {
                setShowMobileChannels(false);
                setIsSearchOpen(true);
              }}
              onOpenBrowseChannels={() => {
                setShowMobileChannels(false);
                setShowBrowseChannelsModal(true);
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

      {/* Center Conversation Area */}
      <div className="relative z-10 flex min-w-0 flex-1 flex-col overflow-hidden bg-transparent">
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

        <MessageList onReply={handleReply} />

        {activeConversation && (
          <MessageComposer
            replyingTo={replyingTo}
            onCancelReply={() => setReplyingTo(null)}
          />
        )}
      </div>

      {/* Right Details Panel — Desktop side panel & Mobile slide-over overlay */}
      {showDetails && (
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
              className="absolute inset-0 bg-black/75 backdrop-blur-sm"
              onClick={() => setShowDetails(false)}
            />
            <div className="relative z-10 h-full max-w-[90vw] border-l border-white/10 bg-[#09090c] shadow-2xl">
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

      {/* Search Modal */}
      <ChatSearchModal
        isOpen={isSearchOpen}
        onClose={() => setIsSearchOpen(false)}
      />

      {/* In-app Toast Notification Container */}
      <CreateChannelModal
        isOpen={showCreateChannelModal}
        onClose={() => setShowCreateChannelModal(false)}
      />

      <BrowseChannelsModal
        isOpen={showBrowseChannelsModal}
        onClose={() => setShowBrowseChannelsModal(false)}
        onCreateChannel={() => {
          setShowBrowseChannelsModal(false);
          setShowCreateChannelModal(true);
        }}
      />

      <NewDmModal
        isOpen={showNewDmModal}
        onClose={() => setShowNewDmModal(false)}
      />

      <ChatNotificationToast />
    </div>
  );
}

export default function WorkspaceChatPage() {
  const { user } = useAuth();
  const { currentWorkspace } = useWorkspace();
  const chatScope = `${user?.id ?? ''}/${currentWorkspace?.id ?? ''}`;
  const [showMobileSidebar, setShowMobileSidebar] = useState(false);
  const { collapsed: sidebarCollapsed, toggleCollapsed: toggleSidebar } = useSidebarCollapsed();

  return (
    <div className="app-canvas flex h-screen overflow-hidden text-white">
      {/* Main App Desktop Sidebar */}
      <aside
        className={`sticky top-0 hidden h-screen shrink-0 border-r border-white/[0.06] transition-[width] duration-200 lg:block ${
          sidebarCollapsed ? 'w-[68px]' : 'w-64'
        }`}
      >
        <Sidebar collapsed={sidebarCollapsed} onToggleCollapse={toggleSidebar} />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <Navbar onMenuClick={() => setShowMobileSidebar((v) => !v)} />

        {/* Main App Mobile Sidebar */}
        {showMobileSidebar && (
          <div className="fixed inset-0 z-50 lg:hidden">
            <button
              type="button"
              aria-label="Close navigation"
              className="absolute inset-0 bg-black/75 backdrop-blur-sm"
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
  );
}
