"""Generate polished, self-contained PNG figures for EstateIQ database documentation."""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Rectangle, FancyArrowPatch

OUT = "docs/diagrams"
NAVY = "#102A43"
INK = "#243B53"
MUTED = "#627D98"
TEAL = "#078C8C"
TEAL_DARK = "#087E8B"
BLUE = "#3B82A0"
PALE = "#F4F8FB"
PALE_TEAL = "#E8F5F4"
BORDER = "#D4E0E9"
GOLD = "#D29B36"
RED = "#B44848"
WHITE = "#FFFFFF"


def setup(figsize, title, subtitle=None, ylim=10.0, title_y=9.62, sub_y=9.20):
    fig, ax = plt.subplots(figsize=figsize)
    fig.patch.set_facecolor(WHITE)
    ax.set_facecolor(WHITE)
    ax.set_xlim(0, 16)
    ax.set_ylim(0, ylim)
    ax.axis("off")
    ax.text(0.42, title_y, title, fontsize=20, fontweight="bold", color=NAVY,
            ha="left", va="center", fontfamily="DejaVu Sans")
    if subtitle:
        ax.text(0.44, sub_y, subtitle, fontsize=10.5, color=MUTED,
                ha="left", va="center", fontfamily="DejaVu Sans")
    return fig, ax


def table(ax, x, y, w, title, rows, *, subtitle=None, header_color=NAVY, row_h=0.34):
    """Draw a clean ERD card. rows are (badge, column, type/note) tuples."""
    header_h = 0.50
    top_pad = 0.18
    bottom_pad = 0.18
    sub_h = 0.27 if subtitle else 0
    h = header_h + top_pad + sub_h + len(rows) * row_h + bottom_pad
    box = FancyBboxPatch((x, y), w, h,
                         boxstyle="round,pad=0.04,rounding_size=0.13",
                         linewidth=1.25, edgecolor=BORDER, facecolor=WHITE,
                         zorder=3)
    ax.add_patch(box)
    # Header has a rounded top edge; an overlaid rectangle gives a flat lower edge.
    header = FancyBboxPatch((x, y + h - header_h), w, header_h,
                            boxstyle="round,pad=0.04,rounding_size=0.13",
                            linewidth=0, facecolor=header_color, zorder=4)
    ax.add_patch(header)
    ax.add_patch(Rectangle((x, y + h - header_h), w, header_h * 0.50,
                           linewidth=0, facecolor=header_color, zorder=4))
    ax.text(x + 0.20, y + h - header_h / 2, title,
            color=WHITE, fontsize=11.2, fontweight="bold", va="center",
            ha="left", zorder=5, fontfamily="DejaVu Sans")
    cursor = y + h - header_h - top_pad
    if subtitle:
        ax.text(x + 0.20, cursor, subtitle, color=MUTED, fontsize=8.0,
                va="center", ha="left", zorder=5, fontfamily="DejaVu Sans")
        cursor -= sub_h
    for i, (badge, col, detail) in enumerate(rows):
        yy = cursor - (i + 0.5) * row_h
        if i:
            ax.plot([x + 0.14, x + w - 0.14],
                    [cursor - i * row_h, cursor - i * row_h],
                    color="#EDF2F6", linewidth=0.65, zorder=4)
        badge_color = TEAL if badge in {"PK", "FK"} else GOLD if badge in {"UQ", "NN"} else MUTED
        if badge:
            pill_w = 0.37 if len(badge) == 2 else 0.42
            pill = FancyBboxPatch((x + 0.16, yy - 0.105), pill_w, 0.21,
                                  boxstyle="round,pad=0.025,rounding_size=0.05",
                                  linewidth=0, facecolor=PALE_TEAL if badge in {"PK", "FK"} else "#FFF5DE",
                                  zorder=5)
            ax.add_patch(pill)
            ax.text(x + 0.16 + pill_w / 2, yy, badge,
                    color=badge_color, fontsize=7.2, fontweight="bold",
                    va="center", ha="center", zorder=6, fontfamily="DejaVu Sans")
        col_x = x + (0.62 if badge else 0.20)
        ax.text(col_x, yy, col, color=INK, fontsize=8.5,
                va="center", ha="left", zorder=5, fontfamily="DejaVu Sans")
        ax.text(x + w - 0.16, yy, detail, color=MUTED, fontsize=7.6,
                va="center", ha="right", zorder=5, fontfamily="DejaVu Sans")
    return (x, y, w, h)


def relation(ax, points, label, *, color=TEAL, linestyle="-", label_at=None, fontsize=8.0):
    xs, ys = zip(*points)
    ax.plot(xs, ys, color=color, linewidth=1.6, linestyle=linestyle, solid_capstyle="round",
            solid_joinstyle="round", zorder=1)
    for px, py in (points[0], points[-1]):
        ax.add_patch(plt.Circle((px, py), 0.045, facecolor=WHITE,
                                edgecolor=color, linewidth=1.35, zorder=2))
    if label_at is None:
        label_at = points[len(points) // 2]
    ax.text(label_at[0], label_at[1], label, color=INK, fontsize=fontsize,
            ha="center", va="center", zorder=7,
            bbox=dict(boxstyle="round,pad=0.25,rounding_size=0.08",
                      facecolor=WHITE, edgecolor=BORDER, linewidth=0.65),
            fontfamily="DejaVu Sans")


def draw_crm():
    fig, ax = setup((17.5, 11.4), "EstateIQ | CRM, identity & property entity–relationship diagram",
                    "Identity, lead, property & audit tables (11 shown) — the 10 Phase 1 CRM tables live in estateiq_erd_phase1.png.",
                    ylim=10.9, title_y=10.52, sub_y=10.10)
    ax.set_xlim(0, 17.5)
    users = table(ax, 0.55, 6.55, 3.35, "users", [
        ("PK", "id", "TEXT"),
        ("UQ", "email", "NOCASE"),
        ("", "role", "admin / agent"),
        ("", "phone / title", "contact"),
        ("", "active", "0 / 1"),
    ], subtitle="accounts & roles", row_h=0.31)
    leads = table(ax, 4.95, 5.75, 4.35, "leads", [
        ("PK", "id", "TEXT"),
        ("FK", "agent_id", "→ users"),
        ("", "status / outcome", "pipeline"),
        ("", "score / temp", "0–100 / H-W-C"),
        ("", "budget_min / max", "integer PKR"),
        ("", "req_size / beds", "matching"),
        ("", "financing / time", "preferences"),
    ], subtitle="prospects, requirements & ML score", row_h=0.31)
    sessions = table(ax, 10.40, 7.20, 3.25, "sessions", [
        ("PK", "token_hash", "SHA-256"),
        ("FK", "user_id", "→ users"),
        ("", "expires_at", "ISO 8601"),
    ], subtitle="bearer tokens", row_h=0.30)
    resets = table(ax, 13.95, 7.20, 3.15, "password_resets", [
        ("PK", "id", "TEXT"),
        ("FK", "user_id", "→ users"),
        ("", "token_hash", "SHA-256"),
        ("", "expires_at", "ISO 8601"),
    ], subtitle="single-use recovery", row_h=0.29)
    followups = table(ax, 0.55, 2.55, 3.85, "followups", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "→ leads"),
        ("FK", "agent_id", "→ users"),
        ("", "type / due_at", "reminder"),
        ("", "status", "Pending / Completed"),
        ("", "customer_response", "structured"),
    ], subtitle="reminders & outcomes", row_h=0.30)
    properties = table(ax, 13.30, 3.25, 3.80, "properties", [
        ("PK", "id", "TEXT"),
        ("", "title / location", "catalog"),
        ("", "property_type", "6 types"),
        ("", "price / size", "PKR / unit"),
        ("", "bedrooms", "INTEGER"),
        ("", "status", "Avail / Rsv / Sold"),
    ], subtitle="inventory catalog", header_color=TEAL_DARK, row_h=0.30)
    matches = table(ax, 9.60, 4.10, 3.30, "property_matches", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "→ leads"),
        ("FK", "property_id", "→ properties"),
        ("", "match_score", "0–100"),
        ("", "match_type", "exact / alt"),
    ], subtitle="UNIQUE(lead_id, property_id)", header_color=TEAL_DARK, row_h=0.29)
    deals = table(ax, 5.20, 2.25, 3.85, "deals", [
        ("PK", "id", "TEXT"),
        ("UQ", "lead_id", "→ leads"),
        ("FK", "property_id", "→ properties"),
        ("FK", "agent_id", "→ users"),
        ("", "stage", "Neg/Book/Won/Lost"),
        ("", "agreed / booking", "integer PKR"),
    ], subtitle="UNIQUE(lead_id): active booking", row_h=0.30)
    notifications = table(ax, 9.60, 1.30, 3.30, "notifications", [
        ("PK", "id", "TEXT"),
        ("FK", "user_id", "→ users"),
        ("FK", "lead_id", "nullable → leads"),
        ("", "type / title", "alert"),
        ("", "read_at", "ISO 8601 / NULL"),
    ], subtitle="in-app alerts", row_h=0.29)
    activities = table(ax, 13.30, 0.70, 3.80, "activities", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "nullable → leads"),
        ("FK", "agent_id", "nullable → users"),
        ("", "type / text", "event log"),
        ("", "at", "ISO 8601"),
    ], subtitle="audit history", row_h=0.29)
    rate_limits = table(ax, 0.55, 0.25, 3.85, "auth_rate_limits", [
        ("PK", "key_hash", "HMAC-SHA256"),
        ("", "window_started", "Unix time"),
        ("", "request_count", ">= 1"),
    ], subtitle="standalone; no FK (+ schema_migrations)", header_color=TEAL_DARK, row_h=0.28)

    # Relationships
    relation(ax, [(3.90, 7.65), (4.95, 7.65)], "1 : 0..N", label_at=(4.42, 7.92), fontsize=7.2)
    relation(ax, [(2.80, 9.02), (2.80, 9.48), (12.02, 9.48), (12.02, 8.95)], "1 : 0..N", label_at=(7.40, 9.48), fontsize=7.2)
    relation(ax, [(12.02, 9.48), (15.52, 9.48), (15.52, 9.26)], "1 : 0..N", label_at=(13.80, 9.48), fontsize=7.0)
    relation(ax, [(4.95, 6.20), (4.55, 6.20), (4.55, 4.90), (4.40, 4.90)], "1 : 0..N", label_at=(4.55, 5.55), fontsize=7.0)
    relation(ax, [(1.90, 6.55), (1.90, 5.31)], "1 : 0..N", color=BLUE, linestyle="--", label_at=(1.90, 5.93), fontsize=7.0)
    relation(ax, [(7.12, 5.75), (7.12, 5.02)], "1 : 0..1", label_at=(7.12, 5.38), fontsize=7.0)
    relation(ax, [(9.30, 6.10), (9.60, 6.10), (9.60, 5.80)], "1 : 0..N", label_at=(9.45, 6.32), fontsize=6.9)
    relation(ax, [(12.90, 5.20), (13.30, 5.20)], "1 : 0..N", label_at=(13.10, 5.48), fontsize=6.8)
    relation(ax, [(9.05, 3.96), (13.30, 3.96)], "1 : 0..N", label_at=(11.20, 3.96), fontsize=7.0)
    relation(ax, [(9.30, 5.90), (9.45, 5.90), (9.45, 2.75), (9.60, 2.75)], "1 : 0..N", color=BLUE, linestyle="--", label_at=(9.45, 4.10), fontsize=6.8)

    ax.text(5.20, 0.72, "PK  Primary key    FK  Foreign key    UQ  Unique    Solid = core link    Dashed = assignment / notification link",
            fontsize=8.0, color=MUTED, ha="left", va="center", fontfamily="DejaVu Sans")
    ax.text(5.20, 0.36, "Also in SQLite: 4 finance tables (estateiq_erd_finance.png) + 10 Phase 1 CRM tables (estateiq_erd_phase1.png) + schema_migrations — 26 tables total.",
            fontsize=7.6, color=MUTED, ha="left", va="center", fontfamily="DejaVu Sans")
    fig.savefig(f"{OUT}/estateiq_erd_crm.png", dpi=220, bbox_inches="tight", facecolor=WHITE)
    plt.close(fig)


def draw_phase1():
    """The 10 Phase 1 CRM tables (tasks, communications, contact_consents, tags,
    lead_tags, campaigns, automation_rules, automation_runs, pipeline_stages,
    sla_policies) with their real foreign keys from backend/app.py."""
    fig, ax = setup((16.5, 12.4), "EstateIQ | Phase 1 CRM entity–relationship diagram",
                    "The 10 Phase 1 tables: pipeline_stages, contact_consents, communications, tasks, tags, lead_tags, campaigns, automation_rules, automation_runs, sla_policies.",
                    ylim=11.9, title_y=11.52, sub_y=11.14)
    ax.set_xlim(0, 16.5)

    # Row A — y = 7.95
    stages = table(ax, 0.5, 7.95, 3.9, "pipeline_stages", [
        ("PK", "id", "TEXT"),
        ("UQ", "name", "NOCASE"),
        ("", "position", "INTEGER"),
        ("", "color", "TEXT"),
        ("", "is_won / is_lost / is_active", "0 / 1"),
    ], subtitle="8 seeded; renames migrate leads", row_h=0.29)
    leads = table(ax, 5.4, 7.95, 3.9, "leads", [
        ("PK", "id", "TEXT"),
        ("FK", "agent_id", "→ users"),
        ("FK", "campaign_id", "→ campaigns (SET NULL)"),
        ("", "status / outcome", "pipeline"),
        ("", "score", "0–100"),
    ], subtitle="core row — full detail in CRM ERD", row_h=0.29)
    campaigns = table(ax, 10.6, 7.95, 4.7, "campaigns", [
        ("PK", "id", "TEXT"),
        ("", "name", "no UNIQUE"),
        ("", "status", "Active/Paused/Completed"),
        ("FK", "created_by", "nullable → users"),
    ], subtitle="attribution target", header_color=TEAL_DARK, row_h=0.30)

    # Row B — y = 5.25
    sla = table(ax, 0.5, 5.25, 3.9, "sla_policies", [
        ("PK", "id", "TEXT"),
        ("UQ", "name", "NOCASE"),
        ("", "first_response_hours", "> 0"),
        ("", "followup_overdue_hours", "> 0"),
        ("", "escalate / is_active", "0 / 1"),
    ], subtitle="no FK; oldest active drives SLA", header_color=TEAL_DARK, row_h=0.28)
    comms = table(ax, 5.4, 5.25, 4.4, "communications", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "→ leads"),
        ("FK", "agent_id", "nullable → users"),
        ("", "channel / direction", "Call… / Outbound…"),
        ("", "status", "Logged…Received"),
    ], subtitle="timeline rows; never auto-sent", row_h=0.28)
    rules = table(ax, 10.6, 5.25, 4.7, "automation_rules", [
        ("PK", "id", "TEXT"),
        ("", "trigger_type", "enum"),
        ("", "condition / action", "JSON"),
        ("", "is_active", "0 / 1"),
        ("FK", "created_by", "nullable → users"),
    ], subtitle="stored; never executed", row_h=0.28)

    # Row C — y = 2.30
    tasks = table(ax, 0.5, 2.30, 3.9, "tasks", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "→ leads"),
        ("FK", "agent_id", "→ users"),
        ("", "priority", "Low…Urgent"),
        ("", "status", "Pending…Cancelled"),
        ("", "due_at", "ISO 8601"),
    ], subtitle="separate from follow-ups", row_h=0.27)
    consents = table(ax, 5.4, 2.30, 4.4, "contact_consents", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "→ leads"),
        ("FK", "recorded_by", "nullable → users"),
        ("", "channel", "WhatsApp/SMS/Email/Call"),
        ("", "status", "Granted/Denied/OptedOut/Unknown"),
    ], subtitle="per-channel consent history", row_h=0.28)
    runs = table(ax, 10.6, 2.30, 4.7, "automation_runs", [
        ("PK", "id", "TEXT"),
        ("FK", "rule_id", "SET NULL → automation_rules"),
        ("FK", "lead_id", "CASCADE → leads"),
        ("", "status", "Queued…Failed"),
    ], subtitle="audit log; ships empty", row_h=0.30)

    # Row D — y = 0.15
    tags = table(ax, 0.5, 0.15, 3.4, "tags", [
        ("PK", "id", "TEXT"),
        ("UQ", "name", "NOCASE"),
        ("", "color", "TEXT"),
        ("FK", "created_by", "nullable → users"),
    ], header_color=TEAL_DARK, row_h=0.26)
    lead_tags = table(ax, 4.5, 0.15, 3.6, "lead_tags", [
        ("PK", "lead_id", "→ leads"),
        ("PK", "tag_id", "→ tags"),
        ("", "created_at", "ISO 8601"),
    ], subtitle="UNIQUE(lead_id, tag_id)", header_color=TEAL_DARK, row_h=0.26)

    # Relationships — solid = real FK, dashed = no-FK / attribution / assignment link
    relation(ax, [(4.4, 9.24), (5.4, 9.24)], "1 : 0..N", color=BLUE, linestyle="--",
             label_at=(4.9, 9.50), fontsize=6.9)  # pipeline_stages → leads (name lookup, no FK)
    relation(ax, [(9.3, 9.24), (10.6, 9.24)], "1 : 0..N", color=BLUE, linestyle="--",
             label_at=(9.95, 9.50), fontsize=6.9)  # leads → campaigns (attribution)
    relation(ax, [(7.6, 7.95), (7.6, 7.78)], "1 : 0..N", label_at=(8.7, 7.87), fontsize=6.3)  # leads → communications
    relation(ax, [(5.4, 8.40), (4.85, 8.40), (4.85, 3.68), (4.4, 3.68)], "1 : 0..N",
             label_at=(4.85, 6.90), fontsize=6.3)  # leads → tasks (left corridor)
    relation(ax, [(9.3, 8.60), (9.95, 8.60), (9.95, 3.60), (9.8, 3.60)], "1 : 0..N",
             label_at=(9.95, 6.30), fontsize=6.3)  # leads → contact_consents (right corridor)
    relation(ax, [(9.3, 8.90), (10.25, 8.90), (10.25, 3.47), (10.6, 3.47)], "1 : 0..N",
             color=BLUE, linestyle="--", label_at=(10.25, 7.00), fontsize=6.3)  # leads → automation_runs
    relation(ax, [(12.95, 5.25), (12.95, 4.63)], "1 : 0..N", label_at=(12.95, 4.94), fontsize=6.3)  # rules → runs
    relation(ax, [(5.4, 8.70), (4.62, 8.70), (4.62, 2.15), (6.9, 2.15), (6.9, 2.06)], "1 : 0..N",
             label_at=(4.62, 5.60), fontsize=6.2)  # leads → lead_tags (left corridor, under tasks)
    relation(ax, [(3.9, 1.10), (4.5, 1.10)], "1 : 0..N", label_at=(4.2, 1.38), fontsize=6.2)  # tags → lead_tags

    ax.text(0.5, 10.80, "10 Phase 1 + 11 CRM/identity/property (estateiq_erd_crm.png) + 4 finance (estateiq_erd_finance.png) + schema_migrations = 26 tables in backend/app.py.",
            fontsize=8.0, color=MUTED, ha="left", va="center", fontfamily="DejaVu Sans")
    fig.savefig(f"{OUT}/estateiq_erd_phase1.png", dpi=220, bbox_inches="tight", facecolor=WHITE)
    plt.close(fig)


def draw_finance():
    fig, ax = setup((16.5, 10.6), "EstateIQ | installment, payment & booking entity–relationship diagram",
                    "Updated with optional property_id & deal_id FKs on installment_plans and payments; money stored as integer PKR.",
                    ylim=10.6, title_y=10.22, sub_y=9.80)
    ax.set_xlim(0, 16.5)
    users = table(ax, 0.55, 6.85, 3.30, "users", [
        ("PK", "id", "TEXT"),
        ("", "role", "admin / agent"),
    ], subtitle="accounts & owners", row_h=0.33)
    leads = table(ax, 4.70, 6.75, 3.65, "leads", [
        ("PK", "id", "TEXT"),
        ("FK", "agent_id", "→ users"),
        ("", "status", "plan eligibility"),
    ], subtitle="max 1 plan per lead", row_h=0.32)
    props = table(ax, 0.55, 3.85, 3.30, "properties", [
        ("PK", "id", "TEXT"),
        ("", "title / price", "integer PKR"),
        ("", "status", "Avail/Rsv/Sold"),
    ], subtitle="optional booking link", header_color=TEAL_DARK, row_h=0.31)
    deals = table(ax, 4.70, 3.85, 3.65, "deals", [
        ("PK", "id", "TEXT"),
        ("UQ", "lead_id", "→ leads"),
        ("FK", "property_id", "→ properties"),
        ("", "stage / price", "Booking / PKR"),
    ], subtitle="optional deal link", header_color=TEAL_DARK, row_h=0.31)
    plans = table(ax, 9.65, 5.80, 6.20, "installment_plans", [
        ("PK", "id", "TEXT"),
        ("UQ", "lead_id", "→ leads"),
        ("FK", "agent_id", "→ users"),
        ("FK", "property_id", "nullable → properties"),
        ("FK", "deal_id", "nullable → deals"),
        ("", "total / down_payment", "integer PKR"),
        ("", "count / frequency", "1–60; month / quarter"),
        ("", "status", "Active / Completed"),
    ], subtitle="UNIQUE(lead_id): at most one plan", row_h=0.30)
    idem = table(ax, 0.55, 1.00, 3.85, "payment_idempotency", [
        ("PK", "user_id", "→ users"),
        ("PK", "idempotency_key", "per-user key"),
        ("", "request_hash", "SHA-256"),
        ("", "response_json", "replay payload"),
    ], subtitle="composite PK; safe retries", header_color=TEAL_DARK, row_h=0.30)
    installments = table(ax, 4.95, 1.00, 4.25, "installments", [
        ("PK", "id", "TEXT"),
        ("FK", "plan_id", "→ installment_plans"),
        ("UQ", "plan_id + number", "schedule identity"),
        ("", "amount / paid_amount", "integer PKR"),
        ("", "status", "Pending / Partial / Paid"),
    ], subtitle="number 0 = optional down payment", row_h=0.30)
    payments = table(ax, 10.10, 0.90, 5.75, "payments", [
        ("PK", "id", "TEXT"),
        ("FK", "installment_id", "→ installments"),
        ("FK", "plan_id", "→ installment_plans"),
        ("FK", "lead_id", "→ leads"),
        ("FK", "property_id", "nullable → properties"),
        ("FK", "deal_id", "nullable → deals"),
        ("UQ", "receipt_no", "unique receipt"),
        ("", "amount / date / method", "transaction details"),
    ], subtitle="payment transaction ledger rows", row_h=0.29)

    # Relationships — cleanly spaced without corner overlaps
    relation(ax, [(3.85, 7.65), (4.70, 7.65)], "1 : 0..N", label_at=(4.28, 7.98), fontsize=7.1)
    relation(ax, [(8.35, 7.60), (9.65, 7.60)], "1 : 0..1", label_at=(9.00, 7.92), fontsize=7.1)
    relation(ax, [(3.40, 8.52), (3.40, 9.18), (12.75, 9.18), (12.75, 8.99)], "1 : 0..N", label_at=(8.08, 9.18), fontsize=7.1)
    relation(ax, [(3.85, 4.80), (4.70, 4.80)], "1 : 0..N", label_at=(4.28, 5.10), fontsize=7.0)
    relation(ax, [(8.35, 4.80), (9.65, 4.80), (9.65, 5.80)], "0..1 : 0..N", color=BLUE, linestyle="--", label_at=(9.00, 4.52), fontsize=6.9)
    relation(ax, [(10.90, 5.80), (10.90, 5.20), (8.60, 5.20), (8.60, 3.30)], "1 : 0..N", label_at=(9.75, 5.20), fontsize=7.0)
    relation(ax, [(14.70, 5.80), (14.70, 4.18)], "1 : 0..N", label_at=(15.25, 5.00), fontsize=7.0)
    relation(ax, [(9.20, 2.15), (10.10, 2.15)], "1 : 0..N", label_at=(9.65, 2.45), fontsize=7.0)
    relation(ax, [(0.55, 7.20), (0.20, 7.20), (0.20, 2.10), (0.55, 2.10)], "1 : 0..N", label_at=(0.20, 5.65), fontsize=6.8)

    note = FancyBboxPatch((0.55, 0.14), 15.30, 0.56,
                          boxstyle="round,pad=0.06,rounding_size=0.08",
                          linewidth=0.85, edgecolor="#E8D9B2", facecolor="#FFF9EA", zorder=2)
    ax.add_patch(note)
    ax.text(0.80, 0.42,
            "Integrity note: Trigger prevent_lead_delete_with_installment_plan blocks deleting leads that own a plan. Optional property_id/deal_id FKs link bookings to ledgers.",
            color=INK, fontsize=7.8, ha="left", va="center", fontfamily="DejaVu Sans")
    fig.savefig(f"{OUT}/estateiq_erd_finance.png", dpi=220, bbox_inches="tight", facecolor=WHITE)
    plt.close(fig)


def draw_workflow():
    fig, ax = setup((16, 7.1), "EstateIQ | payment collection workflow",
                    "Write operations are serialized with BEGIN IMMEDIATE; the payment, balance update, activity, and retry response commit together.")
    boxes = [
        (0.45, "1  Plan creation", "Eligible lead + owner\nvalidated by API\n\nOptional row #0\nDown payment\n\nRegular rows #1…N"),
        (3.58, "2  Client request", "installmentId\namount + method\nIdempotency-Key\n\nKey required; 1–128\nallowed characters"),
        (6.71, "3  Idempotency lookup", "Same key + same hash\n→ replay stored response\n(no second payment)\n\nSame key + new payload\n→ conflict (409)"),
        (9.84, "4  Validate collection", "Recheck owner access\n\nOutstanding = scheduled\namount − paid_amount\n\nReject paid or overpaid\ninstallments"),
        (12.97, "5  Atomic transaction", "Update installment\nInsert payment + activity\nUpdate plan if complete\nStore original response\n\nCOMMIT together"),
    ]
    x0, y, w, h = 0.45, 3.05, 2.58, 3.90
    for i, (x, title, body) in enumerate(boxes):
        face = PALE_TEAL if i in (0, 4) else PALE
        edge = TEAL if i in (0, 4) else BORDER
        node = FancyBboxPatch((x, y), w, h,
                              boxstyle="round,pad=0.10,rounding_size=0.15",
                              linewidth=1.25, edgecolor=edge, facecolor=face, zorder=3)
        ax.add_patch(node)
        ax.add_patch(FancyBboxPatch((x, y + h - 0.62), w, 0.62,
                                    boxstyle="round,pad=0.10,rounding_size=0.15",
                                    linewidth=0, facecolor=NAVY if i not in (0, 4) else TEAL_DARK, zorder=4))
        ax.add_patch(Rectangle((x, y + h - 0.62), w, 0.26, color=NAVY if i not in (0, 4) else TEAL_DARK, zorder=4))
        ax.text(x + 0.17, y + h - 0.31, title, color=WHITE, fontsize=9.1,
                fontweight="bold", ha="left", va="center", zorder=5, fontfamily="DejaVu Sans")
        ax.text(x + 0.18, y + h - 0.85, body, color=INK, fontsize=8.1,
                ha="left", va="top", linespacing=1.35, zorder=5, fontfamily="DejaVu Sans")
        if i < len(boxes) - 1:
            ax.add_patch(FancyArrowPatch((x + w + 0.06, y + h / 2),
                                         (boxes[i + 1][0] - 0.08, y + h / 2),
                                         arrowstyle="-|>", mutation_scale=12,
                                         linewidth=1.45, color=TEAL, zorder=2))

    # Status ribbon under the nodes.
    ax.text(0.55, 1.25, "New payment", color=TEAL_DARK, fontsize=9.0,
            fontweight="bold", ha="left", va="center", fontfamily="DejaVu Sans")
    ax.plot([2.05, 14.95], [1.25, 1.25], color=TEAL, linewidth=1.2, zorder=1)
    ax.add_patch(FancyArrowPatch((14.95, 1.25), (15.25, 1.25), arrowstyle="-|>",
                                 mutation_scale=12, linewidth=1.2, color=TEAL, zorder=2))
    ax.text(15.30, 1.25, "201", color=TEAL_DARK, fontsize=9.0,
            fontweight="bold", ha="left", va="center", fontfamily="DejaVu Sans")
    ax.text(6.12, 0.52,
            "Matching retry → stored response, HTTP 200 + Idempotent-Replay: true     •     Payload mismatch → HTTP 409     •     No duplicate ledger row",
            color=MUTED, fontsize=8.3, ha="center", va="center", fontfamily="DejaVu Sans")
    fig.savefig(f"{OUT}/estateiq_payment_workflow.png", dpi=220, bbox_inches="tight", facecolor=WHITE)
    plt.close(fig)


if __name__ == "__main__":
    import os
    os.makedirs(OUT, exist_ok=True)
    draw_crm()
    draw_phase1()
    draw_finance()
    draw_workflow()
    print(f"Wrote figures to {OUT}")
