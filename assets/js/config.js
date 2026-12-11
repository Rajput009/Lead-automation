/* ==========================================================================
   EstateIQ - application configuration
   --------------------------------------------------------------------------
   Change values here to rebrand the app or connect it to the real backend.
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});

  EQ.CONFIG = {
    appName: 'EstateIQ',
    tagline: 'Real Estate Analytics & CRM',
    version: '1.0.0',

    // Same-origin Flask API path. The Node dev server forwards /api/* server-side
    // to ESTATEIQ_API_TARGET; set this to null to return to browser mock mode.
    apiBaseUrl: '/api',

    // Artificial delay (ms) for mock requests, so the UI behaves like a real app.
    mockDelayMs: 60,

    // Production: keep the session token out of browser JavaScript entirely.
    // The server sets an HttpOnly cookie and the browser sends it automatically
    // (fetch uses credentials: 'include'). Leave false for the local demo so the
    // tab-scoped "stay signed in" choice keeps working without HTTPS.
    httpOnlySessions: false,

    currency: 'PKR',
    dateLocale: 'en-GB',

    // Lead score (0-100) thresholds used to label a lead Hot / Warm / Cold.
    thresholds: { hot: 70, warm: 40 },

    pageSize: 8,

    storageKeys: {
      db: 'estateiq.db.v1',
      session: 'estateiq.session'
    },

    // Demo accounts shown on the login page (mock mode only).
    demoAccounts: [
      { label: 'Admin', email: 'admin@estateiq.com', password: 'Admin@123', role: 'admin' },
      { label: 'Sales agent', email: 'ayesha@estateiq.com', password: 'Agent@123', role: 'agent' }
    ],

    // Dropdown options shared by forms and filters.
    // These must match the values stored in the database (keep in sync with backend allowed values).
    options: {
      sources: ['Property Portal', 'Website', 'Referral', 'Walk-in', 'Social Media', 'Billboard', 'Cold Call'],
      propertyTypes: ['Apartment', 'Flat', 'House', 'Villa', 'Plot', 'Commercial'],
      purposes: ['Buy', 'Invest', 'Rent'],
      timelines: ['Immediate', '1-3 Months', '3-6 Months', '6+ Months'],
      statuses: ['New', 'Contacted', 'Qualified', 'Site Visit', 'Negotiation', 'Booking', 'Closed Won', 'Closed Lost'],
      leadOutcomes: ['Information Only', 'Pending Response', 'Interested', 'Not Interested', 'No Match', 'Property Unavailable'],
      lostReasons: ['Budget', 'Chose competitor', 'No response', 'Location mismatch', 'Timing', 'Other'],
      financingReadiness: ['Unknown', 'Ready / Self-funded', 'Financing Required', 'Bank Approval Pending', 'Bank Approved'],
      propertyStatuses: ['Available', 'Reserved', 'Sold'],
      propertySizeUnits: ['sqft', 'sqm', 'marla', 'kanal', 'acre'],
      followupResponses: ['Interested', 'Not Interested', 'Pending Response', 'Requested Alternatives', 'Requested Callback', 'Site Visit Scheduled', 'No Match', 'Property Unavailable', 'Information Only'],
      followupTypes: ['Call', 'WhatsApp', 'Email', 'Meeting', 'Site Visit'],
      paymentMethods: ['Bank Transfer', 'Cash', 'Card', 'Cheque'],
      frequencies: ['Monthly', 'Quarterly']
    }
  };
})();
