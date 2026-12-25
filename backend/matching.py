"""Deterministic property matching for EstateIQ.

This module intentionally does not alter or retrain the lead conversion model.
It compares customer requirements with currently available inventory and returns
transparent reasons for every score.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

# Fixed rubric weights (sum = 100). This is transparent rule-based scoring,
# intentionally separate from the trained ML lead-conversion model.
MATCH_WEIGHTS = {
    "location": 30,
    "budget": 30,
    "propertyType": 20,
    "sizeOrBedrooms": 20,  # only counted when the lead supplies size/bedroom requirements
}

_TYPE_ALIASES = {
    "flat": "flat",
    "apartment": "apartment",
    "house": "house",
    "villa": "villa",
    "plot": "plot",
    "commercial": "commercial",
}


def _number(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) and number >= 0 else default


def _integer(value: Any, default: int = 0) -> int:
    return int(_number(value, default))


def _text(value: Any) -> str:
    return str(value or "").strip()


def normalize_text(value: Any) -> str:
    """Case/space/punctuation-insensitive normalization for simple matching."""
    return re.sub(r"[^a-z0-9]+", " ", _text(value).lower()).strip()


def normalize_property_type(value: Any) -> str:
    normalized = normalize_text(value)
    return _TYPE_ALIASES.get(normalized, normalized)


def location_matches(lead_location: Any, property_location: Any) -> bool:
    lead = normalize_text(lead_location)
    prop = normalize_text(property_location)
    if not lead or not prop:
        return False
    if lead == prop or lead in prop or prop in lead:
        return True
    lead_parts = {part for part in lead.split() if len(part) > 2}
    prop_parts = {part for part in prop.split() if len(part) > 2}
    return bool(lead_parts & prop_parts)


def type_matches(lead_type: Any, property_type: Any) -> bool:
    lead = normalize_property_type(lead_type)
    prop = normalize_property_type(property_type)
    return bool(lead and prop and lead == prop)


def score_property(lead: dict[str, Any], prop: dict[str, Any]) -> dict[str, Any]:
    """Score one property. Reserved/sold filtering happens in match_properties()."""
    reasons: list[str] = []
    unmet: list[str] = []
    earned = 0
    total_weight = 0

    # Location
    location_weight = MATCH_WEIGHTS["location"]
    total_weight += location_weight
    if location_matches(lead.get("location"), prop.get("location")):
        earned += location_weight
        reasons.append("Preferred location matches")
    else:
        unmet.append("Preferred location does not match")

    # Budget: a property price must fit both supplied customer limits.
    budget_weight = MATCH_WEIGHTS["budget"]
    total_weight += budget_weight
    raw_price = prop.get("price")
    price_missing = raw_price is None or raw_price == "" or (isinstance(raw_price, str) and not raw_price.strip())
    raw_price_number = None
    price_valid = False
    if not price_missing and not isinstance(raw_price, bool):
        try:
            raw_price_number = float(raw_price)
            price_valid = math.isfinite(raw_price_number) and raw_price_number >= 0
        except (TypeError, ValueError):
            raw_price_number = None
            price_valid = False
    price = _number(raw_price)
    budget_min = _number(lead.get("budgetMin") or lead.get("budget_min"))
    budget_max = _number(lead.get("budgetMax") or lead.get("budget_max"))
    lower_ok = price >= budget_min if budget_min > 0 else True
    upper_ok = price <= budget_max if budget_max > 0 else True
    if price_valid and lower_ok and upper_ok:
        earned += budget_weight
        reasons.append("Price is within budget")
    elif price_missing:
        unmet.append("Property price is missing")
    else:
        unmet.append("Property price is outside budget")

    # Property type
    type_weight = MATCH_WEIGHTS["propertyType"]
    total_weight += type_weight
    if type_matches(lead.get("propertyType") or lead.get("property_type"), prop.get("propertyType") or prop.get("property_type")):
        earned += type_weight
        reasons.append("Property type matches")
    else:
        unmet.append("Property type does not match")

    # Optional size requirements. If none are supplied, renormalize over components checked
    # (earned / total_weight only includes the categories that were actually evaluated).
    required_size = _number(lead.get("requiredSize") or lead.get("required_size"))
    required_bedrooms = _integer(lead.get("requiredBedrooms") or lead.get("required_bedrooms") or lead.get("bedrooms"))
    checks: list[bool] = []
    check_labels: list[str] = []

    if required_size > 0:
        checks.append(_number(prop.get("size")) >= required_size)
        check_labels.append("required size")
    if required_bedrooms > 0:
        checks.append(_integer(prop.get("bedrooms")) >= required_bedrooms)
        check_labels.append("required bedrooms")

    if checks:
        size_weight = MATCH_WEIGHTS["sizeOrBedrooms"]
        total_weight += size_weight
        if all(checks):
            earned += size_weight
            reasons.append("Size and bedrooms requirements are satisfied" if len(checks) > 1 else f"{check_labels[0].capitalize()} is satisfied")
        else:
            unmet.append("Required size or bedrooms are not satisfied")

    # JavaScript Math.round uses half-up; Python round uses banker's rounding.
    match_score = math.floor((100 * earned / total_weight) + 0.5) if total_weight else 0
    match_score = max(0, min(100, match_score))
    return {
        "propertyId": prop.get("id"),
        "propertyTitle": prop.get("propertyTitle") or prop.get("title") or prop.get("property_type") or "Property",
        "matchScore": match_score,
        "matchingReasons": reasons,
        "unmetRequirements": unmet,
        "matchType": "exact" if not unmet else "alternative",
        "property": prop,
    }


def match_properties(lead: dict[str, Any], properties: Iterable[dict[str, Any]], *, limit: int = 5) -> dict[str, Any]:
    """Return ranked exact matches, clearly labelled alternatives, or no-match.

    Only Available inventory is considered (Reserved/Sold are filtered out
    here); exact matches have no unmet requirements, alternatives do.
    """
    available = [prop for prop in properties if _text(prop.get("status", "Available")) == "Available"]
    safe_limit = max(1, min(50, int(limit or 5)))
    scored = [score_property(lead, prop) for prop in available]
    scored.sort(key=lambda item: (-int(item["matchScore"]), str(item.get("propertyTitle") or "").lower(), str(item.get("propertyId") or "")))

    exact = [item for item in scored if not item["unmetRequirements"]]
    if exact:
        items = exact[:safe_limit]
        return {
            "status": "exact_match",
            "items": items,
            "alternatives": [],
            "matches": items,
            "message": "Suitable available properties found.",
        }

    alternatives = [item for item in scored if int(item["matchScore"]) > 0]
    if alternatives:
        shown = alternatives[:safe_limit]
        for item in shown:
            item["matchType"] = "alternative"
        return {
            "status": "alternatives",
            "items": [],
            "alternatives": shown,
            "matches": shown,
            "message": "No exact match; showing closest available properties.",
        }

    return {
        "status": "no_match",
        "items": [],
        "alternatives": [],
        "matches": [],
        "message": "No available property currently satisfies these requirements.",
    }
