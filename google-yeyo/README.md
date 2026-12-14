# YeYo × Gemini: agent demo kit

A working demo for an early sales meeting with **YeYo**, a fictional fast-growing online retailer. YeYo runs two early chatbots (one for HR, one for customers), keeps its data in BigQuery, and won't commit on slides alone. This kit gives each of its three decision makers something they can watch working:

| Stakeholder | What they need to see | What this kit shows |
|---|---|---|
| Head of Engineering | Agents that reason rather than follow hard-coded flows, real tool calls, enterprise guardrails, low latency | An ADK agent choosing between five tools at run time. Model Armor blocks prompt injection, and policy checks the model can't talk its way past. The ADK trace view shows every call and its latency |
| Chief Data Officer | Grounding in the BigQuery warehouse, with context that updates in real time | Vector search runs inside BigQuery. A new product is inserted and embedded live, and the agent finds it straight away. Stock changes show in the next answer |
| VP Marketing & Digital Experience | Faster campaign production and measurable revenue | Nano Banana 2 creates a campaign image from the product's own data, Nano Banana Pro edits it over several turns, and Veo turns it into a product video |

## What's in the folder

```
google-yeyo/
├── setup/setup.sh            one-off setup: APIs, dataset, embeddings, Model Armor, .env
├── sql/
│   ├── 01_build_yeyo.sql     YeYo warehouse built from bigquery-public-data.thelook_ecommerce
│   ├── 02_embeddings.sql     BigQuery remote model + product embeddings
│   ├── 03_live_update.sql    the live moment: new product, live embedding, sell-out
│   └── 04_check_search.sql   the semantic search the agent runs, for the console
├── agent/
│   ├── requirements.txt
│   └── yeyo_agent/
│       ├── agent.py          the agent (Gemini 3 Flash, five tools, four callbacks)
│       ├── tools.py          BigQuery tools: search, stock, orders, returns, discounts
│       └── guardrails.py     Model Armor in and out, plus policy checks before tools run
├── media/campaign.py         Nano Banana 2 → Nano Banana Pro (multi-turn) → Veo
├── server/                   FastAPI service for Cloud Run (chat, trace, BigQuery steps, media)
├── deploy/deploy.sh          one-command deploy to Cloud Run, London
├── live/index.html           the live demo page on the website
└── docs/run-of-show.md       the demo, step by step, with the exact prompts
```

## Architecture

```
Customer ──► ADK agent (Gemini 3 Flash, global)
               │  before_model: Model Armor screens the prompt
               │  before_tool:  policy (own orders only, discount cap)
               │  after_model:  Model Armor screens the answer
               ▼
             Tools ──► BigQuery (US): VECTOR_SEARCH + ML.GENERATE_EMBEDDING,
                                       products, stock, orders, returns, discounts
Marketing ──► Nano Banana 2 / Nano Banana Pro (global) ──► Veo 3.1 (us-central1)
```

The agent can be deployed unchanged to Agent Runtime in Gemini Enterprise Agent Platform, then registered in Gemini Enterprise so YeYo staff can use it next to the HR agent and their Microsoft 365 data.

## Run it (about 20 minutes the first time)

**1. A Google Cloud project with billing.** Create one at console.cloud.google.com. New accounts usually get free trial credit, which comfortably covers this demo. Use a personal account, not an employer's.

**2. Open Cloud Shell** (the terminal icon at the top of the console). Everything below runs there, and Cloud Shell is already signed in.

```bash
gcloud config set project YOUR_PROJECT_ID
git clone --depth 1 --filter=blob:none --sparse https://github.com/JamesTuttiett101/Project1
cd Project1 && git sparse-checkout set google-yeyo && cd google-yeyo
bash setup/setup.sh
```

The setup prints a demo customer ID, one of their delivered orders and another customer's order. Note all three for the run of show.

**3. Start the agent with its developer UI**

```bash
cd agent
pip install -r requirements.txt
adk web --port 8080
```

In Cloud Shell, click **Web preview → Preview on port 8080**. Pick `yeyo_agent`. The **Trace** and **Events** tabs show every tool call, its arguments and its latency. That's the Head of Engineering moment.

**4. Campaign media** (second Cloud Shell tab)

```bash
cd ~/Project1/google-yeyo
set -a; source agent/yeyo_agent/.env; set +a
python media/campaign.py --step image --product-id 900001   # after running 03_live_update.sql
python media/campaign.py --step edit
python media/campaign.py --step video
```

Outputs land in `media/out/`. Use **Cloud Shell Editor** to open them, or download them.

**5. BigQuery console.** Open `sql/rendered/03_live_update.sql`, which setup.sh created with your project ID filled in, and keep it ready to run block by block.

## Live on the website (Cloud Run + the live page)

After setup, one more command deploys the agent as a small web service in London and connects it to the page at **jamestuttiett.uk/google-yeyo/live/**:

```bash
bash deploy/deploy.sh          # asks for a passcode, takes 3 to 5 minutes, prints the service URL
```

Open the live page, press **Connection**, paste the URL and passcode (and, optionally, the two order numbers setup printed), and you have:

- **the YeYo customer chat**, with suggested prompts from the run of show, guardrail tests marked in red
- **Agent trace**: every tool call, its arguments, the BigQuery result, policy and Model Armor blocks, and timings
- **BigQuery**: launch the Aurora jacket, sell it out, restock or reset, with the exact SQL shown and the returns the agent has written
- **Campaign**: Nano Banana 2, two Nano Banana Pro edits and the Veo video, in the page

The service runs as `server/main.py` (FastAPI around the same ADK agent), with its own service account, one instance at most, a passcode on every call and a rate limit. On the day, run `gcloud run services update yeyo-agent --region europe-west2 --min-instances 1` so the first answer is instant, and set it back to 0 afterwards.

## Models used

| Purpose | Model ID | Location |
|---|---|---|
| Agent reasoning and tool calling | `gemini-3-flash-preview` | global |
| Campaign image | `gemini-3.1-flash-image` (Nano Banana 2) | global |
| Multi-turn image editing | `gemini-3-pro-image` (Nano Banana Pro) | global |
| Product video | `veo-3.1-fast-generate-001` (or `veo-3.1-generate-001`) | us-central1 |
| Embeddings | `text-embedding-005` through a BigQuery remote model | US |

Each one can be changed in `agent/yeyo_agent/.env` or with environment variables, without touching code.

## If something breaks

- **Embedding step fails with a permissions error.** The connection's service account needs a minute after the grant. Re-run `bash setup/setup.sh`, which is safe to repeat.
- **The model ID isn't found.** Check Model Garden for the current ID and set `YEYO_MODEL`, `YEYO_IMAGE_MODEL` or `YEYO_VIDEO_MODEL`.
- **Model Armor errors.** Leave `MODEL_ARMOR_TEMPLATE` empty in `.env` and the agent runs with the policy guardrails only.
- **Veo is slow.** Start it with `--step video --no-wait` at the beginning of the meeting and collect it later with `--step fetch --operation …`.

Built by James Tuttiett. Data: Google's public `thelook_ecommerce` dataset (synthetic).
