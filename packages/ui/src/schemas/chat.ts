import { z } from 'zod';

import type { components } from '@/api/types';

/**
 * Chat schemas. `ToolEvent.arguments` and `ToolEvent.result` are open objects
 * in the contract (openapi-typescript renders a bare `type: object` as
 * `Record<string, never>`); the UI treats them as opaque JSON, so the two
 * view types below widen exactly those fields to optional `unknown` (zod
 * cannot require a field whose only valid schema is unknown) while staying
 * derived from the generated contract types. Every other field is pinned to
 * the generated type, so a contract change fails to compile here.
 */
export type ToolEventView = Omit<components['schemas']['ToolEvent'], 'arguments' | 'result'> & {
  arguments?: unknown;
  result?: unknown;
};

export type ChatTurnResponseView = Omit<
  components['schemas']['ChatTurnResponse'],
  'tool_events'
> & {
  tool_events: ToolEventView[];
};

export const chatRoleSchema = z.enum(['user', 'assistant', 'tool']);

export const chatSessionSchema = z
  .object({
    session_id: z.string().uuid(),
    title: z.string().nullable(),
    created_at: z.string(),
    updated_at: z.string(),
  })
  .strict() satisfies z.ZodType<components['schemas']['ChatSession']>;

export const chatMessageSchema = z
  .object({
    message_id: z.string().uuid(),
    session_id: z.string().uuid(),
    position: z.number().int().min(1),
    role: chatRoleSchema,
    content: z.string(),
    tool_name: z.string().nullable(),
    created_at: z.string(),
  })
  .strict() satisfies z.ZodType<components['schemas']['ChatMessage']>;

export const chatSessionDetailSchema = z
  .object({
    session: chatSessionSchema,
    messages: z.array(chatMessageSchema),
  })
  .strict() satisfies z.ZodType<components['schemas']['ChatSessionDetail']>;

export const chatTurnRequestSchema = z
  .object({
    content: z.string().min(1).max(8000),
  })
  .strict() satisfies z.ZodType<components['schemas']['ChatTurnRequest']>;

export const toolNameSchema = z.enum([
  'predict_churn',
  'predict_fraud',
  'predict_qoe',
  'fetch_customer_data',
]);

export const toolEventSchema = z
  .object({
    tool_name: toolNameSchema,
    arguments: z.unknown(),
    status: z.enum(['ok', 'error']),
    duration_ms: z.number().int().min(0),
    error: z.string().nullable(),
    result: z.unknown(),
  })
  .strict() satisfies z.ZodType<ToolEventView>;

export const tokenUsageSchema = z
  .object({
    prompt_tokens: z.number().int(),
    completion_tokens: z.number().int(),
    total_tokens: z.number().int(),
    llm_calls: z.number().int(),
  })
  .strict() satisfies z.ZodType<components['schemas']['TokenUsage']>;

export const chatTurnResponseSchema = z
  .object({
    session_id: z.string().uuid(),
    user_message_id: z.string().uuid(),
    assistant_message_id: z.string().uuid(),
    answer: z.string(),
    truncated: z.boolean(),
    tool_events: z.array(toolEventSchema),
    usage: tokenUsageSchema,
    created_at: z.string(),
  })
  .strict() satisfies z.ZodType<ChatTurnResponseView>;
