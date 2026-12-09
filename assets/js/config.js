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
    tagline: 'AI-powered Real Estate Analytics & CRM',
    version: '1.0.0',

    // Same-origin Flask API path. The Node dev server forwards /api/* server-side
    // to ESTATEIQ_API_TARGET; set this to null to return to browser mock mode.
    apiBaseUrl: '/api',

    // Artificial delay (ms) for mock requests, so the UI behaves like a real app.
    mockDelayMs: 60,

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
      propertyTypes: ['Apartment', 'House', 'Villa', 'Plot', 'Commercial'],
      purposes: ['Buy', 'Invest', 'Rent'],
      timelines: ['Immediate', '1-3 Months', '3-6 Months', '6+ Months'],
      statuses: ['New', 'Contacted', 'Qualified', 'Site Visit', 'Negotiation', 'Closed Won', 'Closed Lost'],
      followupTypes: ['Call', 'WhatsApp', 'Email', 'Meeting', 'Site Visit'],
      paymentMethods: ['Bank Transfer', 'Cash', 'Card', 'Cheque'],
      frequencies: ['Monthly', 'Quarterly']
    }
  };
})();
