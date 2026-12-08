import { createFileRoute } from '@tanstack/react-router';

import { ChatView } from '@/components/chat/chat-view';

/** The chat surface: sessions, message history, synchronous sends. */
export const Route = createFileRoute('/chat')({
  component: ChatView,
});
