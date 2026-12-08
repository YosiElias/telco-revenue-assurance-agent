import { act, fireEvent, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { delay, http, HttpResponse } from 'msw';

import { ChatView } from '@/components/chat/chat-view';
import { apiRouteTemplates } from '@/api/client';
import { apiStore } from '@/test/handlers';
import { server } from '@/test/setup';
import { renderWithQueryClient } from '@/test/render-with-query-client';

/**
 * Chat flows against the MSW contract mocks: session creation, the
 * synchronous send -> response round trip, a delayed (>=90s) response that
 * still completes inside the client budget, the truncated flag, and error
 * paths rendered from the contract's error envelope.
 */

const QUESTION = 'Why is the churn rate high in region-07?';

/** MSW pattern for the send-message route, derived from the contract template. */
const chatMessagesRoute = apiRouteTemplates.chatMessages.replace('{session_id}', ':session_id');

test('creates a session and renders the synchronous turn response', async () => {
  const user = userEvent.setup();
  renderWithQueryClient(<ChatView />);

  await user.click(await screen.findByRole('button', { name: /New chat/i }));

  const input = await screen.findByLabelText('Message');
  await user.type(input, QUESTION);
  await user.click(screen.getByRole('button', { name: /Send/i }));

  // The turn's answer, tool history, and usage all come back in one POST.
  expect(
    await screen.findByText(/fraud-flagged customers are also predicted to churn/i),
  ).toBeInTheDocument();
  expect(screen.getByText('Turn details')).toBeInTheDocument();
  expect(screen.getByText('predict_churn')).toBeInTheDocument();
  expect(screen.getByText(/3 LLM calls/i)).toBeInTheDocument();
  expect(screen.getByText(/3,565 tokens/i)).toBeInTheDocument();

  // The persisted transcript carries the user message and the tool result.
  const messages = screen.getByTestId('messages');
  expect(within(messages).getByText(QUESTION)).toBeInTheDocument();
  expect(within(messages).getByText('fetch_customer_data')).toBeInTheDocument();

  // The session title derives server-side from the first user message.
  expect(within(screen.getByTestId('sessions')).getAllByText(QUESTION).length).toBeGreaterThan(0);

  // A turn that completed fully is not flagged truncated (the tool-result
  // JSON in the transcript is unrelated to the turn-level flag).
  expect(
    screen.queryByText(/Truncated at the turn deadline — the answer is partial/i),
  ).not.toBeInTheDocument();
});

test('completes a delayed (>=90s) response inside the client abort budget', async () => {
  const DELAYED_RESPONSE_MS = 90_500;
  const seeded = apiStore.seedSession();
  server.use(
    http.post(chatMessagesRoute, async () => {
      await delay(DELAYED_RESPONSE_MS);
      return HttpResponse.json(apiStore.sendMessage(seeded.session_id, QUESTION));
    }),
  );

  // Fake timers advance the mocked 90.5s delay (and only that clock) while
  // the real 300s client abort timeout stays armed: the turn must complete,
  // not abort. fireEvent keeps the interaction itself timer-free.
  vi.useFakeTimers();
  try {
    renderWithQueryClient(<ChatView />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    fireEvent.change(screen.getByLabelText('Message'), { target: { value: QUESTION } });
    fireEvent.click(screen.getByRole('button', { name: /Send/i }));
    expect(screen.getByText(/Working on it/i)).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(DELAYED_RESPONSE_MS + 5_000);
    });

    expect(
      screen.getByText(/fraud-flagged customers are also predicted to churn/i),
    ).toBeInTheDocument();
    expect(screen.getByText('Turn details')).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test('renders the truncated flag on a turn that hit the server-side deadline', async () => {
  const seeded = apiStore.seedSession();
  server.use(
    http.post(chatMessagesRoute, () => {
      const turn = apiStore.sendMessage(seeded.session_id, QUESTION);
      return HttpResponse.json({ ...turn, truncated: true });
    }),
  );

  const user = userEvent.setup();
  renderWithQueryClient(<ChatView />);
  const input = await screen.findByLabelText('Message');
  await user.type(input, QUESTION);
  await user.click(screen.getByRole('button', { name: /Send/i }));

  expect(
    await screen.findByText(/Truncated at the turn deadline — the answer is partial/i),
  ).toBeInTheDocument();
});

test('renders a 400 validation error and restores the draft', async () => {
  apiStore.seedSession();
  server.use(
    http.post(chatMessagesRoute, () =>
      HttpResponse.json(
        {
          code: 'VALIDATION_ERROR',
          message: 'Request validation failed',
          details: [{ field: 'content', message: 'String should have at most 8000 characters' }],
        },
        { status: 400 },
      ),
    ),
  );

  const user = userEvent.setup();
  renderWithQueryClient(<ChatView />);
  const input = await screen.findByLabelText('Message');
  await user.type(input, QUESTION);
  await user.click(screen.getByRole('button', { name: /Send/i }));

  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('The request failed.');
  expect(alert).toHaveTextContent('Request validation failed');
  // The analyst does not lose their text on a failed send.
  expect(screen.getByLabelText('Message')).toHaveValue(QUESTION);
});

test('renders a 503 send failure as retryable and restores the draft', async () => {
  apiStore.seedSession();
  server.use(
    http.post(chatMessagesRoute, () =>
      HttpResponse.json(
        { code: 'UPSTREAM_UNAVAILABLE', message: 'OGX unavailable', details: null },
        { status: 503 },
      ),
    ),
  );

  const user = userEvent.setup();
  renderWithQueryClient(<ChatView />);
  const input = await screen.findByLabelText('Message');
  await user.type(input, QUESTION);
  await user.click(screen.getByRole('button', { name: /Send/i }));

  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('The service is temporarily unavailable.');
  expect(alert).toHaveTextContent('OGX unavailable');
  expect(screen.getByLabelText('Message')).toHaveValue(QUESTION);
});
