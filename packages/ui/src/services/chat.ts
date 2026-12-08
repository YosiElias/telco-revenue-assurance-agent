import { z } from 'zod';

import { apiFetch, apiRoutes } from '@/api/client';
import {
  chatSessionDetailSchema,
  chatSessionSchema,
  chatTurnRequestSchema,
  chatTurnResponseSchema,
} from '@/schemas/chat';
import type { components } from '@/api/types';

export type ChatSession = components['schemas']['ChatSession'];
export type ChatSessionDetail = components['schemas']['ChatSessionDetail'];
export type ChatTurnResponse = z.infer<typeof chatTurnResponseSchema>;

/** POST /api/v1/chat/sessions — create a session (201; title derived from the first message). */
export function createChatSession(): Promise<ChatSession> {
  return apiFetch(apiRoutes.chatSessions, chatSessionSchema, { method: 'POST' });
}

/** GET /api/v1/chat/sessions — sessions, most recent first. */
export function fetchChatSessions(): Promise<ChatSession[]> {
  return apiFetch(apiRoutes.chatSessions, z.array(chatSessionSchema));
}

/** GET /api/v1/chat/sessions/{session_id} — one session with all messages in append order. */
export function fetchChatSession(sessionId: string): Promise<ChatSessionDetail> {
  return apiFetch(apiRoutes.chatSession(sessionId), chatSessionDetailSchema);
}

/**
 * POST /api/v1/chat/sessions/{session_id}/messages — one synchronous agent
 * turn: a single JSON request/response, no SSE and no WebSocket. The request
 * body is validated client-side against the contract before it is sent.
 */
export function sendChatMessage(sessionId: string, content: string): Promise<ChatTurnResponse> {
  const body = chatTurnRequestSchema.parse({ content });
  return apiFetch(apiRoutes.chatMessages(sessionId), chatTurnResponseSchema, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
}
