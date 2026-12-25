/* EstateIQ sign-in page interactions */
(function () {
  'use strict';
  var EQ = window.EQ;
  var U = EQ.utils;
  var existing = EQ.auth.current();
  if (existing) window.location.replace(existing.role === 'admin' ? 'pages/dashboard.html' : 'pages/agent-dashboard.html');

  var form = document.getElementById('loginForm');
  var alertBox = document.getElementById('loginAlert');
  var email = document.getElementById('email');
  var password = document.getElementById('password');
  var submit = document.getElementById('loginSubmit');
  var rememberMe = document.getElementById('rememberMe');

  function showError(message) {
    alertBox.classList.remove('auth-alert-success');
    alertBox.textContent = message;
    alertBox.classList.add('show');
  }
  function clearError() { alertBox.classList.remove('auth-alert-success'); alertBox.textContent = ''; alertBox.classList.remove('show'); }
  // Explain silent session bounces (expired token or signed out elsewhere).
  var reason = new URLSearchParams(window.location.search).get('reason');
  if (reason === 'session') {
    showError('Your session ended or is no longer valid for this workspace. Please sign in again.');
  } else if (reason === 'reset') {
    alertBox.textContent = 'Password updated — sign in with your new password.';
    alertBox.classList.add('show', 'auth-alert-success');
  }
  function destination(user) { window.location.href = user.role === 'admin' ? 'pages/dashboard.html' : 'pages/agent-dashboard.html'; }

  U.qsa('[data-demo]').forEach(function (button) {
    button.insertAdjacentHTML('afterbegin', EQ.icon(button.dataset.demo === 'admin' ? 'people' : 'person-lines-fill'));
    button.addEventListener('click', function () {
      var account = EQ.CONFIG.demoAccounts.find(function (x) { return x.role === button.dataset.demo; });
      if (!account) return;
      password.type = 'password';
      document.getElementById('togglePassword').setAttribute('aria-label', 'Show password');
      email.value = account.email;
      password.value = account.password;
      clearError();
      form.requestSubmit();
    });
  });

  document.getElementById('togglePassword').addEventListener('click', function () {
    var visible = password.type === 'text';
    password.type = visible ? 'password' : 'text';
    this.setAttribute('aria-label', visible ? 'Show password' : 'Hide password');
  });

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    clearError();
    if (!email.value.trim() || !password.value) {
      showError('Enter your email address and password to continue.');
      return;
    }
    if (submit.disabled) return;
    U.qsa('[data-demo]').forEach(function (button) { button.disabled = true; });
    U.setLoading(submit, true, 'Signing in...');
    EQ.auth.login(email.value, password.value, !!(rememberMe && rememberMe.checked)).then(destination).catch(function (err) {
      U.setLoading(submit, false);
      U.qsa('[data-demo]').forEach(function (button) { button.disabled = false; });
      showError(err.message || 'Unable to sign in. Please try again.');
    });
  });
})();
