import { CheckCircle2, TriangleAlert, XCircle } from 'lucide-react';

import type { ChatTurnResponse } from '@/services/chat';
import { Badge } from '@/components/ui/badge';

/**
 * Metadata of the latest completed agent turn: the executed tool events, the
 * token usage, and the contract's truncated flag (a graceful partial answer
 * at the server-side turn deadline — never an error).
 */
export function TurnDetails({ turn }: { turn: ChatTurnResponse }) {
  return (
    <div className="flex flex-col gap-3 rounded-md border border-border bg-background p-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          Turn details
        </h4>
        {turn.truncated && (
          <Badge variant="warning">
            <TriangleAlert aria-hidden="true" className="size-3" />
            Truncated at the turn deadline — the answer is partial
          </Badge>
        )}
      </div>
      {turn.tool_events.length > 0 && (
        <ul className="flex flex-col gap-1.5">
          {turn.tool_events.map((event, index) => (
            <li key={index} className="flex items-center gap-2 text-muted-foreground">
              {event.status === 'ok' ? (
                <CheckCircle2 aria-hidden="true" className="size-3.5 text-success-foreground" />
              ) : (
                <XCircle aria-hidden="true" className="size-3.5 text-destructive-foreground" />
              )}
              <span className="font-mono text-xs">{event.tool_name}</span>
              <span>{event.duration_ms} ms</span>
              {event.error && (
                <span className="text-destructive-foreground" role="alert">
                  {event.error}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-muted-foreground">
        {turn.usage.llm_calls} LLM {turn.usage.llm_calls === 1 ? 'call' : 'calls'} ·{' '}
        {turn.usage.total_tokens.toLocaleString('en-US')} tokens (
        {turn.usage.prompt_tokens.toLocaleString('en-US')} prompt /{' '}
        {turn.usage.completion_tokens.toLocaleString('en-US')} completion)
      </p>
    </div>
  );
}
