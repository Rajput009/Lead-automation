/* ==========================================================================
   EstateIQ - MOCK database (frontend demo only)
   --------------------------------------------------------------------------
   Seeds a realistic real-estate CRM dataset into localStorage so every page
   works without the backend. Member 2's Flask API backed by SQLite (with
   PostgreSQL as a later migration option) replaces this when apiBaseUrl is set.
   ========================================================================== */
(function () {
  'use strict';
  var EQ = (window.EQ = window.EQ || {});
  var C = EQ.CONFIG;
  var DAY = 86400000;
  var DB_VERSION = 3;

  /* ---------- reference data ---------- */

  var USERS = [
    { id: 'u_admin', name: 'Bilal Ahmed', email: 'admin@estateiq.com', role: 'admin', phone: '+92 300 1112233', title: 'Managing Director' },
    { id: 'u_ayesha', name: 'Ayesha Khan', email: 'ayesha@estateiq.com', role: 'agent', phone: '+92 301 2345678', title: 'Senior Sales Agent' },
    { id: 'u_hamza', name: 'Hamza Tariq', email: 'hamza@estateiq.com', role: 'agent', phone: '+92 302 3456789', title: 'Sales Agent' },
    { id: 'u_sara', name: 'Sara Mahmood', email: 'sara@estateiq.com', role: 'agent', phone: '+92 303 4567890', title: 'Sales Agent' },
    { id: 'u_usman', name: 'Usman Raza', email: 'usman@estateiq.com', role: 'agent', phone: '+92 304 5678901', title: 'Sales Agent' }
  ];

  var LEAD_NAMES = [
    'Ahmed Raza', 'Fatima Zahra', 'Muhammad Usman', 'Zainab Bibi', 'Ali Haider', 'Bilal Sheikh', 'Hina Tariq', 'Kamran Malik',
    'Sadia Islam', 'Farhan Siddiqui', 'Ayesha Siddiqua', 'Omer Farooq', 'Nida Javed', 'Salman Qureshi', 'Rabia Basri', 'Taimoor Khan',
    'Amna Sheikh', 'Waleed Akram', 'Sanaullah Khan', 'Iqra Rasheed', 'Danish Iqbal', 'Mahnoor Shah', 'Shahzaib Alam', 'Anamta Tariq',
    'Haris Javed', 'Komal Pasha', 'Zeeshan Haider', 'Maryam Siddiqui', 'Adeel Chaudhry', 'Bushra Aftab', 'Naveed Aslam', 'Saima Bibi',
    'Rizwan Ali', 'Nazia Kausar', 'Faisal Karim', 'Amina Gul', 'Junaid Akhtar', 'Sehrish Nadeem', 'Kashif Mehmood', 'Rabiya Noor',
    'Sohail Anjum', 'Huma Qasim', 'Asadullah Khan', 'Sana Jabeen', 'Waqas Ahmad', 'Tehmina Durrani', 'Shazia Kausar', 'Mubashir Ali',
    'Lubna Zafar', 'Khawaja Saad', 'Noman Siddiqui', 'Palwasha Khan', 'Arslan Qadir', 'Humaira Sheikh', 'Tariq Mehmood', 'Zoya Khan',
    'Saad Rafique', 'Maira Hussain', 'Rehan Baig', 'Anila Raza'
  ];

  var LOCATIONS = [
    'DHA Phase 6, Lahore', 'Bahria Town, Lahore', 'Gulberg III, Lahore', 'Johar Town, Lahore', 'Model Town, Lahore',
    'F-10, Islamabad', 'F-7, Islamabad', 'Bahria Enclave, Islamabad', 'Blue Area, Islamabad', 'DHA Phase 2, Karachi',
    'Clifton, Karachi', 'Chakwal City', 'Rawalpindi', 'Faisalabad', 'Multan', 'Gujranwala'
  ];

  var TYPE_INFO = {
    'Apartment': { sizes: ['2 Bed', '3 Bed', 'Penthouse'], min: 9e6, max: 70e6 },
    'Flat': { sizes: ['2 Bed', '3 Bed', 'Penthouse'], min: 9e6, max: 70e6 },
    'House': { sizes: ['5 Marla', '10 Marla', '1 Kanal'], min: 25e6, max: 180e6 },
    'Villa': { sizes: ['1 Kanal', '2 Kanal'], min: 60e6, max: 350e6 },
    'Plot': { sizes: ['5 Marla', '10 Marla', '1 Kanal'], min: 6e6, max: 45e6 },
    'Commercial': { sizes: ['Shop', 'Office', 'Plaza'], min: 20e6, max: 250e6 }
  };

  var SOURCE_WEIGHTS = [['Property Portal', 24], ['Website', 20], ['Referral', 16], ['Walk-in', 12], ['Social Media', 14], ['Billboard', 6], ['Cold Call', 8]];
  var STATUS_WEIGHTS = [['New', 22], ['Contacted', 20], ['Qualified', 16], ['Site Visit', 14], ['Negotiation', 10], ['Closed Won', 12], ['Closed Lost', 6]];
  var TIMELINE_WEIGHTS = [['Immediate', 26], ['1-3 Months', 30], ['3-6 Months', 26], ['6+ Months', 18]];
  var PURPOSE_WEIGHTS = [['Buy', 52], ['Invest', 36], ['Rent', 12]];
  var TYPE_WEIGHTS = [['Plot', 28], ['House', 26], ['Apartment', 22], ['Villa', 12], ['Commercial', 12]];
  var AGENT_WEIGHTS = [['u_ayesha', 30], ['u_hamza', 26], ['u_sara', 24], ['u_usman', 20]];

  // How old (in days) leads in each status usually are, and how many follow-ups they have had.
  var STATUS_AGE = {
    'New': [0, 25], 'Contacted': [2, 60], 'Qualified': [5, 90], 'Site Visit': [10, 120],
    'Negotiation': [20, 160], 'Booking': [20, 180], 'Closed Won': [60, 330], 'Closed Lost': [30, 240]
  };
  var STATUS_FOLLOWUPS = {
    'New': [0, 1], 'Contacted': [1, 2], 'Qualified': [2, 3], 'Site Visit': [3, 4],
    'Negotiation': [4, 5], 'Booking': [5, 5], 'Closed Won': [5, 5], 'Closed Lost': [1, 3]
  };

  /* Phase 1 CRM reference data (mirrors backend seeds). */
  var PIPELINE_STAGES = [
    { name: 'New', position: 1, color: '#4d8de8', isWon: false, isLost: false },
    { name: 'Contacted', position: 2, color: '#36a4cc', isWon: false, isLost: false },
    { name: 'Qualified', position: 3, color: '#8168df', isWon: false, isLost: false },
    { name: 'Site Visit', position: 4, color: '#dd79a8', isWon: false, isLost: false },
    { name: 'Negotiation', position: 5, color: '#eaa149', isWon: false, isLost: false },
    { name: 'Booking', position: 6, color: '#4386e8', isWon: false, isLost: false },
    { name: 'Closed Won', position: 7, color: '#27a77d', isWon: true, isLost: false },
    { name: 'Closed Lost', position: 8, color: '#a0aab5', isWon: false, isLost: true }
  ];
  var STARTER_TAGS = [
    { name: 'Hot', color: '#e5484d' }, { name: 'VIP', color: '#7c3aed' },
    { name: 'Investor', color: '#2563eb' }, { name: 'Ready to Buy', color: '#059669' }
  ];
  var STARTER_RULES = [
    { name: 'New lead → create first-contact task', triggerType: 'lead_created', condition: { stage: 'New' }, action: { action: 'create_task', taskType: 'Call', dueHours: 24 } },
    { name: 'High-score lead → draft welcome message', triggerType: 'lead_created', condition: { minScore: 70 }, action: { action: 'create_draft', channel: 'WhatsApp' } },
    { name: 'No response → schedule follow-up', triggerType: 'no_response', condition: { hours: 48 }, action: { action: 'create_followup', type: 'Call' } },
    { name: 'Opt-out → mark do-not-contact', triggerType: 'opt_out', condition: {}, action: { action: 'set_dnc' } }
  ];
  var TASK_TYPE_POOL = ['Call', 'WhatsApp', 'Email', 'Meeting', 'Site Visit', 'Document', 'General'];
  var COMM_CHANNELS = ['Call', 'WhatsApp', 'SMS', 'Email', 'Meeting'];
  var COMM_BODIES = [
    'Discussed budget and possession timeline; asked for the payment plan.',
    'Shared the brochure and floor plan on WhatsApp.',
    'Left a voicemail about the site visit confirmation.',
    'Customer called back asking about the booking amount.',
    'Confirmed the site visit for Saturday morning.',
    'Explained the installment schedule and documentation steps.'
  ];

  var LEAD_NOTES = [
    'Looking for a corner unit; prefers possession-ready.',
    'Wants to visit the site this weekend with family.',
    'Comparing prices with a similar listing nearby.',
    'Needs loan assistance; asked for an installment plan.',
    'Interested in rental yield; budget is flexible.',
    'Relocating from Dubai; wants a quick closing.',
    'Prefers a quiet street close to a school.',
    'Asked for payment plan details on WhatsApp.',
    'Only interested if the price is negotiable.',
    'Wants a second opinion from a family member.',
    'Can pay the down payment immediately.',
    'Looking for an investment with 8-10% annual return.'
  ];
  var OUTCOMES = [
    'Interested, requested details',
    'Call not answered',
    'Site visit confirmed',
    'Asked to call back later',
    'Sent brochure and price list',
    'Negotiating on price',
    'Not interested anymore',
    'Documents shared'
  ];
  var FOLLOWUP_NOTES = [
    'Share the updated price list and floor plan.',
    'Confirm the site visit time.',
    'Explain the installment plan and down payment.',
    'Ask about the preferred payment method.',
    'Follow up on the documents sent last time.',
    'Discuss the discount options with the manager.',
    'Send the location pin and directions.'
  ];

  /* ---------- helpers ---------- */

  function mulberry32(a) {
    return function () {
      a |= 0; a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function iso(d) { return new Date(d).toISOString(); }
  function isoDate(d) {
    d = new Date(d);
    var m = d.getMonth() + 1, day = d.getDate();
    return d.getFullYear() + '-' + (m < 10 ? '0' : '') + m + '-' + (day < 10 ? '0' : '') + day;
  }
  function addDays(d, n) { var x = new Date(d); x.setDate(x.getDate() + n); return x; }
  function addMonths(d, n) {
    var x = new Date(d), day = x.getDate();
    x.setDate(1); x.setMonth(x.getMonth() + n);
    x.setDate(Math.min(day, new Date(x.getFullYear(), x.getMonth() + 1, 0).getDate()));
    return x;
  }

  /* ---------- seed ---------- */

  function seed() {
    var rnd = mulberry32(20261102);
    var now = new Date();
    var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());

    function int(a, b) { return a + Math.floor(rnd() * (b - a + 1)); }
    function pick(list) { return list[Math.floor(rnd() * list.length)]; }
    function pickWeighted(list) {
      var total = list.reduce(function (s, x) { return s + x[1]; }, 0);
      var r = rnd() * total;
      for (var i = 0; i < list.length; i++) {
        r -= list[i][1];
        if (r <= 0) return list[i][0];
      }
      return list[list.length - 1][0];
    }

    var users = USERS.map(function (u) {
      return {
        id: u.id, name: u.name, email: u.email, role: u.role, phone: u.phone,
        title: u.title, active: true, createdAt: iso(addDays(now, -400))
      };
    });

    var leads = [], followups = [], plans = [], installments = [], payments = [], activities = [];
    var tasks = [], communications = [], consents = [], leadTags = [];
    var properties = [
      { id: 'property_1', propertyTitle: 'Modern Family House', title: 'Modern Family House', location: 'Chakwal City', propertyType: 'House', purpose: 'Buy', price: 24000000, size: 1200, sizeUnit: 'sqft', bedrooms: 4, features: ['Parking', 'Covered kitchen'], status: 'Available', imageUrl: '', createdAt: iso(addDays(now, -30)), updatedAt: iso(addDays(now, -30)) },
      { id: 'property_2', propertyTitle: 'City Centre Apartment', title: 'City Centre Apartment', location: 'Chakwal City', propertyType: 'Apartment', purpose: 'Buy', price: 18000000, size: 900, sizeUnit: 'sqft', bedrooms: 3, features: ['Lift', 'Security'], status: 'Available', imageUrl: '', createdAt: iso(addDays(now, -25)), updatedAt: iso(addDays(now, -25)) },
      { id: 'property_3', propertyTitle: 'DHA Family Villa', title: 'DHA Family Villa', location: 'DHA Phase 2, Karachi', propertyType: 'Villa', purpose: 'Buy', price: 65000000, size: 3000, sizeUnit: 'sqft', bedrooms: 5, features: ['Garden', 'Servant quarter'], status: 'Available', imageUrl: '', createdAt: iso(addDays(now, -20)), updatedAt: iso(addDays(now, -20)) },
      { id: 'property_4', propertyTitle: 'F-10 Residential Plot', title: 'F-10 Residential Plot', location: 'F-10, Islamabad', propertyType: 'Plot', purpose: 'Invest', price: 30000000, size: 125, sizeUnit: 'marla', bedrooms: null, features: ['Corner', 'Metalled road'], status: 'Available', imageUrl: '', createdAt: iso(addDays(now, -15)), updatedAt: iso(addDays(now, -15)) },
      { id: 'property_5', propertyTitle: 'Gulberg Commercial Shop', title: 'Gulberg Commercial Shop', location: 'Gulberg III, Lahore', propertyType: 'Commercial', purpose: 'Rent', price: 15000000, size: 700, sizeUnit: 'sqft', bedrooms: null, features: ['Main road', 'Covered parking'], status: 'Reserved', imageUrl: '', createdAt: iso(addDays(now, -10)), updatedAt: iso(addDays(now, -10)) }
    ];
    var deals = [], notifications = [];
    var goodSources = ['Referral', 'Walk-in', 'Property Portal', 'Website'];
    var poorSources = ['Cold Call', 'Social Media', 'Billboard', 'Website'];
    var FOLLOWUP_TYPES = ['Call', 'WhatsApp', 'Email', 'Meeting', 'Site Visit'];
    var METHODS = ['Bank Transfer', 'Cash', 'Card', 'Cheque'];
    var receiptSeq = 1000;

    for (var i = 0; i < LEAD_NAMES.length; i++) {
      var name = LEAD_NAMES[i];
      var status = pickWeighted(STATUS_WEIGHTS);
      var type = pickWeighted(TYPE_WEIGHTS);
      var info = TYPE_INFO[type];
      var location = pick(LOCATIONS);
      var size = pick(info.sizes);
      var budget = Math.round((info.min + rnd() * (info.max - info.min)) / 500000) * 500000;
      var budgetMin = Math.round(budget * (0.8 + rnd() * 0.1) / 500000) * 500000;
      var agentId = pickWeighted(AGENT_WEIGHTS);

      var timeline, source;
      if (status === 'Closed Won') {
        timeline = pick(['Immediate', '1-3 Months', '1-3 Months', '3-6 Months']);
        source = pick(goodSources);
      } else if (status === 'Closed Lost') {
        timeline = pick(['6+ Months', '3-6 Months', '6+ Months']);
        source = pick(poorSources);
      } else if (status === 'Negotiation') {
        timeline = pick(['Immediate', '1-3 Months', '3-6 Months']);
        source = pickWeighted(SOURCE_WEIGHTS);
      } else {
        timeline = pickWeighted(TIMELINE_WEIGHTS);
        source = pickWeighted(SOURCE_WEIGHTS);
      }

      var ageRange = STATUS_AGE[status];
      var createdAt = new Date(now.getTime() - int(ageRange[0], ageRange[1]) * DAY - int(0, 23) * 3600000 - int(0, 59) * 60000);
      var fuRange = STATUS_FOLLOWUPS[status];
      var followupsDone = int(fuRange[0], fuRange[1]);

      var lastContactAt = null;
      if (status === 'New') {
        if (rnd() < 0.45) lastContactAt = createdAt;
      } else if (status === 'Closed Lost') {
        lastContactAt = new Date(now.getTime() - int(20, 90) * DAY);
      } else if (status === 'Closed Won') {
        lastContactAt = new Date(now.getTime() - int(5, 60) * DAY);
      } else {
        var span = now.getTime() - createdAt.getTime();
        lastContactAt = new Date(createdAt.getTime() + span * (0.35 + rnd() * 0.65));
      }

      var hasEmail = rnd() > 0.14;
      var slug = name.toLowerCase().replace(/[^a-z]+/g, '.');
      var lead = {
        id: 'lead_' + (1001 + i),
        name: name,
        email: hasEmail ? slug + '@example.com' : '',
        phone: '+92 3' + int(0, 4) + int(0, 9) + ' ' + int(1000000, 9999999),
        source: source,
        propertyType: type,
        propertyTitle: (type === 'Commercial' ? size : size + ' ' + type) + ' – ' + location,
        location: location,
        budgetMin: budgetMin,
        budgetMax: budget,
        purpose: pickWeighted(PURPOSE_WEIGHTS),
        timeline: timeline,
        status: status,
        temperature: null,
        score: null,
        probability: null,
        factors: [],
        modelVersion: null,
        agentId: agentId,
        notes: pick(LEAD_NOTES),
        createdAt: iso(createdAt),
        updatedAt: iso(lastContactAt || createdAt),
        lastContactAt: lastContactAt ? iso(lastContactAt) : null,
        followupsDone: followupsDone,
        requiredSize: null,
        requiredBedrooms: null,
        financingReadiness: 'Unknown',
        preferredContactTime: '',
        outcome: status === 'Closed Won' ? 'Interested' : status === 'Closed Lost' ? 'Not Interested' : '',
        // Phase 1 CRM fields
        preferredChannel: rnd() < 0.4 ? pick(['Call', 'WhatsApp', 'SMS', 'Email']) : '',
        preferredLanguage: rnd() < 0.3 ? pick(['English', 'Urdu', 'English/Urdu']) : '',
        doNotContact: false,
        nextAction: open ? pick(['Send brochure', 'Confirm site visit', 'Share payment plan', 'Call back after 5pm']) : '',
        campaignId: rnd() < 0.3 ? 'camp_winter' : '',
        priority: status === 'New' ? pickWeighted([['Normal', 60], ['High', 25], ['Urgent', 5], ['Low', 10]])
          : pickWeighted([['Normal', 70], ['High', 20], ['Low', 8], ['Urgent', 2]]),
        stageEnteredAt: iso(createdAt),
        lastOutboundAt: status === 'New' ? null : iso(lastContactAt || createdAt),
        lastInboundAt: status === 'New' || rnd() < 0.5 ? null : iso(lastContactAt || createdAt)
      };

      leads.push(lead);

      var agent = users.find(function (u) { return u.id === agentId; });

      activities.push({
        id: 'act_l' + i, leadId: lead.id, agentId: agentId, type: 'lead_created',
        text: (agent ? agent.name : 'Someone') + ' added lead ' + lead.name, at: lead.createdAt
      });
      if (lead.status === 'Closed Won') {
        activities.push({
          id: 'act_w' + i, leadId: lead.id, agentId: agentId, type: 'deal_won',
          text: 'Deal closed with ' + lead.name, at: lead.lastContactAt || lead.createdAt
        });
      }

      // Completed follow-ups spread between the lead creation date and the last contact.
      var startMs = createdAt.getTime();
      var endMs = (lastContactAt || createdAt).getTime();
      for (var k = 0; k < followupsDone; k++) {
        var at = new Date(startMs + ((k + 1) / (followupsDone + 1)) * (endMs - startMs));
        var fType = pick(FOLLOWUP_TYPES);
        followups.push({
          id: 'fu_' + lead.id + '_' + (k + 1),
          leadId: lead.id, agentId: agentId, type: fType,
          dueAt: iso(at), status: 'Completed', completedAt: iso(at),
          outcome: pick(OUTCOMES), notes: '', createdAt: iso(addDays(at, -2)),
          customerResponse: pick(['Interested', 'Not Interested', 'Pending Response', 'Requested Alternatives', 'Information Only'])
        });
        activities.push({
          id: 'act_f' + i + '_' + k, leadId: lead.id, agentId: agentId, type: 'followup_completed',
          text: (agent ? agent.name : 'Someone') + ' completed a ' + fType + ' follow-up with ' + lead.name, at: iso(at)
        });
      }

      // One open follow-up for every lead that is still being worked on.
      var open = ['New', 'Contacted', 'Qualified', 'Site Visit', 'Negotiation'].indexOf(status) !== -1;
      if (open) {
        var r = rnd(), due;
        if (r < 0.36) due = new Date(today.getTime() + int(9, 18) * 3600000 + pick([0, 15, 30, 45]) * 60000);
        else if (r < 0.54) due = new Date(addDays(today, -int(1, 5)).getTime() + int(9, 17) * 3600000);
        else due = new Date(addDays(today, int(1, 12)).getTime() + int(9, 18) * 3600000);

        followups.push({
          id: 'fu_' + lead.id + '_next',
          leadId: lead.id, agentId: agentId, type: pick(FOLLOWUP_TYPES),
          dueAt: iso(due), status: 'Pending', completedAt: null, outcome: '',
          notes: pick(FOLLOWUP_NOTES), createdAt: iso(addDays(now, -int(1, 3))),
          customerResponse: ''
        });
      }

      // Phase 1: communication history for leads that have been contacted.
      if (status !== 'New') {
        var commCount = Math.min(followupsDone, int(1, 3));
        for (var ci = 0; ci < commCount; ci++) {
          var commAt = new Date(startMs + ((ci + 1) / (commCount + 1)) * (endMs - startMs));
          var outbound = ci % 2 === 0;
          communications.push({
            id: 'comm_' + lead.id + '_' + (ci + 1), leadId: lead.id, agentId: agentId,
            channel: pick(COMM_CHANNELS), direction: outbound ? 'Outbound' : 'Inbound',
            status: outbound ? pick(['Logged', 'Sent', 'Delivered']) : 'Received',
            subject: '', body: pick(COMM_BODIES), outcome: '',
            occurredAt: iso(commAt), createdAt: iso(commAt), updatedAt: iso(commAt)
          });
          if (outbound) lead.lastOutboundAt = iso(commAt);
          else lead.lastInboundAt = iso(commAt);
        }
      }

      // Phase 1: general tasks for leads still being worked.
      if (open) {
        var overdueTask = rnd() < 0.3;
        var taskDue = overdueTask
          ? new Date(addDays(today, -int(1, 3)).getTime() + int(9, 17) * 3600000)
          : new Date(today.getTime() + int(1, 6) * DAY + int(9, 18) * 3600000);
        tasks.push({
          id: 'task_' + lead.id, leadId: lead.id, agentId: agentId,
          title: pick(['Send brochure', 'Confirm site visit', 'Share payment plan', 'Follow up on documents', 'Call back about location']),
          type: pick(TASK_TYPE_POOL), priority: lead.priority, status: 'Pending',
          dueAt: iso(taskDue), completedAt: null, notes: '',
          createdAt: iso(addDays(now, -int(1, 4))), updatedAt: iso(addDays(now, -int(1, 4)))
        });
      }

      // Phase 1: consent history — one opted-out lead demonstrates do-not-contact.
      if (i === 7) {
        consents.push({
          id: 'consent_' + lead.id + '_1', leadId: lead.id, channel: 'WhatsApp',
          status: 'OptedOut', source: 'WhatsApp reply', recordedBy: 'u_admin',
          recordedAt: iso(addDays(now, -5)), notes: 'Asked to stop WhatsApp messages.'
        });
        lead.doNotContact = true;
        lead.preferredChannel = '';
      } else if (i % 5 === 0) {
        consents.push({
          id: 'consent_' + lead.id + '_1', leadId: lead.id, channel: 'WhatsApp',
          status: 'Granted', source: 'Call', recordedBy: agentId,
          recordedAt: iso(addDays(now, -int(3, 30))), notes: ''
        });
      }
    }

    // Phase 1: starter tags on a deterministic subset of leads.
    leads.forEach(function (lead, idx) {
      if (['Negotiation', 'Booking'].indexOf(lead.status) !== -1 && idx % 3 === 0) {
        leadTags.push({ leadId: lead.id, tagId: 'tag_hot', createdAt: iso(addDays(now, -2)) });
      }
      if (lead.status === 'Closed Won' && idx % 4 === 0) {
        leadTags.push({ leadId: lead.id, tagId: 'tag_vip', createdAt: iso(addDays(now, -2)) });
      }
      if (lead.purpose === 'Invest' && idx % 5 === 0) {
        leadTags.push({ leadId: lead.id, tagId: 'tag_investor', createdAt: iso(addDays(now, -1)) });
      }
    });

    // Installment plans: every closed deal, plus some deals in negotiation.
    leads.filter(function (l) {
      return l.status === 'Closed Won' || (l.status === 'Negotiation' && rnd() < 0.45);
    }).forEach(function (lead) {
      var total = lead.budgetMax;
      var dp = Math.round(total * (0.2 + rnd() * 0.1) / 100000) * 100000;
      var n = pick([6, 8, 10, 12, 18, 24]);
      var financed = total - dp;
      var per = Math.floor(financed / n);
      var start = addDays(lead.createdAt, int(10, 30));
      var planId = 'plan_' + lead.id;

      plans.push({
        id: planId, leadId: lead.id, agentId: lead.agentId,
        propertyTitle: lead.propertyTitle, propertyId: null, dealId: null, totalAmount: total, downPayment: dp,
        installmentsCount: n, frequency: 'Monthly', startDate: isoDate(start),
        status: 'Active', createdAt: iso(start)
      });

      var leadPayments = [];
      if (dp > 0) {
        installments.push({
          id: planId + '_i0', planId: planId, number: 0, dueDate: isoDate(start),
          amount: dp, paidAmount: dp, status: 'Paid', paidDate: isoDate(start)
        });
        leadPayments.push({ installmentId: planId + '_i0', number: 0, amount: dp, date: isoDate(start) });
      }

      for (var m = 1; m <= n; m++) {
        var dueDate = addMonths(start, m);
        var amount = m === n ? financed - per * (n - 1) : per;
        var paid = false, paidDate = null;
        if (dueDate.getTime() < today.getTime() && rnd() < 0.84) {
          paid = true;
          paidDate = isoDate(addDays(dueDate, -int(0, 4)));
        }
        installments.push({
          id: planId + '_i' + m, planId: planId, number: m, dueDate: isoDate(dueDate),
          amount: amount, paidAmount: paid ? amount : 0, status: paid ? 'Paid' : 'Pending', paidDate: paidDate
        });
        if (paid) leadPayments.push({ installmentId: planId + '_i' + m, number: m, amount: amount, date: paidDate });
      }

      leadPayments.forEach(function (p) {
        receiptSeq++;
        payments.push({
          id: 'pay_' + receiptSeq, installmentId: p.installmentId, planId: planId, leadId: lead.id,
          propertyId: null, dealId: null, amount: p.amount, date: p.date, method: pick(METHODS),
          reference: 'TXN-' + int(100000, 999999), receiptNo: 'RCP-' + now.getFullYear() + '-' + receiptSeq
        });
        activities.push({
          id: 'act_p' + receiptSeq, leadId: lead.id, agentId: lead.agentId, type: 'payment_received',
          text: 'Payment of ' + C.currency + ' ' + Math.round(p.amount).toLocaleString('en-US') + ' received from ' + lead.name +
            (p.number === 0 ? ' (down payment)' : ' (installment #' + p.number + ')'),
          at: iso(p.date)
        });
      });

      var allPaid = installments.filter(function (x) { return x.planId === planId; }).every(function (x) { return x.status === 'Paid'; });
      if (allPaid) plans[plans.length - 1].status = 'Completed';
    });

    activities.sort(function (a, b) { return new Date(b.at) - new Date(a.at); });

    var model = {
      version: 'mock-sample-only',
      algorithm: 'Random Forest',
      trainedAt: iso(addDays(now, -6)),
      trainingRows: 1600,
      testRows: 400,
      accuracy: 0.865,
      precision: 0.83,
      recall: 0.79,
      f1: 0.81,
      rocAuc: 0.91,
      confusion: { tn: 142, fp: 21, fn: 28, tp: 105 },
      featureImportance: [
        { feature: 'timeline', importance: 0.27 },
        { feature: 'lead_source', importance: 0.21 },
        { feature: 'followups_done', importance: 0.17 },
        { feature: 'budget_pkr', importance: 0.13 },
        { feature: 'days_since_last_contact', importance: 0.11 },
        { feature: 'purpose', importance: 0.05 },
        { feature: 'property_type', importance: 0.04 },
        { feature: 'has_email / has_phone', importance: 0.02 }
      ]
    };

    var pipelineStages = PIPELINE_STAGES.map(function (s, idx) {
      return {
        id: 'stage_' + (idx + 1), name: s.name, position: s.position, color: s.color,
        isWon: s.isWon, isLost: s.isLost, isActive: true,
        createdAt: iso(addDays(now, -120)), updatedAt: iso(addDays(now, -120))
      };
    });
    var tags = STARTER_TAGS.map(function (t, idx) {
      return { id: 'tag_' + ['hot', 'vip', 'investor', 'ready'][idx], name: t.name, color: t.color, createdBy: 'u_admin', createdAt: iso(addDays(now, -90)) };
    });
    var campaigns = [
      { id: 'camp_winter', name: 'Winter Plot Push', source: 'Social Media', status: 'Active', notes: 'Q4 social campaign for plot inventory.', createdBy: 'u_admin', createdAt: iso(addDays(now, -20)), updatedAt: iso(addDays(now, -20)) },
      { id: 'camp_referral', name: 'Referral Drive', source: 'Referral', status: 'Completed', notes: 'Referral incentive for existing clients.', createdBy: 'u_admin', createdAt: iso(addDays(now, -80)), updatedAt: iso(addDays(now, -30)) }
    ];
    var automationRules = STARTER_RULES.map(function (r, idx) {
      return {
        id: 'rule_' + (idx + 1), name: r.name, triggerType: r.triggerType, condition: r.condition, action: r.action,
        isActive: false, createdBy: 'u_admin', createdAt: iso(addDays(now, -60)), updatedAt: iso(addDays(now, -60))
      };
    });
    var slaPolicies = [
      {
        id: 'sla_default', name: 'Default SLA', firstResponseHours: 24, followupOverdueHours: 24,
        escalateToAdmin: true, isActive: true, createdAt: iso(addDays(now, -100)), updatedAt: iso(addDays(now, -100))
      }
    ];

    return {
      version: DB_VERSION,
      seededAt: Date.now(),
      users: users,
      leads: leads,
      properties: properties,
      deals: deals,
      notifications: notifications,
      followups: followups,
      plans: plans,
      installments: installments,
      payments: payments,
      activities: activities,
      pipelineStages: pipelineStages,
      tags: tags,
      leadTags: leadTags,
      campaigns: campaigns,
      tasks: tasks,
      communications: communications,
      consents: consents,
      automationRules: automationRules,
      automationRuns: [],
      slaPolicies: slaPolicies,
      model: model
    };
  }

  /* ---------- public API ---------- */

  var data = null;

  function save() {
    EQ.storage.set(C.storageKeys.db, data);
  }

  EQ.db = {
    /** Load the stored database, or seed a fresh one if missing / outdated. */
    init: function () {
      var stored = EQ.storage.get(C.storageKeys.db, null);
      var fresh = stored && stored.version === DB_VERSION && (Date.now() - (stored.seededAt || 0)) < 3 * DAY;
      data = fresh ? stored : seed();
      var sanitized = false;
      (data.users || []).forEach(function (u) {
        if (Object.prototype.hasOwnProperty.call(u, 'password')) { delete u.password; sanitized = true; }
      });
      (data.leads || []).forEach(function (lead) {
        if (lead.score != null || lead.probability != null || lead.temperature != null || lead.modelVersion != null || (lead.factors || []).length) sanitized = true;
        lead.score = null;
        lead.probability = null;
        lead.temperature = null;
        lead.factors = [];
        lead.modelVersion = null;
      });
      if (!fresh || sanitized) save();
      EQ.db.data = data;
      return data;
    },

    get: function () { return data || EQ.db.init(); },

    save: save,

    /** Throw away the demo data and generate a new set (dates are relative to today). */
    reset: function () {
      data = seed();
      save();
      EQ.db.data = data;
      return data;
    }
  };
})();
