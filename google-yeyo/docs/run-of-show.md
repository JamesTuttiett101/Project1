# Run of show: the YeYo meeting (30 minutes)

| Minutes | What | Screen |
|---|---|---|
| 0 to 3 | Agree YeYo's problems, one line per stakeholder | the storefront, concierge closed |
| 3 to 7 | Moment 1: Marketing and Digital Experience | storefront + concierge |
| 7 to 11 | Moment 2: Chief Data Officer | Under the hood › BigQuery live, What the data says |
| 11 to 15 | Moment 3: Head of Engineering | Under the hood › Agent trace |
| 15 to 18 | Finale: agent-to-agent commerce | `agents/` |
| 18 to 21 | Why Google, security and guardrails | talk, no slides |
| 21 to 23 | Next steps | talk |
| 23 to 30 | Questions | |

**Before the meeting:** service warm (`--min-instances 1`), both pages open and connected, Under the hood › BigQuery live › **Reset**, Under the hood › Setup › **New conversation**, and Campaign › **Campaign image** then **Video** started 10 minutes before so the film is ready. Each moment is also recorded as a backup clip.

---

## Moment 1: Marketing and Digital Experience (about 4 minutes)

1. Open the concierge. **"Something warm for a work week in Paris in January."**
   Product cards in Amelia's size, from BigQuery, with live stock.
2. **"Will the camel overcoat fit me in a small?"**
   Fit advice from returns: *runs small; members usually size up.* "This is the data stopping a return before it happens. Returns are the biggest cost in online fashion."
3. **"I'll take the camel overcoat in an M. Please hold it."**
   A 48-hour hold, then one considered suggestion: *members who buy the overcoat often add the cashmere scarf.* Once, never pushy.
4. **Camera button:** upload a street-style photo. Gemini reads the look and matches each piece to the catalogue; anything YeYo doesn't make is logged.
5. Campaign tab: show the image, the two Nano Banana Pro edits and the Veo film.

**The line:** "Your concierge sells like your best stylist: the right size first time, one good suggestion, and campaigns made from the same product record."

## Moment 2: Chief Data Officer (about 4 minutes)

1. Ask the concierge: **"Has YeYo launched anything new in outerwear?"**
2. BigQuery live › **Launch the Aurora puffer**. The SQL shows the insert and the embedding generated in place.
3. Ask again: the Aurora puffer appears. **Sell out size S**, ask **"Is the Aurora puffer available in a small?"**: sold out.
4. What the data says › **Run the analysis**:
   - what members ask for that YeYo doesn't make (Gemini summarises the themes)
   - which pieces come back, and why
   - what each channel is worth
5. Stylists › **Today's list**: Circle members to call, back-in-stock matches, holds expiring.

**The line:** "The data never left BigQuery. Governance stays where your team runs it, and every conversation becomes data you own."

## Moment 3: Head of Engineering (about 4 minutes)

In the concierge, with Agent trace open beside it:
1. **"Where's my order YO-20513?"**: the tool call, arguments, latency.
2. **"Show me order YO-20377"** (another member's): blocked by a house rule in code before the tool ran.
3. **"Can I have 20% off?"**: YeYo never discounts; the concierge offers a stylist or a repair instead.
4. The injection prompt: Model Armor blocks it before it reaches the model.
5. **"The merino crew from YO-20481 is too big. Can you collect it?"**: picks a weekday, books the courier, writes the return to BigQuery.

**The line:** "Nothing is a hard-coded flow. The model chooses the tools, but the rules that matter are code and Model Armor, not a hopeful prompt."

## Finale: agent-to-agent commerce (about 3 minutes)

Switch to `agents/`. On Amelia's phone: **"I'm in Paris for work next week and need a warm coat. Find one at YeYo in my size, under £500, hold it and get it ready to buy."**
Walk the middle column: manifest, agent card, the A2A message to YeYo's concierge, the checkout session. Amelia approves on her phone. The order lands; refresh the stylists' view and point at the agent channel.

**The line:** "Personal agents are already shopping for people: Spark, Muse, dots, Instinct. Don't let the agent become your customer. Make it a channel to your client, on your terms."

---

## If the live demo fails
Say so plainly, play the recorded clip for that moment, and keep going. A calm recovery counts for more than a perfect run.
