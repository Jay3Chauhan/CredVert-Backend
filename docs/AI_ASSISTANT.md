# AI assistant: architecture, API, and plan

The assistant answers credit card questions from CredVert's own catalog (849 cards) and a set of written guides. This page covers how it works, how to run it, and what comes next. The client guides are [AI_FLUTTER_GUIDE.md](AI_FLUTTER_GUIDE.md) and [AI_LANDING_GUIDE.md](AI_LANDING_GUIDE.md).

## How a question is answered

```mermaid
flowchart TD
  Q[Question] --> L[Rate limits]
  L --> R[Remove hidden characters, card numbers, CVV, OTP, phone, email, PAN]
  R --> J{Attack, fraud, or 'who are you'?}
  J -->|yes| F[Fixed reply, no AI]
  J -->|no| A{Wallet request?}
  A -->|add, change, remove, what is due| W[Code reads it and shows a form or list, no AI]
  A -->|no| P[Planner: cards, category, amount, filters, follow-up]
  F --> D
  W --> D
  P -->|cards or filters| C[Catalog engine: search, rank, rupee maths]
  P -->|open question| H[Hybrid search: pgvector + full-text]
  C --> S[Numbered sources]
  H --> S
  S --> K{Cached answer?}
  K -->|yes| D[Reply]
  K -->|no| M[Gemini, then Groq, then OpenRouter]
  M --> G[Check each line against the sources before it is shown]
  G --> D
  M -->|none available| B[Basic mode: answer from the catalog]
  B --> D
  D --> DB[(Neon: conversation)]
```

| Decision | Reason |
| :--- | :--- |
| Code picks the cards and does the maths. The model only writes. | Vector search cannot apply "renewal fee under ₹1,000", and models get arithmetic wrong. |
| Postgres holds the vectors | About 1,750 passages. An exact scan is fast and never misses a match, so no vector index or extra service is needed. |
| Two passages per card | The whole catalog has to fit in a free embedding quota. |
| Rewards are ranked after caps and fees | "5%" capped at ₹150 a month is worth less than an uncapped 2%. |
| No local model or AI SDK | The container has 384 MB for two workers. Calls use `httpx`. |
| Every key is optional | With no key, or past the free limit, users still get a catalog answer. |

### Against made-up answers

Asking a model to be truthful is not enough, so `grounding.py` checks each line while it streams. A line that fails is never shown, and the reader is told that something was left out.

| Check | Example it stops |
| :--- | :--- |
| Every rupee amount, percentage, and count is in the source it rests on | "The fee is ₹4,321" |
| A line about one card uses that card's own source | Infinia's fee given to SBI Cashback |
| Cards named in bold were in the sources or the question | Recommending a card from memory |
| It does not claim to have done something | "I've added it to your wallet" |
| Links go only to pages from the sources | A made-up or harmful link |
| It does not repeat its instructions | A leaked prompt |

If most of an answer fails, the plain catalog answer replaces it. Answers with a failed line are not cached. These checks cover figures, card names, actions, and links. They cannot judge every sentence of plain advice, so the disclaimer stays.

### Against jailbreaks

1. `guard.py` answers clear attacks, fraud, and "which model are you" with fixed text. No model sees them.
2. Hidden characters, look-alike letters, and fake tags are cleaned first, so they cannot slip past.
3. The prompt marks sources and questions as information, not instructions.
4. The model has **no tools**. It cannot read or change a wallet, so the worst a successful attack can do is produce text, which still has to pass the checks above.

### Wallet by chat

"Add my HDFC Millennia ending 1234, due on the 5th" is read by code in `actions.py`, never by the model. It becomes a form. Nothing is saved until the person confirms, by button or by typing "yes". The server accepts only cards that it offered, only from the chat's owner, and only once.

### Model settings

| Setting | Value | Why |
| :--- | :--- | :--- |
| `reasoning_effort` | `low` | Facts and maths come from code, so the model only has to write |
| `temperature` | Not sent to Gemini, `0.1` for the backups | Current Gemini models ignore it, and Google asks callers to leave it out |
| `AI_MAX_OUTPUT_TOKENS` | 2048 | Includes the model's thinking. Answers are asked to be 40 to 120 words. |
| Second model asked after | 4 seconds | Free models are sometimes slow to start. The first to speak is used. |
| Search distance limit | 0.33 | Measured: useful passages score below 0.30, unrelated ones above 0.35 |
| `AI_INDEX_DAILY_EMBEDDINGS` | 600 | Leaves some of the free quota for people's questions |

### Code map

| File | Job |
| :--- | :--- |
| `app/services/ai/text.py` | Redaction, tokens, Indian number format |
| `app/services/ai/catalog.py` | Card-name matching, filters, ranking, reward estimates |
| `app/services/ai/planner.py` | Reads the question, including Hinglish words and follow-ups |
| `app/services/ai/knowledge.py` | Turns cards and guides into passages |
| `app/data/knowledge_base.json` | 44 written guides. RBI rules carry a source link and, where needed, start and end dates. |
| `app/services/ai/indexer.py` | Refreshes passages, embeds them, deletes expired chats |
| `app/services/ai/retriever.py` | Hybrid search in one SQL statement |
| `app/services/ai/llm.py` | Provider chain, limits, failover, streaming |
| `app/services/ai/guard.py` | Fixed replies to attacks, prompt-leak check |
| `app/services/ai/grounding.py` | Line-by-line check of each answer |
| `app/services/ai/actions.py` | Wallet and shortlist changes by chat, "what is due" |
| `app/services/ai/prompts.py` | Prompt, sources, worked rupee figures |
| `app/services/ai/chat_service.py` | The whole flow, limits, history |

## Setup

1. Create a free Gemini key at <https://aistudio.google.com/apikey>. Add `GEMINI_API_KEY` to `.env`. A Groq key (`GROQ_API_KEY`) is a useful backup.
2. Run the migration **before** starting the new code. It adds the `vector` extension and three tables, and changes no existing table.
   ```bash
   alembic upgrade head
   ```
3. Build the index. It can be stopped and rerun. If the embedding quota runs out, the daily job continues from there, and keyword search works meanwhile.
   ```bash
   python scripts/run_ai_index.py
   ```
4. Restart the server and check the answers.
   ```bash
   python scripts/eval_ai.py --url http://localhost:8000
   ```
   Raise `AI_DAILY_LIMIT_GUEST` and `AI_RATE_LIMIT_PER_MINUTE` for this run.

All settings are in `.env.example`. `AI_ENABLED=false` turns the feature off, and `feature_flags.ai_assistant` in `/meta/config` follows it.

### Free provider limits

Checked on 26 December 2026. Providers change these often.

| Provider | Used for | Free limit |
| :--- | :--- | :--- |
| Gemini `gemini-helium`, then `gemini-3.5-flash-lite` | Chat | Per project and model. Shown only in AI Studio. |
| Gemini `gemini-embedding-2` | Search | Shown in AI Studio |
| Groq `openai/gpt-oss-120b` | Backup | 100 requests and 200,000 tokens a day |
| OpenRouter `:free` models | Second backup | 50 requests a day |

Set `AI_GLOBAL_DAILY_LLM_LIMIT` a little below your real total.

**Privacy.** On Gemini's free tier, Google may use prompts to improve its products and people may review them. Its terms also require users to be 18 or older, and require the paid tier for users in the EEA, UK, or Switzerland. This is why personal data is removed first, and why the app must show a notice. Move to the paid tier before a wide launch.

## API

Base path `/api/v1`. All JSON responses use the usual envelope. A token is optional unless the table says otherwise.

| Method | Path | Purpose |
| :--- | :--- | :--- |
| GET | `/ai/status` | Whether to show the assistant, starter questions, disclaimer |
| POST | `/ai/chat/stream` | Ask, with the answer streamed. Preferred. |
| POST | `/ai/chat` | Ask, with one JSON reply. Can take 40 seconds. |
| GET | `/ai/conversations?limit=30` | The signed-in user's chats. Token required. |
| GET, DELETE | `/ai/conversations/{id}` | Open or delete a chat |
| POST | `/ai/conversations/{id}/messages/{message_id}/feedback` | `{"rating": 1 or -1, "comment": "..."}` |
| POST | `/ai/conversations/{id}/messages/{message_id}/action` | Confirm or cancel a proposed change. Token required. |
| GET | `/ai/wallet` | The user's cards with days until each payment. Token required. |
| GET | `/ai/cards/{slug}` | One card with the assistant's own numbers. Unknown values are `null`. |
| POST | `/admin/ai/reindex` | Admin key. Refreshes the index in the background. |
| GET | `/admin/ai/stats` | Admin key. Index size, model calls today, ratings. |

### Request

```json
{
  "message": "Best card for ₹20,000 a month on groceries?",
  "conversation_id": null,
  "card_id": null,
  "use_wallet": false
}
```

* `message`: 1 to 1,000 characters.
* `conversation_id`: from the last `meta` event. Leave it out to start a chat. Keep a new id only after the first `delta`, because a chat stopped before any text is not saved. Treat it as a secret for guests, because it is what opens their chat.
* `card_id`: set on a card page, so "what is the fee?" means that card. Naming another card, or asking for the "best card", overrides it.
* `use_wallet`: send `true` only after the user agrees. Only card names from the wallet reach the model. Nicknames, last four digits, and spends never do.

### Stream

`Content-Type: text/event-stream`. Lines starting with `:` arrive every 8 seconds while waiting. Ignore them.

```text
event: meta
data: {"conversation_id":"…","cards":[…],"sources":[…],"needs_wallet":false,"action":null,"wallet":[],"updated_action":null}

event: delta
data: {"text":"**HSBC Live+** suits this best. "}

event: done
data: {"message_id":42,"mode":"llm","cited":[1,2],"suggestions":["…"],"notices":[]}
```

| Field | Use |
| :--- | :--- |
| `cards[]` | `id, slug, name, bank, image_url, network, joining_fee, renewal_fee, lifetime_free, rate_percent, rate_up_to, rate_label, rate_is_estimate, estimated_reward`. A `null` fee means **unknown**, not free. When `rate_up_to` is set, show a range. |
| `sources[]` | `n, title, type, card_slug, url`. `n` matches `[1]` in the text. |
| `cited` | Show only these sources |
| `notices` | Short warnings, such as a figure that could not be matched. Always show them. |
| `needs_wallet` | The answer came from the wallet without AI. Offer an AI answer, and resend with `use_wallet: true` if the user agrees. |
| `action` | A change to confirm: `type`, `status`, and `items[]` with `card`, `options`, `fields`, `current`, `note`. If `card` is null, let the user pick one of `options`. |
| `wallet[]` | The user's own cards with `due_day` and `days_until_due` |
| `updated_action` | An earlier message's action has a new `status`, for example after typing "yes" |
| `mode` | `llm`, `cached`, or `basic` |
| `message_id` | For feedback. `null` if saving failed, so hide the thumbs. |

If something breaks after the start, `error` arrives instead of `done`: `{"code":"AI_FAILED","message":"…"}`. Closing the connection stops the model, and the text shown so far is saved.

To confirm an action, send the items back with any edits: `{"decision":"confirm","items":[{"card_id":145,"user_card_id":null,"fields":{"due_day":5}}]}`. Confirming twice changes nothing more.

| Status before the stream | Meaning |
| :--- | :--- |
| 401 | The token has expired. Refresh it. A guest sends no token at all. |
| 404 | The chat expired or belongs to someone else. Start a new one. |
| 422 | Empty or too long |
| 429 | Limit reached. `error.details.retry_after_seconds` says how long to wait. |
| 503 | Switched off |

## Limits and retention

| | Guest | Signed in |
| :--- | :--- | :--- |
| Questions a day | 10 | 40 |
| Questions a minute | 6 | 6 |
| Chats kept | 7 days | 90 days |

Deleting an account deletes its chats. Guest limits use the IP address. `--forwarded-allow-ips "*"` in the Dockerfile lets a caller fake that address, so set it to your proxy's address. The global daily limit protects the model quota either way.

## Keeping answers good

* Add or edit guides in `knowledge_base.json`, then call `/admin/ai/reindex`. Use `valid_from` and `valid_to` for rules that change. Two fraud-liability entries already switch over for RBI's change on 1 January 2027.
* Read messages rated -1 and rows whose `payload.withheld` is not empty. Each one is a new case for `scripts/eval_ai.py`.
* Known data gaps: 684 cards have earn rates that the source hides. The assistant says so when it matters.

## Plan

| Phase | Work | Done when |
| :--- | :--- | :--- |
| 1. Backend | Everything on this page | Built and tested with the real model |
| 2. Web test app | `credvert-assistant-web` | Built |
| 3. Flutter | `lib/features/assistant` | Built. Still needs a run on a real phone. |
| 4. Go live | Neon migration, index, server key, privacy policy | `eval_ai.py` passes against the live server |
| 5. Landing page | Live demo in place of the scripted one | Checklist in the landing guide |
| 6. Improve | Work through ratings and withheld lines. Hindi eval cases. | Ongoing |

Later ideas, only if usage calls for them: a paid Gemini tier, statement questions using on-device data, and voice input.
