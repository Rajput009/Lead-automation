/* EstateIQ password recovery: request a code, then set a new password. */
(function () {
  'use strict';
  var EQ = window.EQ;
  var U = EQ.utils;
  if (EQ.api.mode() === 'mock') EQ.db.init();

  var form = document.getElementById('forgotForm');
  var alertBox = document.getElementById('forgotAlert');
  var notice = document.getElementById('forgotNotice');
  var email = document.getElementById('forgotEmail');
  var codeInput = document.getElementById('forgotCode');
  var password = document.getElementById('forgotNewPassword');
  var submit = document.getElementById('forgotSubmit');
  var codeGroup = document.getElementById('codeGroup');
  var passwordGroup = document.getElementById('passwordGroup');
  var devNote = document.getElementById('devCodeNote');
  var stepText = document.getElementById('forgotStepText');
  var step = 'request';

  function showError(message) {
    notice.hidden = true;
    alertBox.textContent = message || '';
    alertBox.classList.toggle('show', !!message);
  }
  function showNotice(message) {
    alertBox.classList.remove('show');
    alertBox.textContent = '';
    notice.textContent = message || '';
    notice.hidden = !message;
  }
  function showStep(next) {
    step = next;
    codeGroup.hidden = step === 'request';
    passwordGroup.hidden = step === 'request';
    email.readOnly = step !== 'request';
    submit.textContent = step === 'request' ? 'Send reset code' : 'Set new password';
    stepText.textContent = step === 'request'
      ? "Enter your work email to request password-reset instructions."
      : 'Enter the reset code and choose a new password.';
  }

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    showError('');
    if (step === 'request') {
      if (!email.value.trim()) { showError('Enter your work email address.'); return; }
      U.setLoading(submit, true, 'Sending code...');
      EQ.api.forgotPassword({ email: email.value.trim() }).then(function (result) {
        U.setLoading(submit, false);
        showNotice(result && result.message ? result.message : 'If that email exists, a reset code has been issued.');
        if (result && result.devCode) {
          codeInput.value = result.devCode;
          devNote.hidden = false;
          devNote.textContent = 'No email service is configured in this environment, so your code is: ' + result.devCode;
        }
        showStep('confirm');
        codeInput.focus();
      }).catch(function (err) {
        U.setLoading(submit, false);
        showError(err.message || 'The reset code could not be issued. Please try again.');
      });
      return;
    }
    if (!codeInput.value.trim()) { showError('Enter the reset code.'); return; }
    if (!password.value || password.value.length < 8) { showError('Choose a password of at least 8 characters.'); return; }
    U.setLoading(submit, true, 'Setting password...');
    EQ.api.resetPassword({ email: email.value.trim(), code: codeInput.value.trim(), newPassword: password.value }).then(function () {
      U.setLoading(submit, false);
      window.location.replace('login.html?reason=reset');
    }).catch(function (err) {
      U.setLoading(submit, false);
      showError(err.message || 'The password could not be reset. Please try again.');
    });
  });
})();
