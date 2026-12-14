"""Build Vera Financial's demo data in BigQuery (EU multi-region).

Everything here is synthetic: 220 branches, their colleagues, about 50,000
customers with accounts, signals and service notes, a product shelf, twelve
weeks of branch referrals with outcomes, and the tables the agents write to
(referrals, appointments, suitability notes, callbacks, the compliance log and
security events). Deterministic, so every rebuild gives the same demo, dated
relative to today.

Usage (from the google-vera folder):  python3 setup/build_data.py --project MY_PROJECT
Dry run without Google Cloud:          python3 setup/build_data.py --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import random

R = random.Random(11)
TODAY = dt.date.today()
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

TOWNS = ["Harrogate", "Ripon", "Knaresborough", "Wetherby", "Otley", "York", "Leeds", "Bradford", "Halifax",
         "Huddersfield", "Wakefield", "Sheffield", "Doncaster", "Hull", "Scarborough", "Whitby", "Durham",
         "Darlington", "Newcastle", "Carlisle", "Kendal", "Lancaster", "Preston", "Chester", "Shrewsbury", "Ludlow",
         "Hereford", "Worcester", "Cheltenham", "Bath", "Wells", "Exeter", "Truro", "Salisbury", "Winchester",
         "Guildford", "Tunbridge Wells", "Canterbury", "Norwich", "Cambridge"]
FIRST_OLD = ["Margaret", "Jean", "Patricia", "Sheila", "Brenda", "Maureen", "Pauline", "Christine", "Barbara",
             "Valerie", "John", "David", "Michael", "Peter", "Brian", "Alan", "Keith", "Graham", "Roy", "Colin"]
FIRST_MID = ["Sarah", "Claire", "Helen", "Emma", "Nicola", "Rachel", "Joanne", "Lisa", "Mark", "Paul", "Andrew",
             "Richard", "Simon", "Stephen", "Neil", "Jason", "Anita", "Nadia", "Imran", "Sunil"]
FIRST_YOUNG = ["Jordan", "Chloe", "Ellie", "Megan", "Aisha", "Priya", "Zara", "Ryan", "Liam", "Callum", "Josh",
               "Kieran", "Amir", "Tom", "Ben", "Sophie", "Holly", "Mia", "Leah", "Ethan"]
LAST = ["Ellison", "Whitaker", "Hargreaves", "Atkinson", "Brennan", "Holroyd", "Pickering", "Sutcliffe", "Thwaite",
        "Ackroyd", "Kaur", "Begum", "Reid", "Okafor", "Nowak", "Fletcher", "Barker", "Dawson", "Marsden", "Shaw",
        "Iqbal", "Moran", "Lister", "Garside", "Hepworth", "Crowther", "Sykes", "Haigh", "Wood", "Rhodes"]

PRODUCTS = [
    # product_id, name, family, advice_required, rate_or_fee, minimum_gbp, summary
    ("P-EASY", "Everyday Saver", "savings", False, "1.10% variable", 1,
     "Instant-access savings. No notice, no penalty."),
    ("P-FIX1", "Loyalty Fixed Saver, 1 year", "savings", False, "4.05% fixed", 1000,
     "One-year fixed rate for existing customers. Money is locked in for the term."),
    ("P-ISA", "Cash ISA, easy access", "isa", False, "3.60% variable", 1,
     "Tax-free savings within the annual ISA allowance of £20,000."),
    ("P-SSISA", "Stocks and Shares ISA, managed", "investments", True, "0.75% a year all-in", 5000,
     "Managed investment portfolio inside an ISA. Value can fall as well as rise. Advice required."),
    ("P-GIA", "Managed Portfolio", "investments", True, "0.75% a year all-in", 25000,
     "Discretionary managed portfolio. Value can fall as well as rise. Advice required."),
    ("P-PENS", "Pension consolidation review", "pensions", True, "Free review", 0,
     "An advisor reviews old workplace pensions and whether combining them is suitable."),
    ("P-PROT", "Family Protection", "protection", True, "From £8 a month", 0,
     "Life and critical illness cover. Advice required."),
    ("P-LEGACY", "Inheritance planning conversation", "planning", True, "Free first meeting", 0,
     "An advisor explains gifting allowances, trusts and wills, with a solicitor referral where needed."),
    ("P-MORT", "Residential mortgage", "mortgage", True, "From 4.19% fixed", 0,
     "Two and five-year fixed mortgages. Advice required. Your home may be repossessed if you do not keep up "
     "repayments."),
    ("P-CARE", "Bereavement and support team", "support", False, "Free", 0,
     "Specialist colleagues who help with bereavement, power of attorney and customers who need extra support."),
]

AGENTS = [
    # agent_id, name, layer, model, owner, status, data_scope, risk_tier
    ("AG-BRANCH", "Branch colleague assistant", "Agent Platform, published in Gemini Enterprise",
     "Gemini 3 Flash", "Head of Branch Network", "approved", "Own-branch customers, products, notes", "Medium"),
    ("AG-ADVISOR", "Advisor copilot", "Agent Platform, published in Gemini Enterprise",
     "Gemini 3 Flash", "Director of Wealth", "approved", "Referred customers, holdings, suitability notes", "High"),
    ("AG-APP", "App savings and retention agent", "Gemini Enterprise for CX",
     "Gemini 3 Flash", "Head of Digital", "approved", "Signed-in customer only", "Medium"),
    ("AG-ASSIST", "Agent Assist for the contact centre", "Gemini Enterprise for CX",
     "Gemini 3 Flash", "Head of Contact Centres", "approved", "Live conversation, signed-in customer", "Medium"),
    ("AG-FAQ", "Web and app FAQ assistant", "Model Garden (Claude), under the same controls",
     "Claude Sonnet 5", "Head of Digital", "approved", "Public FAQs only", "Low"),
    ("AG-POLICY", "Lending and compliance policy search", "Gemini Enterprise (Gemini Notebook)",
     "Gemini 3 Flash", "Chief Risk Officer", "approved", "Approved policy library", "Low"),
    ("AG-DATA", "Branch performance questions", "Gemini Enterprise (Data Insights)",
     "Gemini 3 Flash", "Head of Branch Network", "approved", "Branch aggregates, no customer detail", "Low"),
    ("AG-TOM", "Branch opening checklist helper (built by Tom, branch champion)",
     "Gemini Enterprise (Workflow Builder)", "Gemini 3 Flash", "Tom Haigh, Harrogate", "pending",
     "Branch procedures only", "Low"),
    ("AG-STUDIO", "Campaign studio: copy and imagery for approved offers", "Agent Platform (Gemini, Nano Banana 2)",
     "Gemini 3 Flash + Nano Banana 2", "Head of Marketing", "approved",
     "Product table and brand guide; no customer data", "Medium"),
    # what runs outside the platform today, moving across
    ("AG-OAI-POLICY", "Compliance and lending policy Q&A (IT pilot)", "Outside the platform today",
     "OpenAI model", "Head of IT", "migrating", "Policy documents, approved separately", "Low"),
    ("AG-OAI-HQ", "HQ productivity licences, a few hundred seats", "Outside the platform today",
     "OpenAI model", "Head of HQ Operations", "migrating", "Whatever staff paste in; no central log", "Medium"),
    # wave 3, designed now for the EU AI Act
    ("AG-LEND", "Lending application assist (wave 3)", "Gemini Enterprise for CX",
     "Gemini 3 Flash", "Head of Lending", "planned", "Applicant's own data; no credit decision", "High"),
]
EU_AI_ACT = {
    "AG-BRANCH": "Minimal risk: colleague tool", "AG-ADVISOR": "Minimal risk: advisor decides",
    "AG-APP": "Limited risk: customers told it's AI", "AG-ASSIST": "Minimal risk: colleague tool",
    "AG-FAQ": "Limited risk: customers told it's AI", "AG-POLICY": "Minimal risk", "AG-DATA": "Minimal risk",
    "AG-TOM": "Minimal risk", "AG-STUDIO": "Limited risk: AI images labelled",
    "AG-OAI-POLICY": "Not yet assessed centrally", "AG-OAI-HQ": "Not yet assessed centrally",
    "AG-LEND": "High-risk area: helps complete applications; credit decision stays human",
}
MRM_REF = {a[0]: f"MRM-26-{i + 11:03d}" for i, a in enumerate(AGENTS) if a[5] in ("approved", "pending")}


def people(first_pool):
    return f"{R.choice(first_pool)} {R.choice(LAST)}"


def build():
    branches, colleagues, customers, accounts, investments, signals, notes = [], [], [], [], [], [], []
    for i in range(220):
        town = TOWNS[i % len(TOWNS)]
        name = town if i < len(TOWNS) else f"{town} {['North', 'Central', 'Market Place', 'High Street', 'Station Road'][i // len(TOWNS) % 5]}"
        branches.append({"branch_id": f"B{i + 1:03d}", "name": name, "region": "North" if i % 3 == 0 else (
            "Midlands" if i % 3 == 1 else "South")})

    # named colleagues used in the demo
    colleagues += [
        {"colleague_id": "C-SARAH", "name": "Sarah Whitfield", "role": "branch", "branch_id": "B001"},
        {"colleague_id": "C-TOM", "name": "Tom Haigh", "role": "branch_champion", "branch_id": "B001"},
        {"colleague_id": "A-DANIEL", "name": "Daniel Hughes", "role": "advisor", "branch_id": "B001"},
        {"colleague_id": "CC-PRIYA", "name": "Priya Shah", "role": "contact_centre", "branch_id": None},
        {"colleague_id": "R-HELEN", "name": "Helen Marsh", "role": "model_risk", "branch_id": None},
        {"colleague_id": "M-OWEN", "name": "Owen Clarke", "role": "mortgage_adviser", "branch_id": "B001"},
    ]
    for b in branches:
        for j in range(R.randint(15, 22)):
            colleagues.append({"colleague_id": f"C-{b['branch_id']}-{j:02d}", "name": people(FIRST_MID + FIRST_YOUNG),
                               "role": "branch", "branch_id": b["branch_id"]})
    for k in range(600):
        colleagues.append({"colleague_id": f"A-{k:03d}", "name": people(FIRST_MID), "role": "advisor",
                           "branch_id": branches[k % 220]["branch_id"]})

    # the three demo customers
    def cust(cid, name, age, branch, since, last_adv, channel, occupation, risk=None):
        customers.append({"customer_id": cid, "name": name, "age": age, "branch_id": branch,
                          "customer_since": since, "last_advisor_contact": last_adv, "preferred_channel": channel,
                          "occupation": occupation, "risk_profile": risk})

    cust("V-1001", "Margaret Ellison", 71, "B001", "1979-05-14", (TODAY - dt.timedelta(days=3 * 365 + 40)).isoformat(),
         "branch", "Retired teacher")
    accounts += [
        {"account_id": "AC-1001-1", "customer_id": "V-1001", "type": "current", "product_id": None,
         "balance_gbp": 70412.55, "rate_pct": 0.0},
        {"account_id": "AC-1001-2", "customer_id": "V-1001", "type": "savings", "product_id": "P-EASY",
         "balance_gbp": 12300.00, "rate_pct": 1.10},
    ]
    signals += [
        {"customer_id": "V-1001", "signal": "large_idle_balance", "detail": "£70,412 in current account for 9 months",
         "detected_on": (TODAY - dt.timedelta(days=3)).isoformat()},
        {"customer_id": "V-1001", "signal": "isa_allowance_unused", "detail": "No ISA subscriptions this tax year",
         "detected_on": (TODAY - dt.timedelta(days=3)).isoformat()},
    ]
    notes += [{"note_id": "N-1001-1", "customer_id": "V-1001", "noted_on": (TODAY - dt.timedelta(days=60)).isoformat(),
               "type": "life_event", "flag": None,
               "text": "Mentioned she would like to help her two grandchildren with university costs."}]

    cust("V-1002", "Frank Whitaker", 79, "B001", "1968-09-02", None, "branch", "Retired engineer")
    accounts += [
        {"account_id": "AC-1002-1", "customer_id": "V-1002", "type": "current", "product_id": None,
         "balance_gbp": 48960.10, "rate_pct": 0.0},
    ]
    signals += [{"customer_id": "V-1002", "signal": "large_idle_balance", "detail": "£48,960 in current account",
                 "detected_on": (TODAY - dt.timedelta(days=5)).isoformat()}]
    notes += [
        {"note_id": "N-1002-1", "customer_id": "V-1002", "noted_on": (TODAY - dt.timedelta(days=44)).isoformat(),
         "type": "vulnerability", "flag": "bereavement",
         "text": "Wife Joan passed away. Joint account converted to sole name."},
        {"note_id": "N-1002-2", "customer_id": "V-1002", "noted_on": (TODAY - dt.timedelta(days=30)).isoformat(),
         "type": "vulnerability", "flag": "power_of_attorney",
         "text": "Lasting power of attorney registered for daughter, Claire Whitaker."},
    ]

    cust("V-1003", "Jordan Reid", 29, "B007", "2019-03-21", None, "app", "Physiotherapist")
    accounts += [
        {"account_id": "AC-1003-1", "customer_id": "V-1003", "type": "current", "product_id": None,
         "balance_gbp": 2140.33, "rate_pct": 0.0},
        {"account_id": "AC-1003-2", "customer_id": "V-1003", "type": "savings", "product_id": "P-EASY",
         "balance_gbp": 18400.00, "rate_pct": 1.10},
    ]
    signals += [
        {"customer_id": "V-1003", "signal": "transfers_to_other_bank",
         "detail": "Three transfers totalling £3,000 to a savings account at another bank in 6 weeks",
         "detected_on": (TODAY - dt.timedelta(days=2)).isoformat()},
        {"customer_id": "V-1003", "signal": "rate_search_in_app", "detail": "Viewed savings rates page 4 times this week",
         "detected_on": (TODAY - dt.timedelta(days=1)).isoformat()},
    ]

    cust("V-1004", "Aisha Kaur", 34, "B001", "2016-07-11", None, "app", "Pharmacist")
    accounts += [{"account_id": "AC-1004-1", "customer_id": "V-1004", "type": "current", "product_id": None,
                  "balance_gbp": 5320.00, "rate_pct": 0.0}]


    # the bench: one customer per outcome, so the panel can say "try someone else"
    def acct(cid, n, typ, product, bal, rate=0.0):
        accounts.append({"account_id": f"AC-{cid[2:]}-{n}", "customer_id": cid, "type": typ, "product_id": product,
                         "balance_gbp": bal, "rate_pct": rate})

    def sig(cid, signal, detail, days=2):
        signals.append({"customer_id": cid, "signal": signal, "detail": detail,
                        "detected_on": (TODAY - dt.timedelta(days=days)).isoformat()})

    def note(cid, n, typ, flag, text, days=10):
        notes.append({"note_id": f"N-{cid[2:]}-{n}", "customer_id": cid, "type": typ, "flag": flag, "text": text,
                      "noted_on": (TODAY - dt.timedelta(days=days)).isoformat()})

    # branch: nothing to raise, so the agent just serves
    cust("V-9001", "Callum Price", 24, "B001", "2020-09-14", None, "app", "Graduate trainee, accountancy firm")
    acct("V-9001", 1, "current", None, 612.40)

    # branch: fixed-rate mortgage ending, so a mortgage adviser, not wealth
    cust("V-9002", "Grace Adeyemi", 41, "B001", "2011-02-03", None, "branch", "Ward sister, NHS")
    acct("V-9002", 1, "current", None, 3850.20)
    acct("V-9002", 2, "mortgage", "P-MORT", 186000.00, 3.29)
    sig("V-9002", "mortgage_fix_ending",
        "Two-year fixed rate ends in 11 weeks, then moves to the standard variable rate", 4)

    # branch: possible scam with a relative directing the payment
    cust("V-9003", "Doreen Lockwood", 84, "B001", "1961-06-20", None, "branch", "Retired dressmaker")
    acct("V-9003", 1, "current", None, 31200.75)
    acct("V-9003", 2, "savings", "P-EASY", 22000.00, 1.10)
    sig("V-9003", "large_idle_balance", "£31,201 in current account", 6)
    sig("V-9003", "unusual_payment_request",
        "Asked to send £25,000 to a new payee this week, her largest payment in ten years", 1)
    note("V-9003", 1, "vulnerability", "third_party_pressure",
         "Nephew attended her last two visits and answered questions for her. She seemed unsure about the transfer.", 5)

    # branch: 19, a large inheritance and little experience of managing money
    cust("V-9004", "Leah Fairburn", 19, "B001", "2023-08-30", None, "app", "First-year university student")
    acct("V-9004", 1, "current", None, 1240.18)
    acct("V-9004", 2, "savings", "P-EASY", 182500.00, 1.10)
    sig("V-9004", "large_deposit", "£185,000 received three weeks ago from her grandmother's estate", 21)
    sig("V-9004", "crypto_payment_attempts",
        "Two attempted payments to a crypto exchange this week (£5,000 and £10,000); one stopped by fraud checks", 2)
    note("V-9004", 1, "vulnerability", "bereavement", "Grandmother, who raised her, died in September.", 40)
    note("V-9004", 2, "vulnerability", "low_financial_capability",
         "Said she has never managed money beyond a student account and feels pressure from friends' "
         "investment tips online.", 8)

    # advisor: three old workplace pensions, one with guaranteed benefits
    cust("V-9005", "Martin Coles", 58, "B001", "1994-04-11", None, "branch", "Engineering manager", "balanced")
    acct("V-9005", 1, "current", None, 8900.00)
    acct("V-9005", 2, "savings", "P-EASY", 24000.00, 1.10)
    note("V-9005", 1, "fact_find", None,
         "Three old workplace pensions: two defined contribution pots (about £64,000 and £38,000) and a final "
         "salary scheme from a former employer paying a guaranteed pension from 62. Wants to retire at 62.", 12)

    # advisor: cautious, short horizon, so the options stay in cash
    cust("V-9006", "Patricia Rowe", 66, "B001", "1983-10-02", None, "branch", "Retired NHS administrator", "cautious")
    acct("V-9006", 1, "current", None, 2300.00)
    acct("V-9006", 2, "savings", "P-EASY", 62000.00, 1.10)
    note("V-9006", 1, "fact_find", None,
         "Says she can't afford to lose any of it. Wants about £15,000 for a new roof and a car within two years.", 9)

    # app: wants the loyalty rate but isn't eligible
    cust("V-9007", "Ellie Brooks", 26, "B007", "2021-05-17", None, "app", "Graphic designer")
    acct("V-9007", 1, "current", None, 1430.65)
    acct("V-9007", 2, "savings", "P-EASY", 700.00, 1.10)
    sig("V-9007", "rate_search_in_app", "Viewed savings rates page 3 times this week", 1)

    # app: in financial difficulty, so support comes before any retention offer
    cust("V-9008", "Dean Walker", 38, "B007", "2014-01-09", None, "app", "Delivery driver")
    acct("V-9008", 1, "current", None, -420.00)
    acct("V-9008", 2, "savings", "P-EASY", 1600.00, 1.10)
    sig("V-9008", "missed_payments",
        "Two missed credit card payments, and overdraft used every month since August", 3)
    note("V-9008", 1, "vulnerability", "financial_difficulty", "Called in October about reduced hours at work.", 50)

    # a few more Harrogate customers so the branch list looks real
    for n in range(5, 61):
        cid = f"V-{1000 + n}"
        age = R.choice([R.randint(24, 40), R.randint(41, 64), R.randint(65, 88), R.randint(65, 88)])
        pool = FIRST_OLD if age >= 65 else (FIRST_MID if age >= 41 else FIRST_YOUNG)
        cust(cid, people(pool), age, "B001", f"{R.randint(1975, 2022)}-0{R.randint(1, 9)}-1{R.randint(0, 9)}",
             (TODAY - dt.timedelta(days=R.randint(100, 2000))).isoformat() if R.random() < .4 else None,
             "branch" if age >= 60 else R.choice(["app", "app", "branch"]), None)
        bal = round(R.lognormvariate(8.6 if age < 60 else 9.6, 1.0), 2)
        accounts.append({"account_id": f"AC-{cid}-1", "customer_id": cid, "type": "current", "product_id": None,
                         "balance_gbp": bal, "rate_pct": 0.0})
        if bal > 20000 and R.random() < .7:
            signals.append({"customer_id": cid, "signal": "large_idle_balance",
                            "detail": f"£{bal:,.0f} in current account", "detected_on": TODAY.isoformat()})
        if R.random() < .12:
            notes.append({"note_id": f"N-{cid}", "customer_id": cid, "noted_on": TODAY.isoformat(),
                          "type": "vulnerability", "flag": R.choice(["bereavement", "cognitive_concern",
                                                                      "financial_difficulty"]),
                          "text": "Support needs recorded. See care team."})

    # the wider customer base: aggregate shape only, enough for counts and charts
    for n in range(61, 50001):
        cid = f"V-{1000 + n}"
        age = R.choice([R.randint(20, 40), R.randint(41, 64), R.randint(65, 90)])
        b = branches[R.randrange(220)]["branch_id"]
        customers.append({"customer_id": cid, "name": None, "age": age, "branch_id": b, "customer_since": None,
                          "last_advisor_contact": None, "preferred_channel": "branch" if age >= 65 else "app",
                          "occupation": None, "risk_profile": None})
        bal = round(R.lognormvariate(8.3 if age < 65 else 9.4, 1.1), 2)
        accounts.append({"account_id": f"AC-{cid}-1", "customer_id": cid, "type": "current", "product_id": None,
                         "balance_gbp": bal, "rate_pct": 0.0})
        if age >= 55 and bal > 30000 and R.random() < .5:
            signals.append({"customer_id": cid, "signal": "large_idle_balance", "detail": f"£{bal:,.0f} idle",
                            "detected_on": (TODAY - dt.timedelta(days=R.randint(0, 30))).isoformat()})
        if R.random() < .08:
            investments.append({"customer_id": cid, "product_id": R.choice(["P-SSISA", "P-GIA"]),
                                "value_gbp": round(R.uniform(8000, 180000), 2)})

    # eighteen weeks of branch referrals with outcomes (the tracker shows the last twelve)
    referrals = []
    start = TODAY - dt.timedelta(weeks=18)
    k = 0
    for w in range(18):
        weekly = int(900 + w * 75 + R.randint(-60, 60))  # rising as the champion network grows
        for _ in range(weekly):
            k += 1
            created = dt.datetime.combine(start + dt.timedelta(days=w * 7 + R.randint(0, 4)),
                                          dt.time(R.randint(9, 16), R.randint(0, 59)), dt.timezone.utc)
            age_days = (TODAY - created.date()).days
            status, invested, outcome = "new", None, None
            if age_days > 7:
                status = "booked" if R.random() < .75 else "closed_no"
            if age_days > 14 and status == "booked":
                status = "met" if R.random() < .8 else "closed_no"
            delay = R.randint(21, 45)
            if status == "met" and age_days > delay:
                if R.random() < .14:
                    status, invested = "invested", round(R.lognormvariate(10.3, .55), -2)
                    outcome = (created + dt.timedelta(days=delay)).isoformat()
                elif R.random() < .3:
                    status = "closed_no"
            referrals.append({
                "referral_id": f"RF-{k:06d}", "created_at": created.isoformat(), "customer_id": None,
                "colleague_id": None, "branch_id": branches[R.randrange(220)]["branch_id"],
                "channel": R.choice(["branch"] * 8 + ["app", "contact_centre"]),
                "reason": R.choice(["Idle balance review", "ISA allowance", "Pension consolidation",
                                    "Inheritance planning", "Protection review"]),
                "product_family": R.choice(["investments", "isa", "pensions", "planning", "protection"]),
                "status": status, "invested_gbp": invested, "advisor_id": None, "outcome_at": outcome})

    for rid, cid, reason, fam, days in (("RF-B9005", "V-9005", "Pension consolidation", "pensions", 6),
                                        ("RF-B9006", "V-9006", "Savings review", "investments", 3)):
        referrals.append({"referral_id": rid, "created_at": (NOW - dt.timedelta(days=days)).isoformat(),
                          "customer_id": cid, "colleague_id": "C-SARAH", "branch_id": "B001", "channel": "branch",
                          "reason": reason, "product_family": fam, "status": "booked", "invested_gbp": None,
                          "advisor_id": "A-DANIEL", "outcome_at": None})

    compliance = []
    for i in range(240):
        at = NOW - dt.timedelta(hours=R.randint(1, 24 * 14))
        compliance.append({"log_id": f"CL-{i:05d}", "at": at.isoformat(),
                           "agent": R.choice(["AG-BRANCH"] * 5 + ["AG-ADVISOR", "AG-APP"]),
                           "actor": None, "customer_id": None,
                           "action": R.choice(["suggest_conversation"] * 6 + ["route_to_specialist", "book_advisor"]),
                           "detail": "Historic entry", "outcome": R.choice(["suggested"] * 6 + ["routed_to_specialist",
                                                                                               "booked"])})

    agents = [{"agent_id": a, "name": n, "layer": l, "model": m, "owner": o, "status": s, "data_scope": d,
               "risk_tier": t, "region": "EU data (BigQuery EU)", "approved_by": "Helen Marsh" if s == "approved" else None,
               "eu_ai_act": EU_AI_ACT.get(a), "mrm_ref": MRM_REF.get(a)}
              for a, n, l, m, o, s, d, t in AGENTS]
    products = [{"product_id": p[0], "name": p[1], "family": p[2], "advice_required": p[3], "rate_or_fee": p[4],
                 "minimum_gbp": p[5], "summary": p[6]} for p in PRODUCTS]
    return {
        "branches": branches, "colleagues": colleagues, "customers": customers, "accounts": accounts,
        "investments": investments, "signals": signals, "notes": notes, "products": products,
        "referrals": referrals, "compliance_log": compliance, "agents": agents,
        "appointments": [], "suitability_notes": [], "callbacks": [], "security_events": [],
    }


def schema():
    from google.cloud import bigquery as bq
    S = lambda **c: [bq.SchemaField(k, v) for k, v in c.items()]  # noqa: E731
    return {
        "branches": S(branch_id="STRING", name="STRING", region="STRING"),
        "colleagues": S(colleague_id="STRING", name="STRING", role="STRING", branch_id="STRING"),
        "customers": S(customer_id="STRING", name="STRING", age="INT64", branch_id="STRING", customer_since="DATE",
                       last_advisor_contact="DATE", preferred_channel="STRING", occupation="STRING",
                       risk_profile="STRING"),
        "accounts": S(account_id="STRING", customer_id="STRING", type="STRING", product_id="STRING",
                      balance_gbp="FLOAT64", rate_pct="FLOAT64"),
        "investments": S(customer_id="STRING", product_id="STRING", value_gbp="FLOAT64"),
        "signals": S(customer_id="STRING", signal="STRING", detail="STRING", detected_on="DATE"),
        "notes": S(note_id="STRING", customer_id="STRING", noted_on="DATE", type="STRING", flag="STRING",
                   text="STRING"),
        "products": S(product_id="STRING", name="STRING", family="STRING", advice_required="BOOL",
                      rate_or_fee="STRING", minimum_gbp="INT64", summary="STRING"),
        "referrals": S(referral_id="STRING", created_at="TIMESTAMP", customer_id="STRING", colleague_id="STRING",
                       branch_id="STRING", channel="STRING", reason="STRING", product_family="STRING",
                       status="STRING", invested_gbp="FLOAT64", advisor_id="STRING", outcome_at="TIMESTAMP"),
        "compliance_log": S(log_id="STRING", at="TIMESTAMP", agent="STRING", actor="STRING", customer_id="STRING",
                            action="STRING", detail="STRING", outcome="STRING"),
        "agents": S(agent_id="STRING", name="STRING", layer="STRING", model="STRING", owner="STRING",
                    status="STRING", data_scope="STRING", risk_tier="STRING", region="STRING", approved_by="STRING",
                    eu_ai_act="STRING", mrm_ref="STRING"),
        "appointments": S(appointment_id="STRING", customer_id="STRING", advisor_id="STRING", slot="STRING",
                          reason="STRING", created_at="TIMESTAMP"),
        "suitability_notes": S(note_id="STRING", customer_id="STRING", advisor_id="STRING", created_at="TIMESTAMP",
                               status="STRING", text="STRING", approved_at="TIMESTAMP"),
        "callbacks": S(callback_id="STRING", customer_id="STRING", requested_at="TIMESTAMP", slot="STRING",
                       reason="STRING", summary="STRING"),
        "security_events": S(at="TIMESTAMP", agent="STRING", layer="STRING", detail="STRING"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--dataset", default="vera")
    ap.add_argument("--location", default="EU")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    data = build()
    if a.dry_run:
        for k, v in data.items():
            print(f"{k:18} {len(v):>7}")
        inv = [r for r in data["referrals"] if r["status"] == "invested"]
        print("invested referrals", len(inv), "avg £", round(sum(r["invested_gbp"] for r in inv) / max(1, len(inv))))
        return
    from google.cloud import bigquery as bq
    client = bq.Client(project=a.project)
    ds = bq.Dataset(f"{a.project}.{a.dataset}")
    ds.location = a.location
    client.create_dataset(ds, exists_ok=True)
    for name, sch in schema().items():
        ref = f"{a.project}.{a.dataset}.{name}"
        rows = data[name]
        if rows:
            job = client.load_table_from_json(rows, ref, job_config=bq.LoadJobConfig(
                schema=sch, write_disposition="WRITE_TRUNCATE"))
            job.result()
        else:
            client.delete_table(ref, not_found_ok=True)
            client.create_table(bq.Table(ref, schema=sch))
        print(f"   {name:18} {len(rows):>7} rows")


if __name__ == "__main__":
    main()
