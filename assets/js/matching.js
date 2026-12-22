/* Deterministic browser-side property matcher (kept for reference/parity demos);
   the live API scores and matches through backend/matching.py. */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});

  var WEIGHTS = { location: 30, budget: 30, propertyType: 20, sizeOrBedrooms: 20 };
  var TYPE_ALIASES = { flat: 'flat', apartment: 'apartment', house: 'house', villa: 'villa', plot: 'plot', commercial: 'commercial' };

  function number(value) {
    if (value == null || value === '') return 0;
    var n = Number(value);
    return isFinite(n) && n >= 0 ? n : 0;
  }
  function integer(value) { return Math.floor(number(value)); }
  function text(value) { return String(value || '').trim(); }
  function normalize(value) { return text(value).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim(); }
  function normalizeType(value) { var n = normalize(value); return TYPE_ALIASES[n] || n; }
  function locationMatches(a, b) {
    var left = normalize(a), right = normalize(b);
    if (!left || !right) return false;
    if (left === right || left.indexOf(right) !== -1 || right.indexOf(left) !== -1) return true;
    var lp = left.split(/\s+/).filter(function (x) { return x.length > 2; });
    var rp = right.split(/\s+/).filter(function (x) { return x.length > 2; });
    return lp.some(function (part) { return rp.indexOf(part) !== -1; });
  }
  function typeMatches(a, b) { var left = normalizeType(a), right = normalizeType(b); return !!left && left === right; }

  function scoreProperty(lead, prop) {
    lead = lead || {}; prop = prop || {};
    var reasons = [], unmet = [], earned = 0, totalWeight = 0;
    var w = WEIGHTS;

    totalWeight += w.location;
    if (locationMatches(lead.location, prop.location)) { earned += w.location; reasons.push('Preferred location matches'); }
    else unmet.push('Preferred location does not match');

    totalWeight += w.budget;
    var rawPrice = prop.price;
    var priceMissing = rawPrice == null || rawPrice === '' || (typeof rawPrice === 'string' && rawPrice.trim() === '');
    var numericPrice = NaN;
    if (!priceMissing && typeof rawPrice !== 'boolean' && typeof rawPrice !== 'object') numericPrice = Number(rawPrice);
    var priceValid = !priceMissing && typeof rawPrice !== 'boolean' && typeof rawPrice !== 'object' && isFinite(numericPrice) && numericPrice >= 0;
    var price = priceValid ? numericPrice : 0;
    var budgetMin = number(lead.budgetMin || lead.budget_min);
    var budgetMax = number(lead.budgetMax || lead.budget_max);
    var lowerOK = budgetMin <= 0 || price >= budgetMin;
    var upperOK = budgetMax <= 0 || price <= budgetMax;
    if (priceValid && lowerOK && upperOK) { earned += w.budget; reasons.push('Price is within budget'); }
    else if (priceMissing) unmet.push('Property price is missing');
    else unmet.push('Property price is outside budget');

    totalWeight += w.propertyType;
    if (typeMatches(lead.propertyType || lead.property_type, prop.propertyType || prop.property_type || prop.type)) { earned += w.propertyType; reasons.push('Property type matches'); }
    else unmet.push('Property type does not match');

    var requiredSize = number(lead.requiredSize || lead.required_size);
    var requiredBedrooms = integer(lead.requiredBedrooms || lead.required_bedrooms || lead.bedrooms);
    var checks = [], labels = [];
    if (requiredSize > 0) { checks.push(number(prop.size) >= requiredSize); labels.push('required size'); }
    if (requiredBedrooms > 0) { checks.push(integer(prop.bedrooms) >= requiredBedrooms); labels.push('required bedrooms'); }
    if (checks.length) {
      totalWeight += w.sizeOrBedrooms;
      if (checks.every(Boolean)) {
        earned += w.sizeOrBedrooms;
        reasons.push(checks.length > 1 ? 'Size and bedrooms requirements are satisfied' : labels[0].charAt(0).toUpperCase() + labels[0].slice(1) + ' is satisfied');
      } else unmet.push('Required size or bedrooms are not satisfied');
    }

    var matchScore = totalWeight ? Math.round(100 * earned / totalWeight) : 0;
    matchScore = Math.max(0, Math.min(100, matchScore));
    return {
      propertyId: prop.id || prop.propertyId,
      propertyTitle: prop.propertyTitle || prop.title || 'Property',
      matchScore: matchScore,
      matchingReasons: reasons,
      unmetRequirements: unmet,
      matchType: unmet.length ? 'alternative' : 'exact',
      property: prop
    };
  }

  function matchProperties(lead, properties, limit) {
    var available = (properties || []).filter(function (prop) { return text(prop.status || 'Available') === 'Available'; });
    var max = Math.max(1, Math.min(50, Number(limit) || 5));
    var scored = available.map(function (prop) { return scoreProperty(lead, prop); });
    scored.sort(function (a, b) { return b.matchScore - a.matchScore || String(a.propertyTitle).localeCompare(String(b.propertyTitle)) || String(a.propertyId).localeCompare(String(b.propertyId)); });

    var exact = scored.filter(function (item) { return !item.unmetRequirements.length; });
    if (exact.length) {
      var exactItems = exact.slice(0, max);
      return { status: 'exact_match', items: exactItems, alternatives: [], matches: exactItems, message: 'Suitable available properties found.' };
    }

    var alternatives = scored.filter(function (item) { return item.matchScore > 0; }).slice(0, max);
    alternatives.forEach(function (item) { item.matchType = 'alternative'; });
    if (alternatives.length) return { status: 'alternatives', items: [], alternatives: alternatives, matches: alternatives, message: 'No exact match; showing closest available properties.' };

    return { status: 'no_match', items: [], alternatives: [], matches: [], message: 'No available property currently satisfies these requirements.' };
  }

  EQ.matching = { scoreProperty: scoreProperty, matchProperties: matchProperties };
})();
