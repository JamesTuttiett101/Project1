# YeYo × Gemini: a concierge, not a chatbot

A working demo for an early sales meeting with **YeYo**, a fictional online-only clothing label in the considered, premium mould: one permanent collection, no seasons, no sales, every piece traceable to its mill and repaired free for life. YeYo runs early chatbots, keeps its data in BigQuery and won't commit on slides. This kit gives each decision maker something they can watch working, and shows where e-commerce goes next: other people's agents buying from YeYo.

| Stakeholder | What they see |
|---|---|
| **Head of Engineering** | A Gemini agent choosing from 14 tools at run time, real tool calls into BigQuery, house rules in code it can't talk its way past, Model Armor on the way in and out, and a trace with every call and its latency |
| **Chief Data Officer** | Retrieval inside BigQuery (no copy of the data elsewhere); a new product launched and found in seconds; and what the data says across all members: unmet demand, fit-driven returns, and the value of each channel |
| **VP Marketing & Digital** | Talk, type or show: a voice note and photos of an outfit go to Gemini together, and the reply explains why a piece works, adds one pairing, and buys only after an on-screen approval. Fit advice that stops returns before they happen, impact receipts, a considered upsell learned from what members buy together, See it styled (Nano Banana Pro puts the recommended piece with the shopper's own photo), and a campaign from one product record: Nano Banana 2, Nano Banana Pro, Veo |
| **Everyone (finale)** | A client's personal agent (the role Gemini Spark, Muse, dots or Instinct play) shopping YeYo over the A2A protocol and a UCP-style checkout, with the member approving on her phone |

## The pages (on jamestuttiett.uk/google-yeyo/)

- **`shop/`** the YeYo storefront with the concierge in a side panel, voice notes and photos, See it styled, and **Under the hood**: agent trace, BigQuery live, What the data says, Stylists, Campaign, Setup.
- **`agents/`** the agent-to-agent finale: Amelia's phone, the exchanges between the agents, and what YeYo's stylists see.

Both talk to one Cloud Run service you deploy into your own Google Cloud project. Every call needs your passcode.

## What's in the folder

```
google-yeyo/
├── data/catalogue.json        28 pieces, traceability and impact figures, demo members (all fictional)
├── setup/build_data.py        builds catalogue, stock by size, members, orders, returns with reasons,
│                              wishlists and a concierge log in BigQuery
├── setup/setup.sh             one-off setup: APIs, data, embeddings, Model Armor, settings
├── sql/                       embeddings, the live product launch, a search check
├── agent/yeyo_agent/          the concierge (agent.py), its tools (tools.py), guardrails (guardrails.py)
├── server/                    FastAPI service for Cloud Run: chat, A2A, UCP-style checkout,
│                              personal agent, insights, See it styled, media
├── deploy/deploy.sh           one-command deploy to Cloud Run in London
├── shop/ agents/              the two pages
├── media/campaign.py          the campaign pipeline from the command line
└── docs/run-of-show.md        the 30-minute meeting, step by step
```

## Run it (about 30 minutes the first time)

1. **A Google Cloud project with billing**, on a personal account (not an employer's). New accounts usually get free trial credit.
2. **In Cloud Shell:**

```bash
gcloud config set project YOUR_PROJECT_ID
git clone --depth 1 --filter=blob:none --sparse https://github.com/JamesTuttiett101/Project1
cd Project1 && git sparse-checkout set google-yeyo && cd google-yeyo
bash setup/setup.sh            # about 10 minutes
bash deploy/deploy.sh          # asks for a passcode; about 5 minutes; prints the service URL
```

3. **Open `jamestuttiett.uk/google-yeyo/shop/`**, paste the service URL and passcode.
4. **First time only:** Under the hood › Setup › **Create product images** (Nano Banana 2 makes one shot per piece from its catalogue record, about 3 minutes, stored in Cloud Storage).

On the day, keep it warm: `gcloud run services update yeyo-agent --region europe-west2 --min-instances 1`, and set it back to 0 afterwards.

## How the agent-to-agent part works

- YeYo publishes a discovery manifest at `/.well-known/ucp` and an A2A agent card at `/a2a/concierge/.well-known/agent-card.json` (both public).
- The personal agent reads them, then talks to **YeYo's concierge for agents** over A2A (`SendStreamingMessage`), using the Agent Development Kit's A2A support. That concierge has a narrower set of tools: catalogue, stock, fit, pairing and holds for an identified member. No orders, no personal data.
- It opens a checkout session (`POST /ucp/checkout-sessions`). YeYo returns `requires_buyer_consent`.
- The member approves on her phone. That issues a signed, one-time mandate for that exact basket, which the agent presents to complete the order (`/complete`). Altered or missing mandates are refused.
- **Be precise about what this is:** a working demonstration of the UCP and AP2 pattern, not a certified implementation. A2A is the real protocol. Both agents run in one service for the demo; in life they belong to different companies.

## Models

| Purpose | Model | Location |
|---|---|---|
| Concierge, personal agent, look reading, insight summary | `gemini-3-flash-preview` | global |
| Product shots and campaign image | `gemini-3.1-flash-image` (Nano Banana 2) | global |
| Multi-turn image editing | `gemini-3-pro-image` (Nano Banana Pro) | global |
| Campaign film | `veo-3.1-fast-generate-001` | us-central1 |
| Embeddings | `text-embedding-005` via a BigQuery remote model | US |

Change any of them in `agent/yeyo_agent/.env` and redeploy.

## If something breaks

- **Embeddings fail on permissions:** the connection's service account needs a minute after the grant. Re-run `bash setup/setup.sh`.
- **A model ID isn't found:** check Model Garden for the current ID, set it in `.env`, redeploy.
- **Model Armor errors:** leave `MODEL_ARMOR_TEMPLATE` empty and the house rules still apply.
- **The page says "Not connected":** check the URL has no trailing path, and the passcode. `curl SERVICE_URL/healthz` should return `{"ok":true}`.
- **Anything else:** the service returns the real error to the page; read it in the chat or the trace.

Built by James Tuttiett. YeYo, its products, members and figures are fictional and illustrative.
