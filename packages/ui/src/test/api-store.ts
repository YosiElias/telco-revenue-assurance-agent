import type { components } from '@/api/types';
import type { ChatTurnResponse } from '@/services/chat';

/**
 * An in-memory implementation of the api-http contract's observable
 * behaviour, used by the MSW handlers to drive component tests: metrics are
 * all-null until a run completes, run polls advance pending -> processing ->
 * completed, and chat turns append the persisted transcript. Field values
 * mirror the examples frozen in contracts/openapi.yaml.
 */

type ChatMessage = components['schemas']['ChatMessage'];
type ChatSession = components['schemas']['ChatSession'];
type ChatSessionDetail = components['schemas']['ChatSessionDetail'];
type MetricsSummary = components['schemas']['MetricsSummary'];
type ScoringRunCreated = components['schemas']['ScoringRunCreated'];
type ScoringRunDetail = components['schemas']['ScoringRunDetail'];
type ScoringRunSummary = components['schemas']['ScoringRunSummary'];

interface ChatSessionRow extends ChatSession {
  messages: ChatMessage[];
}

interface ScoringRunRow {
  summary: ScoringRunSummary;
  detail: ScoringRunDetail;
  polls: number;
}

const TOTAL_CUSTOMERS = 25_091;
const TRANSACTIONS_SCORED = 998_877;

function nowIso(): string {
  return new Date().toISOString();
}

function newId(): string {
  return crypto.randomUUID();
}

const POPULATED_SUMMARY: MetricsSummary = {
  run_id: '0e9d7a34-6f2a-4bd8-9c1f-8a2b5c7d1234',
  generated_at: '2026-12-07T16:41:02Z',
  customers_scored: TOTAL_CUSTOMERS,
  transactions_scored: TRANSACTIONS_SCORED,
  overall_churn_rate: 0.264,
  fraud_count: 5231,
  avg_qoe_by_region: [
    { region: 'region-01', avg_qoe: 82.1, customers_scored: 2510 },
    { region: 'region-03', avg_qoe: 74.8, customers_scored: 2980 },
    { region: 'region-07', avg_qoe: 61.4, customers_scored: 3412 },
  ],
  worst_region: 'region-07',
  revenue_at_risk: 1_520_340.5,
  total_revenue_scored: 5_762_011.25,
};

const CHAT_ANSWER =
  'In region-07, 41% of fraud-flagged customers are also predicted to churn, and its average QoE of 61.4 is the lowest of all regions.';

export function createApiStore() {
  const runs = new Map<string, ScoringRunRow>();
  const sessions = new Map<string, ChatSessionRow>();
  let hasCompletedRun = false;

  function reset(): void {
    runs.clear();
    sessions.clear();
    hasCompletedRun = false;
  }

  /** A run that already reached completed, so metrics render populated. */
  function seedCompletedRun(): ScoringRunSummary {
    const runId = newId();
    const createdAt = '2026-12-07T16:38:44Z';
    const finishedAt = '2026-12-07T16:52:10Z';
    const summary: ScoringRunSummary = {
      run_id: runId,
      status: 'completed',
      created_at: createdAt,
      finished_at: finishedAt,
    };
    runs.set(runId, {
      summary,
      detail: {
        run_id: runId,
        status: 'completed',
        created_at: createdAt,
        started_at: '2026-12-07T16:38:45Z',
        finished_at: finishedAt,
        total_customers: TOTAL_CUSTOMERS,
        processed_customers: TOTAL_CUSTOMERS,
        failed_customers: 3,
        error: null,
      },
      polls: 0,
    });
    hasCompletedRun = true;
    return summary;
  }

  /** A chat session with no messages yet; returns its row for seeding. */
  function seedSession(): ChatSessionRow {
    const session: ChatSessionRow = {
      session_id: newId(),
      title: null,
      created_at: nowIso(),
      updated_at: nowIso(),
      messages: [],
    };
    sessions.set(session.session_id, session);
    return session;
  }

  function metricsSummary(): MetricsSummary {
    if (!hasCompletedRun) {
      return {
        run_id: null,
        generated_at: nowIso(),
        customers_scored: null,
        transactions_scored: null,
        overall_churn_rate: null,
        fraud_count: null,
        avg_qoe_by_region: null,
        worst_region: null,
        revenue_at_risk: null,
        total_revenue_scored: null,
      };
    }
    return POPULATED_SUMMARY;
  }

  function createRun(): ScoringRunCreated {
    const runId = newId();
    const createdAt = nowIso();
    runs.set(runId, {
      summary: { run_id: runId, status: 'pending', created_at: createdAt, finished_at: null },
      detail: {
        run_id: runId,
        status: 'pending',
        created_at: createdAt,
        started_at: null,
        finished_at: null,
        total_customers: 0,
        processed_customers: 0,
        failed_customers: 0,
        error: null,
      },
      polls: 0,
    });
    return { run_id: runId, status: 'pending', created_at: createdAt };
  }

  function listRuns(): ScoringRunSummary[] {
    // Most recent first.
    return [...runs.values()].map((row) => row.summary).reverse();
  }

  /** Each poll advances the run one lifecycle step, like the real worker. */
  function pollRun(runId: string): ScoringRunDetail | undefined {
    const row = runs.get(runId);
    if (!row) {
      return undefined;
    }
    row.polls += 1;
    if (row.detail.status === 'pending') {
      row.detail = {
        ...row.detail,
        status: 'processing',
        started_at: nowIso(),
        total_customers: TOTAL_CUSTOMERS,
        processed_customers: 12_000,
      };
      row.summary = { ...row.summary, status: 'processing' };
    } else if (row.detail.status === 'processing') {
      row.detail = {
        ...row.detail,
        status: 'completed',
        finished_at: nowIso(),
        processed_customers: row.detail.total_customers,
      };
      row.summary = { ...row.summary, status: 'completed', finished_at: row.detail.finished_at };
      hasCompletedRun = true;
    }
    return row.detail;
  }

  function createSession(): ChatSession {
    return toSessionSummary(seedSession());
  }

  /** The wire shape of a session row without its messages. */
  function toSessionSummary(row: ChatSessionRow): ChatSession {
    return {
      session_id: row.session_id,
      title: row.title,
      created_at: row.created_at,
      updated_at: row.updated_at,
    };
  }

  function listSessions(): ChatSession[] {
    // Most recent first by creation time.
    return [...sessions.values()]
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .map(toSessionSummary);
  }

  function getSession(sessionId: string): ChatSessionDetail | undefined {
    const row = sessions.get(sessionId);
    if (!row) {
      return undefined;
    }
    return { session: toSessionSummary(row), messages: row.messages };
  }

  /**
   * Append one full turn (user message, tool result, assistant answer) and
   * return the synchronous turn response. The title derives from the first
   * user message, per the contract.
   */
  function sendMessage(sessionId: string, content: string): ChatTurnResponse | undefined {
    const row = sessions.get(sessionId);
    if (!row) {
      return undefined;
    }
    const timestamp = nowIso();
    const position = row.messages.length;
    const userMessage: ChatMessage = {
      message_id: newId(),
      session_id: sessionId,
      position: position + 1,
      role: 'user',
      content,
      tool_name: null,
      created_at: timestamp,
    };
    const toolMessage: ChatMessage = {
      message_id: newId(),
      session_id: sessionId,
      position: position + 2,
      role: 'tool',
      content:
        '{"result_id": "b3f0c9e2-41a7-4d58-8e6b-0f2a9c7d5e13", "table": "customers", "row_count": 4231, "truncated": true}',
      tool_name: 'fetch_customer_data',
      created_at: timestamp,
    };
    const assistantMessage: ChatMessage = {
      message_id: newId(),
      session_id: sessionId,
      position: position + 3,
      role: 'assistant',
      content: CHAT_ANSWER,
      tool_name: null,
      created_at: timestamp,
    };
    row.messages.push(userMessage, toolMessage, assistantMessage);
    row.updated_at = timestamp;
    row.title ??= content.slice(0, 80);
    return {
      session_id: sessionId,
      user_message_id: userMessage.message_id,
      assistant_message_id: assistantMessage.message_id,
      answer: CHAT_ANSWER,
      truncated: false,
      tool_events: [
        {
          tool_name: 'fetch_customer_data',
          arguments: { region: 'region-07', table: 'transactions' },
          status: 'ok',
          duration_ms: 214,
          error: null,
          result: {
            result_id: 'b3f0c9e2-41a7-4d58-8e6b-0f2a9c7d5e13',
            table: 'customers',
            row_count: 4231,
            truncated: true,
          },
        },
        {
          tool_name: 'predict_churn',
          arguments: { customer_ids: ['CUST-100234', 'CUST-100871'] },
          status: 'ok',
          duration_ms: 1837,
          error: null,
          result: { scored: 2, churned: 1 },
        },
      ],
      usage: {
        prompt_tokens: 3120,
        completion_tokens: 445,
        total_tokens: 3565,
        llm_calls: 3,
      },
      created_at: timestamp,
    };
  }

  return {
    reset,
    seedCompletedRun,
    seedSession,
    metricsSummary,
    createRun,
    listRuns,
    pollRun,
    createSession,
    listSessions,
    getSession,
    sendMessage,
  };
}

export type ApiStore = ReturnType<typeof createApiStore>;
