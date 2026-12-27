# AI assistant on the landing page

The API is described in [AI_ASSISTANT.md](AI_ASSISTANT.md#api). The goal is to replace the scripted demo in `src/components/AICopilot.tsx` with the real assistant.

## Fix first: claims that are not true

The current component is a script with fixed answers, but it presents itself as live.

| On the page now | Problem |
| :--- | :--- |
| "Powered by Anthropic Claude 3.5 Sonnet" | The backend uses Gemini, with Groq as backup |
| "Copilot online", "240ms Inference" | Nothing is called and nothing is measured |
| "DPDP 2023 Tokenized (0 PII to Cloud)" | Questions do go to an AI provider, after personal details are removed |
| Infinia: "Zero Forex Markup" | Our catalog lists 2% plus GST |
| IDFC FIRST Wealth: 1.5% markup | Our catalog lists 0% |

Suggested copy: "Ask about any Indian credit card. Answers come from CredVert's card data and show their sources."

If the live version is not ready, label the component "Example answers" and remove these claims now.

## Files

```text
src/lib/assistant.ts                 new: API client
src/components/AICopilot.tsx         replace the scenarios with a live chat
.env.local                           NEXT_PUBLIC_API_URL=https://credit.jaychauhan.tech/api/v1
```

Call the API from the browser, not from a Next.js route. Guest limits are counted per IP address, and a route on Vercel would make every visitor share one.

## `src/lib/assistant.ts`

```ts
const API = process.env.NEXT_PUBLIC_API_URL ?? 'https://credit.jaychauhan.tech/api/v1';

export interface ChatCard {
  id: number;
  slug: string;
  name: string;
  bank: string;
  image_url: string | null;
  joining_fee: number | null; // null means unknown, not free
  renewal_fee: number | null;
  lifetime_free: boolean;
  rate_percent: number | null;
  rate_label: string | null;
  estimated_reward: number | null;
}

export interface ChatSource {
  n: number;
  title: string;
  type: 'card' | 'guide';
  card_slug: string | null;
  url: string | null;
}

export type ChatEvent =
  | {
      name: 'meta';
      data: {
        conversation_id: string;
        cards: ChatCard[];
        sources: ChatSource[];
        needs_wallet: boolean;
      };
    }
  | { name: 'delta'; data: { text: string } }
  | {
      name: 'done';
      data: {
        message_id: number | null;
        mode: 'llm' | 'cached' | 'basic';
        cited: number[];
        suggestions: string[];
        notices: string[];
      };
    }
  | { name: 'error'; data: { code: string; message: string } };

/** Streams one answer. Abort the signal to stop it. Throws an Error with a readable message. */
export async function* ask(
  message: string,
  conversationId: string | null,
  signal?: AbortSignal,
): AsyncGenerator<ChatEvent> {
  const response = await fetch(`${API}/ai/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, conversation_id: conversationId }),
    signal,
  });
  if (!response.ok || !response.body) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.message ?? 'The assistant is not available right now.');
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += value;
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() ?? '';
      for (const block of blocks) {
        const name = block.match(/^event: (.*)$/m)?.[1];
        const data = block.match(/^data: (.*)$/m)?.[1];
        if (name && data) yield { name, data: JSON.parse(data) } as ChatEvent;
      }
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}
```

## Component

* Keep the current card design. Replace the scenario tabs with starter questions from `GET /ai/status`.
* A working version of all this is in `../credvert-assistant-web`. Its `useChat.ts` and components can be copied over.
* State: `messages`, `conversationId`, `isAnswering`, `error`, and an `AbortController` in a ref. Store `conversationId` on the first `delta`, not on `meta`. Abort it on unmount and on Stop.
* Render answers with `react-markdown`. Do not use `dangerouslySetInnerHTML`, because the text comes from a model.
* Under each answer show `notices`, card tiles, and only the sources listed in `cited`.
* Hide the section if `/ai/status` fails or returns `enabled: false`.
* Guests get 10 questions a day. On 429, show the server's message and the app download button.
* Keep the chat in memory only. Do not put `conversation_id` in the URL or in analytics.
* Mark the answer area `aria-live="polite"` and `aria-busy` while streaming. Respect reduced motion.

Show this near the input, with a link to the privacy policy:

> AI answers can be wrong. Check with your bank. For adults only. Do not enter card numbers, OTPs, or passwords. Questions are sent to an AI provider, which may review them.

## FAQ and privacy pages

* Add "How does the assistant work?" to `src/lib/faq-data.ts`. It also feeds the FAQ structured data.
* The forex FAQ calls IDFC FIRST Wealth a low-markup card. That fits the catalog's 0%.
* Add chat text, the AI provider, and the retention times (7 days for guests, 90 days for accounts) to the privacy page.

## Backend setting

Production should list the site in `CORS_ORIGINS` instead of `*`, for example `["https://credvert.tech","https://www.credvert.tech"]`. The mobile app does not need an entry.

## Done when

- [ ] A question streams a real answer with sources
- [ ] Stop works, and leaving the page ends the request
- [ ] The untrue claims are gone
- [ ] 429 and offline show a clear message
- [ ] Keyboard and screen reader work, in light and dark themes
