import { MessageSquarePlus } from 'lucide-react';
import { useState } from 'react';

import { ChatThread } from '@/components/chat/chat-thread';
import { ErrorBanner } from '@/components/error-banner';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { useChatSessions, useCreateChatSession } from '@/hooks/use-chat';
import { formatTimestamp } from '@/lib/format';
import { cn } from '@/lib/utils';

/**
 * The chat surface: the session list (most recent first) beside the selected
 * session's thread. Sessions and messages are ordinary REST resources under
 * /api/v1 — there is no streaming transport anywhere.
 */
export function ChatView() {
  const sessionsQuery = useChatSessions();
  const createSession = useCreateChatSession();
  // The explicitly chosen session, if any; until then the most recent session
  // is the derived default (sessions arrive most recent first).
  const [chosenSessionId, setChosenSessionId] = useState<string | null>(null);
  const sessions = sessionsQuery.data ?? [];
  const selectedSessionId = chosenSessionId ?? sessions[0]?.session_id ?? null;

  return (
    <div className="grid gap-6 lg:grid-cols-4">
      <aside aria-label="Chat sessions" className="flex flex-col gap-3 lg:col-span-1">
        <Button
          onClick={() =>
            createSession.mutate(undefined, {
              onSuccess: (session) => setChosenSessionId(session.session_id),
            })
          }
          disabled={createSession.isPending}
        >
          <MessageSquarePlus aria-hidden="true" />
          New chat
        </Button>
        {createSession.isError && <ErrorBanner error={createSession.error} />}
        {sessionsQuery.isError && (
          <ErrorBanner error={sessionsQuery.error} onRetry={() => void sessionsQuery.refetch()} />
        )}
        {sessionsQuery.isPending && (
          <p className="text-sm text-muted-foreground">Loading sessions…</p>
        )}
        <ul className="flex flex-col gap-1" data-testid="sessions">
          {sessionsQuery.data?.map((session) => (
            <li key={session.session_id}>
              <button
                type="button"
                onClick={() => setChosenSessionId(session.session_id)}
                aria-current={session.session_id === selectedSessionId}
                className={cn(
                  'w-full rounded-md border px-3 py-2 text-left text-sm transition-colors',
                  session.session_id === selectedSessionId
                    ? 'border-accent bg-accent/10 font-medium'
                    : 'border-border bg-surface hover:bg-background',
                )}
              >
                <span className="block truncate">{session.title ?? 'New conversation'}</span>
                <span className="block text-xs text-muted-foreground">
                  {formatTimestamp(session.updated_at)}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </aside>
      <section aria-label="Conversation" className="min-w-0 lg:col-span-3">
        {selectedSessionId === null ? (
          <Card>
            <CardContent className="p-6 text-sm text-muted-foreground">
              No conversation selected. Start a new chat to ask about churn, fraud, or QoE.
            </CardContent>
          </Card>
        ) : (
          <ChatThread sessionId={selectedSessionId} />
        )}
      </section>
    </div>
  );
}
