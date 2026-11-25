import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { useMetrics } from "../hooks/use-metrics";
import { sendChatMessage, type ChatResponse } from "../services/api";

function formatRate(value: number | null): string {
  return value === null ? "No data" : `${(value * 100).toFixed(1)}%`;
}

function formatNumber(value: number | null): string {
  return value === null ? "No data" : value.toFixed(2);
}

export default function Dashboard() {
  const { metricsQuery, scoringMutation } = useMetrics();
  const [chatSessionId, setChatSessionId] = useState<string | null>(null);
  const [chatInput, setChatInput] = useState("");
  const [chatMessages, setChatMessages] = useState<
    Array<{ role: "analyst" | "agent"; content: string }>
  >([]);
  const metrics = metricsQuery.data;
  const run = metrics?.run;
  const running = run?.status === "running" || scoringMutation.isPending;
  const chatMutation = useMutation({
    mutationFn: ({
      sessionId,
      message,
    }: {
      sessionId: string | null;
      message: string;
    }) => sendChatMessage(sessionId, message),
    onMutate: ({ message }) => {
      setChatMessages((current) => [
        ...current,
        { role: "analyst", content: message },
      ]);
    },
    onSuccess: (response: ChatResponse) => {
      setChatSessionId(response.session_id);
      setChatMessages((current) => [
        ...current,
        { role: "agent", content: response.answer },
      ]);
    },
  });

  function submitChat(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const message = chatInput.trim();
    if (!message || chatMutation.isPending) {
      return;
    }
    setChatInput("");
    chatMutation.mutate({ sessionId: chatSessionId, message });
  }

  function startNewChat() {
    setChatSessionId(null);
    setChatMessages([]);
    setChatInput("");
    chatMutation.reset();
  }

  return (
    <main className="dashboard">
      <header>
        <div>
          <p className="eyebrow">Telco revenue assurance</p>
          <h1>Revenue assurance metrics</h1>
        </div>
        <button
          type="button"
          onClick={() => scoringMutation.mutate()}
          disabled={running}
          aria-busy={running}
        >
          {running ? "Scoring…" : "Run scoring"}
        </button>
      </header>

      <section aria-live="polite" className="status">
        {metricsQuery.isPending ? <p>Loading metrics…</p> : null}
        {metricsQuery.isError ? <p role="alert">Failed to load metrics.</p> : null}
        {metrics?.empty ? <p>No scoring results yet.</p> : null}
        {run?.status === "running" ? <p>Scoring run in progress.</p> : null}
        {run?.status === "failed" ? (
          <p role="alert">Scoring failed: {run.error_message}</p>
        ) : null}
        {run?.status === "failed" && !metrics?.empty ? (
          <p>Showing the last complete scoring run.</p>
        ) : null}
        {scoringMutation.isError ? (
          <p role="alert">Failed to start scoring: {scoringMutation.error.message}</p>
        ) : null}
      </section>

      <section className="metrics">
        <article>
          <span>Overall churn rate</span>
          <strong>{formatRate(metrics?.overall.churn_rate ?? null)}</strong>
        </article>
        <article>
          <span>Fraud count</span>
          <strong>{metrics?.overall.fraud_count ?? 0}</strong>
        </article>
        <article>
          <span>Average QoE</span>
          <strong>{formatNumber(metrics?.overall.average_qoe ?? null)}</strong>
        </article>
        <article>
          <span>Worst region</span>
          <strong>
            {metrics?.worst_region
              ? `${metrics.worst_region.region} (${formatNumber(
                  metrics.worst_region.average_qoe,
                )})`
              : "No data"}
          </strong>
        </article>
      </section>

      <section>
        <h2>Regional quality of experience</h2>
        {metrics?.regions.length ? (
          <table>
            <thead>
              <tr>
                <th>Region</th>
                <th>Average QoE</th>
                <th>Customers</th>
              </tr>
            </thead>
            <tbody>
              {metrics.regions.map((region) => (
                <tr key={region.region}>
                  <td>{region.region}</td>
                  <td>{region.average_qoe.toFixed(2)}</td>
                  <td>{region.customer_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>No regional metrics available.</p>
        )}
      </section>

      <section className="chat">
        <div className="chat-header">
          <h2>Investigate results</h2>
          <button type="button" onClick={startNewChat} className="secondary">
            New chat
          </button>
        </div>
        <div role="log" aria-live="polite" className="chat-log">
          {chatMessages.length === 0 ? (
            <p>Ask why churn, fraud, or quality is concentrated in a segment.</p>
          ) : (
            chatMessages.map((message, index) => (
              <article key={`${message.role}-${index}`} className={message.role}>
                <span>{message.role === "analyst" ? "You" : "Agent"}</span>
                <p>{message.content}</p>
              </article>
            ))
          )}
          {chatMutation.isPending ? <p>Thinking…</p> : null}
          {chatMutation.isError ? (
            <p role="alert">Chat failed: {chatMutation.error.message}</p>
          ) : null}
        </div>
        <form onSubmit={submitChat}>
          <label htmlFor="chat-input">Analyst question</label>
          <textarea
            id="chat-input"
            rows={3}
            value={chatInput}
            onChange={(event) => setChatInput(event.target.value)}
            placeholder="Why is risk concentrated in the priority region?"
          />
          <button
            type="submit"
            disabled={chatMutation.isPending || !chatInput.trim()}
          >
            {chatMutation.isPending ? "Sending…" : "Send"}
          </button>
        </form>
      </section>
    </main>
  );
}
