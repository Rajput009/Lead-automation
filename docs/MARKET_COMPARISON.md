# EstateIQ vs. the market — honest positioning

*Written 11 December 2026. Prices and feature claims come from vendor pages and
2026 buyer guides (sources at the end). Verify any number before quoting it to a
client: several of these vendors quote per deal.*

This compares **EstateIQ as it exists in this repository** against three groups:
international real-estate CRMs, Pakistan-specific agency software, and the
portals that sit next to both. The short version is at the top; the evidence is
below it.

> EstateIQ is not sold today. It has no vendor, no support desk, no billing, and
> its scoring model is trained on synthetic data. Everything below is about
> *capability and fit*, not about being a safer purchase — it is not one yet.

---

## The short version

**Where EstateIQ is genuinely ahead**

1. **Ownership and data control.** Self-hosted, SQLite file you can copy, no
   per-seat pricing, no IDX/portal lock-in, no vendor holding your contact data.
   BoldTrail's own terms state agents may export *only the contacts they
   personally own*; EstateIQ exports the filtered lead list as CSV with no such
   restriction.
2. **Payments and installments are core, not an add-on.** `installment_plans`,
   `installments`, `payments` with idempotency keys, plus due/overdue
   notifications. Follow Up Boss has no transactions at all; Lofty and BoldTrail
   put back-office behind separate modules or brokerage tiers.
3. **Property matching is transparent.** `matchScore` with written reasons and
   explicitly unmet requirements, kept separate from the conversion score. The
   AI-first vendors surface *behavioural* signals, which are usually opaque.
4. **Speed after this branch.** 200-row import in 57 ms, page loads in 3.5 ms,
   gzip on JSON — measured at 20,000 leads, and repeatable with
   `tools/benchmark.py`. Many local vendors publish no performance figures at all.
5. **Small security surface.** Two roles, one origin proxy, CSP with no inline
   scripts, versioned migrations, and a recent adversarial audit (B1–B8) with
   regressions. Simplicity is a real defence for a 5–20 person agency.

**Where EstateIQ is clearly behind**

1. **No WhatsApp, SMS, or email delivery at all.** This is the single biggest
   gap in the Pakistani market — automated WhatsApp installment reminders are
   table stakes locally. EstateIQ only records that a follow-up happened.
2. **No portal or lead-source integration.** Nothing pulls from Zameen, Graana,
   OLX, Facebook Lead Ads, or a website form except the built-in public inquiry
   page. Everywhere else, leads arrive by hand or CSV import.
3. **No commission tracking, no CNIC/document records, no token/bayana
   workflow.** `deals` has stages and amounts; it has no commission split, no
   receipt documents, no identity fields.
4. **No mobile app and no offline mode.** Agents on site visits — the core
   workflow — are stuck with a browser. Local vendors ship mobile apps; aaraazi
   markets offline capture as a feature.
5. **Synthetic model, single tenant, no documented public API versioning.** The
   score is a demonstration until retrained on real outcomes. One database = one
   agency. The API contract exists but no integration partners build on it yet.
6. **No branch/multi-office structure.** Roles are `admin` and `agent` only; no
   office hierarchy, no per-branch reporting.

---

## Head-to-head: the three groups

| | **EstateIQ** | **Follow Up Boss** | **Lofty / BoldTrail** | **Pakistani agency software** (aaraazi, Zameen CRM, JRealtor, Propforce) |
|---|---|---|---|---|
| **Published price** | Not sold | $69/user/mo Grow; $499/mo Pro (10 users); $1,000/mo Platform (30) | Quote only. Reported ~$449–$1,500/mo + $299–$1,499 setup | PKR 1,500/mo solo; ~PKR 15,000/mo for 5 users (aaraazi); PKR 25k–150k/yr tiers (Zameen CRM) |
| **Cost shape** | Self-hosted; infrastructure only | Per seat, forever | Per seat + add-ons + ad management | Per seat / per pack |
| **Lead capture** | Manual, CSV, public inquiry page | 250+ integrations, 200+ lead sources, round-robin/first-to-claim/ZIP routing | 200+ sources, IDX website, AI conversational agent | Portal sync (Zameen, OLX, Facebook), WhatsApp APIs |
| **Conversion scoring** | Logistic regression, trained on synthetic data, held-out metrics served | Behavioural + predictive prioritisation, AI included | Behaviour-based ML scoring, AI Sales Agent | Varies; mostly rules-based or none |
| **Follow-up discipline** | Due/overdue follow-ups, in-app notifications, configurable types incl. WhatsApp/Email | Action Plans, Smart Lists, speed-to-lead alerts — the market leader here | Smart Plans across email, text, calls, direct mail | Automated WhatsApp/SMS reminders |
| **Messaging delivery** | **None** (records only) | Calling $39/user add-on on Grow; texting included on Pro | Email, text, dialer bundled | WhatsApp/SMS integration is a headline feature |
| **Installments & payments** | **Native**, idempotent, due/overdue alerts | **None** | Transaction management in separate modules | Common in local software (plot files, balloting, recovery) |
| **Commission splits** | **None** | None | Back office (BoldTrail) | Common (agency + agent splits) |
| **Property matching** | Transparent scoring with reasons and unmet requirements | None (no inventory) | IDX search; HomeSearchAI natural-language search | Buyer–property matching advertised |
| **Local units (marla/kanal)** | Stored as units, **no marla-standard distinction** (225 vs 272.25 sq ft) | n/a | n/a | Some handle the standard explicitly |
| **Mobile / offline** | **No** | Strong mobile apps | Mobile apps | Mobile apps; aaraazi emphasises offline capture |
| **Data portability** | Full CSV export, you own the file | Export available | Lofty: CSV export. **BoldTrail: only contacts you own** | Varies; usually export on request |
| **Multi-branch** | **No** | Teams-within-teams on Platform | Brokerage hierarchy | Yes, commonly |
| **Hosting** | Self-hosted (Docker + Caddy TLS) | SaaS | SaaS | SaaS (usually) |
| **Track record** | **None** — this repo | Zillow-owned; 41 of top 50 US teams | Established, large install base | Years in market, local support |

### Reading the table

- **Against Follow Up Boss:** EstateIQ already does the two things FUB cannot —
  inventory with matching, and installments with payments. FUB wins on lead
  capture breadth, mobile, and follow-up automation that actually reaches the
  customer. FUB charges per seat with no transaction features, so a 10-agent
  agency pays $499/mo (~PKR 139,000) for a CRM that cannot record a single
  installment payment.
- **Against Lofty / BoldTrail:** these are the all-in-one platforms, and
  EstateIQ is not competing on breadth. Lofty's AI Sales Agent will text and
  qualify a lead unattended; EstateIQ will not send a message at all. BoldTrail
  is a brokerage standard with back office and recruiting. EstateIQ's advantage
  is narrower and real: you can read every line of how a lead is scored and
  matched, and nobody can lock your contacts behind a contract.
- **Against local software:** this is the fight that matters for a Pakistani
  agency, and EstateIQ currently **loses on the features agencies actually buy**:
  portal sync, WhatsApp automation, commission splits, mobile, CNIC/documents.
  It **wins on** installments as a first-class model, transparent matching,
  data ownership, security posture, and cost at scale (no per-seat fee at all).
  A local vendor at PKR 15,000/month for 5 users is roughly PKR 180,000/year;
  EstateIQ costs whatever you pay for one small server.

---

## Where the market is going (and what that implies)

1. **Conversational AI is becoming the product.** Lofty launched an "agentic AI
   operating system" in February 2026; FUB ships AI messaging on paid tiers.
   A CRM that only displays a score, without acting on it, is already behind in
   the US market. For EstateIQ, the realistic move is narrow: draft the message
   and let a human send it, rather than build an autonomous agent.
2. **WhatsApp is the channel in Pakistan.** Every local vendor advertises it.
   Without a send path, EstateIQ's installment reminders are a to-do list, not
   an automation.
3. **Integrations beat features.** FUB's 250+ connections are its moat. A CRM
   with better data model but no portal intake still loses the first hour of
   every lead's life.
4. **Buyers ask about exit terms.** BoldTrail's auto-renewing 12-month terms and
   restricted export are a recurring complaint. "Your data is a file you own" is
   a credible differentiator in a market where that is not the norm.

---

## If this were to be sold: what would have to be true

Ordered by how much each one moves the product from "demo" to "competitor".

| Priority | Gap | Why it is the blocker |
|---|---|---|
| 1 | WhatsApp/SMS/email send path with consent and templates | Turns reminders and follow-ups into the automation agencies buy; everything else is secondary in this market |
| 2 | Portal and Facebook Lead Ads intake | Without it, agents keep the real record in their phone and the CRM becomes a reporting afterthought |
| 3 | Commission splits and CNIC/document records | The agency's money question; deals without commission are half a deal |
| 4 | Real-outcome model retraining + drift monitoring | The score is a demo until it has seen real closures; vendors ship this as a headline feature |
| 5 | Mobile capture with offline queue | Site visits are where leads are actually won |
| 6 | Multi-branch/multi-tenant, then Postgres | Required the moment a second office or a second agency appears |
| 7 | Marla-standard handling (225 vs 272.25 sq ft), gaj in Karachi | Cheap to add, immediately credible to a Lahore or Karachi agent |

None of these are architectural rewrites — that is the benefit of the work on
this branch. They are features behind a stable schema, factory, and migration
system. The gap to the market is **product scope, not engineering debt**.

---

## Honest bottom line

- **As a product to buy today:** EstateIQ is not a competitor to Follow Up Boss,
  Lofty, BoldTrail, or aaraazi. No vendor, no support, no messaging, no portal
  integration, and a model trained on synthetic data.
- **As a foundation to build on:** it is stronger than most agency software
  starts out — versioned migrations, a real test suite (83 backend, 51
  frontend), an audit trail, security regressions, measured performance, and a
  data model that already treats installments and payments as first-class.
- **Its sharpest niche:** a Pakistani agency that wants to *own* its lead data
  and has an in-house or contracted developer, in a market where WhatsApp
  automation and commission tracking must be added before it can replace the
  incumbent. That is a real, defensible position — but it is a build, not a
  purchase.

---

## Sources

Vendor and buyer-guide pages read on 11 December 2026:

- Follow Up Boss pricing (Grow $69 / Pro $499 / Platform $1,000) and AI features —
  [dupple.com](https://dupple.com/learn/best-crm-for-real-estate),
  [thetechhacker.com](https://thetechhacker.com/2026/12/08/top-5-crm-software-for-real-estate/)
- Follow Up Boss vs kvCORE vs Lofty positioning and estimate ranges —
  [designworldstudio.com](https://www.designworldstudio.com/blog-real-estate-crm-comparison-2026)
- Lofty add-on prices (AI Sales Agent from $60/mo per 200 leads; 20% ad fee) —
  [jamilacademy.com](https://www.jamilacademy.com/blog/real-estate-crm-and-platform-pricing-what-12-systems-cost)
- BoldTrail export restriction and auto-renewing terms —
  [reallyo.com](https://www.reallyo.com/blog/best-real-estate-crm)
- AI feature comparison (FUB, BoldTrail, Lofty, REsimpli, MoxiWorks) —
  [ascendix.com](https://ascendix.com/blog/real-estate-crm-with-ai/),
  [luxurypresence.com](https://www.luxurypresence.com/blogs/ai-crm-real-estate-agents/)
- Pakistani market pricing tiers and WhatsApp/portal expectations —
  [zameencrm.com](https://zameencrm.com/best-real-estate-crm-in-pakistan/)
- aaraazi pricing (PKR 1,500 solo, PKR 15,000 for 5 users), marla standards,
  token/bayana/commission requirements —
  [aaraazi.com](https://www.aaraazi.com/real-estate-software-pakistan)
- JRealtor: portal/WhatsApp lead flow, duplicate-by-mobile rules —
  [realtor.jantrah.com](https://realtor.jantrah.com/guides/track-property-leads-from-portals-and-social-media)
- Zameen/Graana as portals rather than agency software —
  [topin.pk](https://topin.pk/best-real-estate-companies-in-pakistan/)
