/* EstateIQ sign-in page interactions */
(function () {
  'use strict';
  var EQ = window.EQ;
  var U = EQ.utils;
  if (EQ.api.mode() === 'mock') EQ.db.init();
  var existing = EQ.auth.current();
  if (existing) window.location.replace(existing.role === 'admin' ? 'pages/dashboard.html' : 'pages/agent-dashboard.html');

  var form = document.getElementById('loginForm');
  var alertBox = document.getElementById('loginAlert');
  var email = document.getElementById('email');
  var password = document.getElementById('password');
  var submit = document.getElementById('loginSubmit');
  var rememberMe = document.getElementById('rememberMe');

  function showError(message) {
    alertBox.textContent = message;
    alertBox.classList.add('show');
  }
  function clearError() { alertBox.textContent = ''; alertBox.classList.remove('show'); }
  function destination(user) { window.location.href = user.role === 'admin' ? 'pages/dashboard.html' : 'pages/agent-dashboard.html'; }

  U.qsa('[data-demo]').forEach(function (button) {
    button.addEventListener('click', function () {
      var account = EQ.CONFIG.demoAccounts.find(function (x) { return x.role === button.dataset.demo; });
      if (!account) return;
      email.value = account.email;
      password.value = account.password;
      clearError();
      email.focus();
    });
  });

  document.getElementById('togglePassword').addEventListener('click', function () {
    var visible = password.type === 'text';
    password.type = visible ? 'password' : 'text';
    this.setAttribute('aria-label', visible ? 'Show password' : 'Hide password');
  });

  var forgot = U.qs('a[href="#demo-accounts"]');
  if (forgot) forgot.addEventListener('click', function (event) {
    event.preventDefault();
    showError('Password recovery is not connected in this frontend prototype. Use a demo account below or ask your administrator.');
  });

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    clearError();
    if (!email.value.trim() || !password.value) {
      showError('Enter your email address and password to continue.');
      return;
    }
    U.setLoading(submit, true, 'Signing in...');
    EQ.auth.login(email.value, password.value, !!(rememberMe && rememberMe.checked)).then(destination).catch(function (err) {
      U.setLoading(submit, false);
      showError(err.message || 'Unable to sign in. Please try again.');
    });
  });
})();
