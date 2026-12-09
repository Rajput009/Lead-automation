/* EstateIQ registration page interactions */
(function () {
  'use strict';
  var EQ = window.EQ;
  var U = EQ.utils;
  if (EQ.api.mode() === 'mock') EQ.db.init();
  var existing = EQ.auth.current();
  if (existing) window.location.replace(existing.role === 'admin' ? 'pages/dashboard.html' : 'pages/agent-dashboard.html');

  var form = document.getElementById('registerForm');
  var alertBox = document.getElementById('registerAlert');
  var password = document.getElementById('password');
  var strength = document.getElementById('passwordStrength');
  var submit = document.getElementById('registerSubmit');

  function showError(message) { alertBox.textContent = message; alertBox.classList.add('show'); }
  function clearError() { alertBox.textContent = ''; alertBox.classList.remove('show'); }

  password.addEventListener('input', function () {
    var value = password.value;
    var score = 0;
    if (value.length >= 8) score++;
    if (/[A-Z]/.test(value) && /[a-z]/.test(value)) score++;
    if (/\d/.test(value)) score++;
    if (/[^A-Za-z0-9]/.test(value)) score++;
    var widths = ['0%', '28%', '52%', '76%', '100%'];
    var colors = ['#e35d65', '#e35d65', '#eca33f', '#69b57b', '#21a778'];
    strength.style.width = widths[score];
    strength.style.background = colors[score];
  });

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    clearError();
    var name = document.getElementById('name').value.trim();
    var email = document.getElementById('email').value.trim();
    var phone = document.getElementById('phone').value.trim();
    var confirm = document.getElementById('confirmPassword').value;
    if (name.length < 2) return showError('Please enter your full name.');
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return showError('Enter a valid email address.');
    if (password.value.length < 8) return showError('Your password must be at least 8 characters.');
    if (password.value !== confirm) return showError('The passwords do not match.');
    if (!document.getElementById('terms').checked) return showError('Please confirm the local demo data notice to continue.');
    U.setLoading(submit, true, 'Creating account...');
    EQ.auth.register({ name: name, email: email, phone: phone, password: password.value }).then(function () {
      window.location.href = 'pages/agent-dashboard.html';
    }).catch(function (err) {
      U.setLoading(submit, false);
      showError(err.message || 'Unable to create this account. Please try again.');
    });
  });
})();
