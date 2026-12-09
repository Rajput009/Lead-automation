/* Public customer inquiry; no sales-agent account is created. */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils;
  var form = document.getElementById('publicInquiryForm');
  var alert = document.getElementById('inquiryAlert');
  if (EQ.api.mode() === 'mock') EQ.db.init();

  function field(name) { var el = form.elements[name]; return el ? String(el.value || '').trim() : ''; }
  function numberOrNull(name) { var value = field(name); return value === '' ? null : Number(value); }
  function message(text, type) { alert.innerHTML = '<div class="alert alert-' + (type || 'danger') + ' mt-3">' + U.esc(text) + '</div>'; }

  form.addEventListener('submit', function (event) {
    event.preventDefault(); alert.innerHTML = '';
    var phone = field('phone'), email = field('email'); var budgetMin = Number(field('budgetMin')) || 0; var budgetMax = Number(field('budgetMax')) || 0;
    if (!field('name')) return message('Please enter your name.');
    if (!phone && !email) return message('Enter a phone number or email address.');
    if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return message('Please enter a valid email address.');
    if (!field('location') || !field('propertyType')) return message('Preferred location and property type are required.');
    if (!budgetMax || budgetMax < 1) return message('Enter your maximum budget.');
    if (budgetMin > budgetMax) return message('Budget minimum cannot exceed maximum.');
    if (!form.elements.consent.checked) return message('Consent is required.');

    var button = document.getElementById('submitInquiry'); U.setLoading(button, true, 'Sending…');
    EQ.api.submitInquiry({
      name: field('name'), phone: phone, email: email, propertyType: field('propertyType'), purpose: field('purpose'),
      timeline: field('timeline'), location: field('location'), propertyTitle: field('propertyTitle'), budgetMin: budgetMin,
      budgetMax: budgetMax, requiredSize: numberOrNull('requiredSize'), requiredBedrooms: numberOrNull('requiredBedrooms'),
      financingReadiness: field('financingReadiness') || 'Unknown', preferredContactTime: field('preferredContactTime'),
      notes: field('notes'), websiteUrl: field('websiteUrl'), consent: true
    }).then(function () { form.reset(); message('Your inquiry has been received. A sales agent will contact you.', 'success'); }).catch(function (err) { message(err.message || 'Unable to submit inquiry.'); }).then(function () { U.setLoading(button, false); });
  });
})();
