# Vera Financial: governed AI for a retail bank (demo)

A working demo for a fictional European retail bank and wealth manager. Everything in it is synthetic.

**What it shows**

| Screen | Who | What's real |
|---|---|---|
| Branch · Sarah | Branch colleague in Harrogate | An agent built with Google's Agent Development Kit on Gemini, grounded in BigQuery (EU). It finds the customer, shows the data signals, suggests one conversation (guidance, not advice) and books an advisor only with the customer's consent |
| Advisor · Daniel | Wealth advisor | Meeting brief and options from BigQuery, and a suitability note saved as a draft until the advisor edits and approves it |
| App and contact centre | Marketing, Jordan (customer), Priya (contact centre) | Campaign studio: Gemini writes the offer copy, Nano Banana 2 makes the image, code adds the key facts from the product table and checks the claims, and the banner reaches the app only after Compliance approves. The app agent checks the loyalty offer and books a callback; Agent Assist briefs Priya from the conversation |
| Governance · Helen | Head of Model Risk | Agent inventory across Gemini and Claude, approval of a citizen-built helper, Model Armor events, the compliance log and data residency |
| Value tracker | CDO | Referrals, pipeline value, conversion and new money, live from BigQuery |

**Guardrails, enforced in code before any tool runs:** colleagues see only their own branch's customers; a customer with a vulnerability marker gets no product conversation and is routed to the support team; advisor meetings need the customer's consent. Model Armor screens every message in and every answer out. Every suggestion, booking and block is written to the compliance log.

**Run it** (Cloud Shell, in a project with billing):

```
gcloud config set project YOUR_PROJECT_ID
git clone --depth 1 --filter=blob:none --sparse https://github.com/JamesTuttiett101/Project1
cd Project1 && git sparse-checkout set google-vera && cd google-vera
bash setup/setup.sh      # synthetic bank in BigQuery (EU) and a Model Armor template
bash deploy/deploy.sh    # Cloud Run in London; prints the service URL
```

Then open `jamestuttiett.uk/google-vera/`, press Setup, paste the URL and passcode, press Connect, then Create persona images (Nano Banana 2) and Reset demo.

**Honest seams:** the governance screen reads the same facts as Agent Registry and Agent Observability but is this demo's own page; the colleague agents would be published into the Gemini Enterprise app in production; the demo calls Gemini through the global endpoint, and production would pin an EU endpoint. Persona and campaign images are AI-generated with Nano Banana 2, carry Google's SynthID watermark and are labelled on screen.
