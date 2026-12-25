/* Public customer inquiry; no sales-agent account is created. */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils;
  var form = document.getElementById('publicInquiryForm');
  var alert = document.getElementById('inquiryAlert');

  function field(name) { var el = form.elements[name]; return el ? String(el.value || '').trim() : ''; }
  function numberOrNull(name) { var value = field(name); return value === '' ? null : Number(value); }
  function message(text, type) {
    alert.innerHTML = '<div class="alert alert-' + (type || 'danger') + ' mt-3">' + U.esc(text) + '</div>';
    alert.focus({ preventScroll: true });
    alert.scrollIntoView({ block: 'center' });
  }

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
    }).then(function () {
      form.reset();
      form.hidden = true;
      document.querySelector('.auth-intro p').hidden = true;
      message('Inquiry received. A sales agent will contact you.', 'success');
      var again = document.createElement('button');
      again.className = 'btn btn-outline-primary';
      again.textContent = 'Submit another inquiry';
      again.onclick = function () {
        alert.replaceChildren();
        form.hidden = false;
        document.querySelector('.auth-intro p').hidden = false;
        form.elements.namedItem('name').focus();
      };
      alert.appendChild(again);
    }).catch(function (err) {
      message(err.message || 'Unable to submit inquiry.');
    }).finally(function () { U.setLoading(button, false); });
  });
})();
