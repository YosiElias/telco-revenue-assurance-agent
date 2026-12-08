import { http, HttpResponse } from 'msw';

import { apiRouteTemplates, apiRoutes } from '@/api/client';
import type { components } from '@/api/types';
import { createApiStore } from './api-store';

/**
 * Default MSW handlers: the api-http contract over the shared in-memory
 * store. Every path is derived from the same route constants the service
 * layer uses (the `{param}` templates get MSW's `:param` markers), so the
 * mocks can never drift to a different URL shape than the app calls.
 */

/** The store backing the default handlers; reset between tests in setup.ts. */
export const apiStore = createApiStore();

/** Convert a contract `{param}` template into an MSW path pattern. */
function mswRoute(template: string): string {
  return template.replace(/\{(\w+)\}/g, ':$1');
}

type ErrorCode = components['schemas']['Error']['code'];

function errorResponse(
  status: number,
  code: ErrorCode,
  message: string,
  details: components['schemas']['ErrorDetail'][] | null = null,
): Response {
  return HttpResponse.json({ code, message, details }, { status });
}

interface ChatTurnRequestBody {
  content?: unknown;
}

export const handlers = [
  http.get(apiRoutes.health, () =>
    HttpResponse.json({
      status: 'ok',
      checks: [
        { name: 'database', status: 'ok' },
        { name: 'ogx', status: 'ok' },
      ],
    }),
  ),

  http.get(apiRoutes.metricsSummary, () => HttpResponse.json(apiStore.metricsSummary())),

  http.post(apiRoutes.scoringRuns, () => HttpResponse.json(apiStore.createRun(), { status: 202 })),

  http.get(apiRoutes.scoringRuns, () => HttpResponse.json(apiStore.listRuns())),

  http.get(mswRoute(apiRouteTemplates.scoringRun), ({ params }) => {
    const run = apiStore.pollRun(String(params.run_id));
    if (!run) {
      return errorResponse(404, 'NOT_FOUND', 'Scoring run not found');
    }
    return HttpResponse.json(run);
  }),

  http.post(apiRoutes.chatSessions, () =>
    HttpResponse.json(apiStore.createSession(), { status: 201 }),
  ),

  http.get(apiRoutes.chatSessions, () => HttpResponse.json(apiStore.listSessions())),

  http.get(mswRoute(apiRouteTemplates.chatSession), ({ params }) => {
    const detail = apiStore.getSession(String(params.session_id));
    if (!detail) {
      return errorResponse(404, 'NOT_FOUND', 'Chat session not found');
    }
    return HttpResponse.json(detail);
  }),

  http.post(mswRoute(apiRouteTemplates.chatMessages), async ({ params, request }) => {
    const sessionId = String(params.session_id);
    const body = (await request.json().catch(() => null)) as ChatTurnRequestBody | null;
    if (body === null || typeof body.content !== 'string') {
      return errorResponse(400, 'VALIDATION_ERROR', 'Request validation failed', [
        { field: 'content', message: 'Field required' },
      ]);
    }
    if (body.content.length < 1 || body.content.length > 8000) {
      return errorResponse(400, 'VALIDATION_ERROR', 'Request validation failed', [
        { field: 'content', message: 'String should have at most 8000 characters' },
      ]);
    }
    const turn = apiStore.sendMessage(sessionId, body.content);
    if (!turn) {
      return errorResponse(404, 'NOT_FOUND', 'Chat session not found');
    }
    return HttpResponse.json(turn);
  }),
];
