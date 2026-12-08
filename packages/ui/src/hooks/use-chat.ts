import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  createChatSession,
  fetchChatSession,
  fetchChatSessions,
  sendChatMessage,
} from '@/services/chat';
import { queryKeys } from './query-keys';

/** GET /api/v1/chat/sessions — the session list, most recent first. */
export function useChatSessions() {
  return useQuery({ queryKey: queryKeys.chatSessions, queryFn: fetchChatSessions });
}

/** POST /api/v1/chat/sessions — create a session and select it. */
export function useCreateChatSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: createChatSession,
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.chatSessions });
    },
  });
}

/** GET /api/v1/chat/sessions/{session_id} — the session with its message history. */
export function useChatSession(sessionId: string) {
  return useQuery({
    queryKey: queryKeys.chatSession(sessionId),
    queryFn: () => fetchChatSession(sessionId),
  });
}

/**
 * POST /api/v1/chat/sessions/{session_id}/messages — one synchronous agent
 * turn. The mutation resolves only when the full response arrives (the
 * contract bounds the turn well inside the client's 300s budget); on success
 * the persisted transcript refetches so the message list shows the turn.
 */
export function useSendChatMessage(sessionId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (content: string) => sendChatMessage(sessionId, content),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.chatSession(sessionId) }),
        queryClient.invalidateQueries({ queryKey: queryKeys.chatSessions }),
      ]);
    },
  });
}
