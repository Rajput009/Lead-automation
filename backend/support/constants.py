"""Domain constants shared by services, routes, and seed code."""
from __future__ import annotations

import re
from zoneinfo import ZoneInfo

PAKISTAN_TZ = ZoneInfo("Asia/Karachi")

SOURCES = {"Property Portal", "Website", "Referral", "Walk-in", "Social Media", "Billboard", "Cold Call"}
PROPERTY_TYPES = {"Apartment", "Flat", "House", "Villa", "Plot", "Commercial"}
PROPERTY_STATUSES = {"Available", "Reserved", "Sold"}
PROPERTY_SIZE_UNITS = {"sqft", "sqm", "marla", "kanal", "acre"}
PURPOSES = {"Buy", "Invest", "Rent"}
TIMELINES = {"Immediate", "1-3 Months", "3-6 Months", "6+ Months"}
LEAD_STATUSES = {"New", "Contacted", "Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won", "Closed Lost"}
LEAD_OUTCOMES = {"", "Information Only", "Pending Response", "Interested", "Not Interested", "No Match", "Property Unavailable"}
LEAD_LOST_REASONS = {"", "Budget", "Chose competitor", "No response", "Location mismatch", "Timing", "Other"}
FINANCING_READINESS = {"", "Unknown", "Ready / Self-funded", "Financing Required", "Bank Approval Pending", "Bank Approved"}
PLAN_ELIGIBLE_STATUSES = {"Qualified", "Site Visit", "Negotiation", "Booking", "Closed Won"}
FOLLOWUP_TYPES = {"Call", "WhatsApp", "Email", "Meeting", "Site Visit"}
FOLLOWUP_RESPONSES = {
    "",
    "Interested",
    "Not Interested",
    "Pending Response",
    "Requested Alternatives",
    "Requested Callback",
    "Site Visit Scheduled",
    "No Match",
    "Property Unavailable",
    "Information Only",
}
FOLLOWUP_RESPONSE_TO_LEAD_OUTCOME = {
    "Interested": "Interested",
    "Not Interested": "Not Interested",
    "Pending Response": "Pending Response",
    "Requested Alternatives": "Pending Response",
    "Requested Callback": "Pending Response",
    "Site Visit Scheduled": "Interested",
    "No Match": "No Match",
    "Property Unavailable": "Property Unavailable",
    "Information Only": "Information Only",
}
PAYMENT_METHODS = {"Bank Transfer", "Cash", "Card", "Cheque"}
FREQUENCIES = {"Monthly", "Quarterly"}
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
MAX_REMEMBERED_SESSION_SECONDS = 7 * 24 * 60 * 60
MAX_TAB_SESSION_SECONDS = 12 * 60 * 60
MAX_PAGE_SIZE = 5000
