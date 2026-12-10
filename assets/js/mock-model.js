/* ==========================================================================
   EstateIQ - MOCK lead-scoring model (frontend demo only)
   --------------------------------------------------------------------------
   This is NOT the real ML model. It is a tiny logistic-regression-style
   formula that lets the UI show a live "conversion probability", a 0-100
   score and the Hot / Warm / Cold class while the frontend is disconnected
   from the backend.

   Member 3's trained model replaces this: set CONFIG.apiBaseUrl and the
   app calls  POST /api/ml/predict  instead (see docs/API_CONTRACT.md).
   The feature names below are the same ones used in the training dataset
   (ml/data/leads_synthetic.csv).
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var C = EQ.CONFIG;

  // Weights are in "log-odds" units. Positive = more likely to convert.
  var W = {
    bias: -2.1,
    timeline: { 'Immediate': 1.25, '1-3 Months': 0.75, '3-6 Months': 0.1, '6+ Months': -0.6 },
    source: { 'Referral': 0.95, 'Walk-in': 0.7, 'Property Portal': 0.45, 'Website': 0.3, 'Social Media': 0.0, 'Billboard': -0.2, 'Cold Call': -0.55 },
    purpose: { 'Invest': 0.35, 'Buy': 0.15, 'Rent': -0.1 },
    propertyType: { 'Commercial': 0.3, 'Villa': 0.15, 'Plot': 0.1, 'House': 0, 'Apartment': -0.1 },
    budget: { min: 5e6, max: 100e6, low: -0.3, high: 0.6 },
    email: 0.25,
    phone: 0.35,
    perFollowup: 0.18,
    maxFollowups: 5,
    recency: [
      { maxDays: 3, w: 0.3 },
      { maxDays: 7, w: 0.1 },
      { maxDays: 14, w: -0.1 },
      { maxDays: Infinity, w: -0.4 }
    ]
  };

  function budgetWeight(budget) {
    var b = Math.max(W.budget.min, Math.min(W.budget.max, Number(budget) || 0));
    var t = (Math.log(b) - Math.log(W.budget.min)) / (Math.log(W.budget.max) - Math.log(W.budget.min));
    return W.budget.low + (W.budget.high - W.budget.low) * t;
  }

  function recencyWeight(days) {
    if (days == null) return W.recency[W.recency.length - 1].w; // never contacted
    for (var i = 0; i < W.recency.length; i++) {
      if (days <= W.recency[i].maxDays) return W.recency[i].w;
    }
    return -0.4;
  }

  function sigmoid(z) { return 1 / (1 + Math.exp(-z)); }

  function money(v) {
    return C.currency + ' ' + Math.round((Number(v) || 0) / 1e6 * 10) / 10 + 'M';
  }

  EQ.mockModel = {
    version: 'mock-1.0',
    weights: W,

    /**
     * Build the model input from a lead form / lead record.
     * These are exactly the fields the real prediction API expects.
     */
    featuresFromLead: function (lead, extra) {
      extra = extra || {};
      var lastContact = lead.lastContactAt || (extra.lastContactAt) || null;
      return {
        source: lead.source || '',
        // Keep Flat distinct for matching; use the existing trained Apartment conversion category.
        propertyType: String(lead.propertyType || '').toLowerCase() === 'flat' ? 'Apartment' : (lead.propertyType || ''),
        budget: Number(lead.budgetMax || lead.budgetMin || 0),
        purpose: lead.purpose || '',
        timeline: lead.timeline || '',
        hasEmail: lead.email ? 1 : 0,
        hasPhone: lead.phone ? 1 : 0,
        followupsDone: Number(extra.followupsDone != null ? extra.followupsDone : lead.followupsDone || 0),
        daysSinceLastContact: lastContact
          ? Math.max(0, Math.round((Date.now() - new Date(lastContact).getTime()) / 86400000))
          : null
      };
    },

    /**
     * @returns {{probability:number, score:number, temperature:string, factors:Array, modelVersion:string}}
     */
    predict: function (features) {
      var f = features || {};
      var contrib = [];
      function add(label, value, weight) {
        if (weight) contrib.push({ label: label, value: value, impact: +weight.toFixed(2) });
      }

      add('Timeline', f.timeline || 'Unknown', W.timeline[f.timeline] || 0);
      add('Lead source', f.source || 'Unknown', W.source[f.source] || 0);
      add('Budget', f.budget ? money(f.budget) : 'Unknown', budgetWeight(f.budget));
      add('Purpose', f.purpose || 'Unknown', W.purpose[f.purpose] || 0);
      add('Property type', f.propertyType || 'Unknown', W.propertyType[f.propertyType] || 0);
      add('Email on file', f.hasEmail ? 'Yes' : 'No', f.hasEmail ? W.email : 0);
      add('Phone on file', f.hasPhone ? 'Yes' : 'No', f.hasPhone ? W.phone : 0);
      add('Follow-ups completed', String(f.followupsDone || 0),
        W.perFollowup * Math.min(W.maxFollowups, Number(f.followupsDone) || 0));
      add('Last contact', f.daysSinceLastContact == null ? 'Never' : f.daysSinceLastContact + ' days ago',
        recencyWeight(f.daysSinceLastContact));

      var logit = W.bias;
      contrib.forEach(function (c) { logit += c.impact; });

      var probability = sigmoid(logit);
      var score = Math.round(probability * 100);
      var temperature = score >= C.thresholds.hot ? 'Hot' : score >= C.thresholds.warm ? 'Warm' : 'Cold';
      var factors = contrib
        .slice()
        .sort(function (a, b) { return Math.abs(b.impact) - Math.abs(a.impact); })
        .slice(0, 6);

      return {
        probability: +probability.toFixed(4),
        score: score,
        temperature: temperature,
        factors: factors,
        modelVersion: EQ.mockModel.version
      };
    }
  };
})();
