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


def setup(figsize, title, subtitle=None):
    fig, ax = plt.subplots(figsize=figsize)
    fig.patch.set_facecolor(WHITE)
    ax.set_facecolor(WHITE)
    ax.set_xlim(0, 16)
    ax.set_ylim(0, 10)
    ax.axis("off")
    ax.text(0.42, 9.62, title, fontsize=20, fontweight="bold", color=NAVY,
            ha="left", va="center", fontfamily="DejaVu Sans")
    if subtitle:
        ax.text(0.44, 9.20, subtitle, fontsize=10.5, color=MUTED,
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
    fig, ax = setup((16, 10), "EstateIQ | CRM & identity entity–relationship diagram",
                    "One account can own multiple leads; lead activity and follow-up history are separate child records.")
    # Nodes are placed to leave a clear top bus for sessions and open channels for the two actor FKs.
    users = table(ax, 0.70, 6.00, 3.65, "users", [
        ("PK", "id", "TEXT"),
        ("UQ", "email", "NOCASE"),
        ("", "role", "admin / agent"),
        ("", "active", "0 / 1"),
    ], subtitle="accounts and authorization roles")
    leads = table(ax, 5.55, 5.85, 4.05, "leads", [
        ("PK", "id", "TEXT"),
        ("FK", "agent_id", "→ users"),
        ("", "status", "sales stage"),
        ("", "score", "0–100"),
        ("", "budget_min / max", "integer PKR"),
    ], subtitle="prospects and pipeline state")
    sessions = table(ax, 11.55, 6.10, 3.75, "sessions", [
        ("PK", "token_hash", "SHA-256"),
        ("FK", "user_id", "→ users"),
        ("", "created_at", "ISO 8601"),
        ("", "expires_at", "ISO 8601"),
    ], subtitle="opaque bearer-session records")
    followups = table(ax, 3.80, 2.30, 4.25, "followups", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "→ leads"),
        ("FK", "agent_id", "→ users"),
        ("", "type / due_at", "reminder"),
        ("", "status", "Pending / Completed"),
    ], subtitle="assigned reminders and contact tasks")
    activities = table(ax, 9.90, 2.30, 4.55, "activities", [
        ("PK", "id", "TEXT"),
        ("FK", "lead_id", "nullable → leads"),
        ("FK", "agent_id", "nullable → users"),
        ("", "type / text", "event description"),
        ("", "at", "event timestamp"),
    ], subtitle="append-style event history")
    rate_limits = table(ax, 0.70, 0.05, 4.20, "auth_rate_limits", [
        ("PK", "key_hash", "HMAC-SHA256"),
        ("", "window_started", "Unix time"),
        ("", "request_count", ">= 1"),
    ], subtitle="standalone; no user FK", header_color=TEAL_DARK)

    # User -> lead and session.
    relation(ax, [(4.35, 7.20), (5.55, 7.20)], "1 : 0..N", label_at=(4.95, 7.56))
    relation(ax, [(3.60, 8.49), (3.60, 8.92), (13.42, 8.92), (13.42, 8.59)],
             "1 : 0..N", label_at=(8.42, 8.92))
    # Lead -> follow-up/activity records.
    relation(ax, [(6.68, 5.85), (6.68, 5.45), (6.00, 5.45), (6.00, 5.13)],
             "1 : 0..N", label_at=(6.30, 5.42))
    relation(ax, [(9.60, 6.55), (10.04, 6.55), (10.04, 5.13)],
             "1 : 0..N", label_at=(10.04, 5.72))
    # Current assignee -> follow-up owner (outer-left route).
    relation(ax, [(1.45, 6.00), (0.28, 6.00), (0.28, 3.75), (3.80, 3.75)],
             "1 : 0..N", color=BLUE, linestyle="--", label_at=(0.63, 4.95), fontsize=7.5)
    # Historical actor -> activity (outer-right/lower route).
    relation(ax, [(4.10, 6.00), (4.78, 6.00), (4.78, 5.55), (15.45, 5.55), (15.45, 3.75), (14.45, 3.75)],
             "1 : 0..N", color=BLUE, linestyle="--", label_at=(12.65, 5.55), fontsize=7.5)

    # Legend and nullable-FK callout.
    ax.text(5.45, 0.78, "PK  Primary key     FK  Foreign key     UQ  Unique constraint",
            fontsize=8.5, color=MUTED, ha="left", va="center", fontfamily="DejaVu Sans")
    ax.text(5.45, 0.48, "Solid = lead/session links     Dashed = user assignment / activity actor",
            fontsize=8.0, color=MUTED, ha="left", va="center", fontfamily="DejaVu Sans")
    ax.text(5.45, 0.18,
            "Activities may have no lead or actor (nullable FKs); deleting a user sets agent_id to NULL.",
            fontsize=7.7, color=MUTED, ha="left", va="center", fontfamily="DejaVu Sans")
    fig.savefig(f"{OUT}/estateiq_erd_crm.png", dpi=220, bbox_inches="tight", facecolor=WHITE)
    plt.close(fig)


def draw_finance():
    fig, ax = setup((16, 10), "EstateIQ | installment and payment entity–relationship diagram",
                    "Money is stored as integer PKR; a payment is a transaction against an installment, not a replacement balance.")
    users = table(ax, 0.60, 6.40, 3.70, "users", [
        ("PK", "id", "TEXT"),
        ("", "role", "admin / agent"),
    ], subtitle="accounts and current owners")
    leads = table(ax, 5.20, 6.40, 4.00, "leads", [
        ("PK", "id", "TEXT"),
        ("FK", "agent_id", "→ users"),
        ("", "status", "plan eligibility"),
    ], subtitle="one optional finance plan per lead")
    plans = table(ax, 10.60, 5.60, 4.75, "installment_plans", [
        ("PK", "id", "TEXT"),
        ("UQ", "lead_id", "→ leads"),
        ("FK", "agent_id", "→ users"),
        ("", "total / down_payment", "integer PKR"),
        ("", "count / frequency", "1–60; month / quarter"),
        ("", "status", "Active / Completed"),
    ], subtitle="UNIQUE(lead_id): at most one plan")
    idem = table(ax, 0.60, 2.10, 4.55, "payment_idempotency", [
        ("PK", "user_id", "→ users"),
        ("PK", "idempotency_key", "per-user key"),
        ("", "request_hash", "SHA-256"),
        ("", "response_json", "replay payload"),
    ], subtitle="composite PK; safe client retries", header_color=TEAL_DARK)
    installments = table(ax, 5.80, 2.10, 4.55, "installments", [
        ("PK", "id", "TEXT"),
        ("FK", "plan_id", "→ installment_plans"),
        ("UQ", "plan_id + number", "schedule identity"),
        ("", "amount / paid_amount", "integer PKR"),
        ("", "status", "Pending / Partial / Paid"),
    ], subtitle="number 0 = optional down payment")
    payments = table(ax, 11.10, 2.10, 4.55, "payments", [
        ("PK", "id", "TEXT"),
        ("FK", "installment_id", "→ installments"),
        ("FK", "plan_id", "→ installment_plans"),
        ("FK", "lead_id", "→ leads"),
        ("UQ", "receipt_no", "unique receipt"),
        ("", "amount / date / method", "transaction details"),
    ], subtitle="payment transaction ledger rows")

    # Users own leads and may create multiple payment idempotency keys.
    relation(ax, [(4.30, 7.32), (5.20, 7.32)], "1 : 0..N", label_at=(4.75, 7.68))
    relation(ax, [(2.25, 6.40), (2.25, 4.59)], "1 : 0..N", label_at=(2.25, 5.48), fontsize=7.3)
    # Leads may have one plan; users also own plans (outer top bus).
    relation(ax, [(9.20, 7.43), (10.60, 7.43)], "1 : 0..1", label_at=(9.90, 7.79))
    relation(ax, [(3.76, 8.21), (3.76, 8.94), (12.98, 8.94), (12.98, 8.77)],
             "1 : 0..N", label_at=(8.58, 8.94))
    # Plan -> schedule and plan -> payment ledger.
    relation(ax, [(11.00, 5.60), (11.00, 5.25), (9.50, 5.25), (9.50, 4.93)],
             "1 : 0..N (API: 1..61)", label_at=(10.25, 5.25), fontsize=7.0)
    relation(ax, [(14.45, 5.60), (15.75, 5.60), (15.75, 3.65), (15.65, 3.65)],
             "1 : 0..N", label_at=(15.77, 4.65), fontsize=7.1)
    # Installments receive multiple payments; leads carry a direct query FK on each payment.
    relation(ax, [(10.35, 3.50), (11.10, 3.50)], "1 : 0..N", label_at=(10.72, 4.02), fontsize=7.2)
    relation(ax, [(8.80, 6.40), (8.80, 5.15), (10.70, 5.15), (10.70, 3.65), (11.10, 3.65)],
             "1 : 0..N", label_at=(10.70, 4.48), fontsize=7.1)

    # Explicit design caveat so the drawing is not mistaken for a composite FK guarantee.
    note = FancyBboxPatch((5.80, 0.25), 9.75, 1.38,
                          boxstyle="round,pad=0.10,rounding_size=0.12",
                          linewidth=0.9, edgecolor="#E8D9B2", facecolor="#FFF9EA", zorder=2)
    ax.add_patch(note)
    ax.text(6.05, 1.34, "Integrity note", color="#916716", fontsize=8.1,
            fontweight="bold", ha="left", va="center", fontfamily="DejaVu Sans")
    ax.text(6.05, 1.08,
            "The three payment FKs are separate. The API derives them consistently, but SQL does not enforce that all three point to the same hierarchy.",
            color=INK, fontsize=7.6, ha="left", va="top", wrap=True,
            linespacing=1.22, fontfamily="DejaVu Sans")
    ax.text(0.62, 0.85, "PK  Primary key     FK  Foreign key     UQ  Unique constraint",
            fontsize=8.2, color=MUTED, ha="left", va="center", fontfamily="DejaVu Sans")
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
    draw_finance()
    draw_workflow()
    print(f"Wrote figures to {OUT}")
