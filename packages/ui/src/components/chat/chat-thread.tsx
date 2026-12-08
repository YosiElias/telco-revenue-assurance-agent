import { Loader2, Send, Wrench } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { FormEvent } from 'react';

import type { ChatTurnResponse } from '@/services/chat';
import { ErrorBanner } from '@/components/error-banner';
import { TurnDetails } from '@/components/chat/turn-details';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { useChatSession, useSendChatMessage } from '@/hooks/use-chat';
import { readRuntimeConfig } from '@/lib/runtime-config';
import { cn } from '@/lib/utils';

/**
 * One chat session: the persisted transcript in append order, the
 * synchronous send box, and the latest turn's details. A send is one REST
 * POST that resolves with the complete turn — the assistant is not streamed,
 * so the wait can be long; the UI says so instead of pretending otherwise.
 */
export function ChatThread({ sessionId }: { sessionId: string }) {
  const sessionQuery = useChatSession(sessionId);
  const sendMessage = useSendChatMessage(sessionId);
  const { chatMaxLength } = useMemo(() => readRuntimeConfig(), []);
  const [draft, setDraft] = useState('');
  const [pendingContent, setPendingContent] = useState<string | null>(null);
  const [lastTurn, setLastTurn] = useState<ChatTurnResponse | null>(null);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const content = draft.trim();
    if (content === '' || sendMessage.isPending) {
      return;
    }
    setDraft('');
    setPendingContent(content);
    setLastTurn(null);
    sendMessage.mutate(content, {
      onSuccess: (response) => {
        setPendingContent(null);
        setLastTurn(response);
      },
      onError: () => {
        // Give the analyst their text back; the error banner explains the rest.
        setPendingContent(null);
        setDraft(content);
      },
    });
  }

  return (
    <div className="flex min-h-0 flex-col gap-4">
      {sessionQuery.isError && (
        <ErrorBanner error={sessionQuery.error} onRetry={() => void sessionQuery.refetch()} />
      )}
      <ol aria-label="Conversation" className="flex flex-col gap-3" data-testid="messages">
        {sessionQuery.data?.messages.map((message) =>
          message.role === 'tool' ? (
            <li
              key={message.message_id}
              className="flex items-start gap-2 rounded-md border border-border bg-background px-3 py-2 text-xs text-muted-foreground"
            >
              <Wrench aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
              <span className="font-mono">{message.tool_name ?? 'tool'}</span>
              <span className="min-w-0 break-all line-clamp-3">{message.content}</span>
            </li>
          ) : (
            <li
              key={message.message_id}
              className={cn(
                'max-w-[85%] rounded-lg px-4 py-2.5 text-sm whitespace-pre-wrap',
                message.role === 'user'
                  ? 'self-end bg-accent text-accent-foreground'
                  : 'self-start border border-border bg-surface',
              )}
            >
              {message.content}
            </li>
          ),
        )}
        {pendingContent !== null && (
          <li className="self-end max-w-[85%] rounded-lg bg-accent px-4 py-2.5 text-sm text-accent-foreground whitespace-pre-wrap">
            {pendingContent}
          </li>
        )}
        {sendMessage.isPending && (
          <li className="flex items-center gap-2 self-start text-sm text-muted-foreground">
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            Working on it — a full agent turn can take a few minutes.
          </li>
        )}
      </ol>
      {sendMessage.isError && <ErrorBanner error={sendMessage.error} />}
      {lastTurn && <TurnDetails turn={lastTurn} />}
      <form onSubmit={handleSubmit} className="flex flex-col gap-2">
        <label htmlFor="chat-input" className="text-sm font-medium">
          Message
        </label>
        <Textarea
          id="chat-input"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          maxLength={chatMaxLength}
          placeholder="Ask about churn, fraud, or QoE in your customer base…"
          rows={3}
          className="resize-y"
        />
        <div className="flex items-center justify-between">
          <span aria-live="polite" className="text-xs text-muted-foreground">
            {draft.length} / {chatMaxLength} characters
          </span>
          <Button type="submit" disabled={draft.trim() === '' || sendMessage.isPending}>
            <Send aria-hidden="true" />
            Send
          </Button>
        </div>
      </form>
    </div>
  );
}
