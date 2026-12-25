/* Interactive call rehearsal. The server owns the script and session state. */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils;
  var scenarios = {
    answer: 'Confirm identity and continue', wrong_person: 'Wrong person', busy: 'Busy',
    no_answer: 'No answer', voicemail: 'Voicemail', decline: 'Decline', stop: 'Opt out',
    human: 'Ask for an agent', callback: 'Request callback', end: 'End simulation'
  };

  function setup(lead, owner, consents) {
    var consent = consents.find(function (row) { return row.channel === 'Call'; });
    var reason = lead.doNotContact ? 'Do Not Contact is active.' :
      !consent || consent.status !== 'Granted' ? 'Record Call consent to start a simulation.' :
      !lead.phone ? 'Add a phone number to the lead profile.' : '';
    if (reason) return '<p>' + reason + '</p><a class="section-link" href="?id=' +
      encodeURIComponent(lead.id) + '&amp;section=consent">Contact &amp; consent</a>';
    var language = lead.preferredLanguage === 'Urdu' ? 'Urdu' :
      lead.preferredLanguage === 'English/Urdu' ? 'Roman Urdu' : 'English';
    return '<p>' + U.esc(lead.name) + ' · ' + U.esc(lead.phone) + ' · ' + U.esc(owner) + '</p>' +
      '<p class="field-help">' + U.esc(lead.propertyType) + ' · ' + U.esc(lead.location) +
      ' · ' + U.formatBudget(lead.budgetMin, lead.budgetMax) + '</p>' +
      '<form id="startCall" class="row g-3"><div class="col-md-6"><label class="form-label d-block">Purpose' +
      '<select class="form-select" id="callPurpose"><option>Viewing</option><option>Qualification</option><option>Follow-up</option></select></label></div>' +
      '<div class="col-md-6"><label class="form-label d-block">Language<select class="form-select" id="callLanguage">' +
      ['English', 'Urdu', 'Roman Urdu'].map(function (name) {
        return '<option' + (language === name ? ' selected' : '') + '>' + name + '</option>';
      }).join('') + '</select></label></div><div class="col-12"><label class="form-label d-block">Callback request or permission reference' +
      '<input class="form-control" required maxlength="500" id="callEvidence" placeholder="Email requesting a callback"></label></div>' +
      '<div><button class="btn btn-primary">Start simulation</button></div></form>';
  }

  function transcript(call) {
    return call.transcript.map(function (turn) {
      return '<div class="border-top py-2"><strong>' + U.esc(turn.speaker) + '</strong>' +
        '<p class="mb-0" dir="auto" style="overflow-wrap:anywhere">' + U.esc(turn.text) + '</p></div>';
    }).join('');
  }

  function conversation(call) {
    var greeting = call.state === 'greeting';
    var choices = greeting ? ['answer', 'wrong_person', 'no_answer', 'busy', 'voicemail'] : ['human', 'callback'];
    return '<p class="field-help">' + U.esc(call.purpose) + ' · ' + U.esc(call.language) + '</p>' +
      transcript(call) + '<h3 class="section-title mt-3">Customer response</h3>' +
      (greeting ? '' : '<form id="callReply"><textarea class="form-control mb-2" aria-label="Customer response" maxlength="1000" required rows="3"></textarea>' +
        '<button class="btn btn-primary btn-sm">Reply</button></form>') +
      '<div class="d-flex flex-wrap gap-2 mt-2">' + choices.concat(['decline', 'stop', 'end']).map(function (action) {
        return '<button class="btn btn-sm ' + (action === 'answer' ? 'btn-primary' : 'btn-light') +
          '" data-turn="' + action + '">' + scenarios[action] + '</button>';
      }).join('') + '</div>';
  }

  function review(call, blocked) {
    var canTask = !blocked && !['Opted out', 'Wrong recipient', 'Declined', 'Contact blocked'].includes(call.outcome);
    return '<h3 class="section-title">' + U.esc(call.outcome) + ' · ' + call.seconds + 's</h3>' +
      transcript(call) + '<form id="reviewCall"><label class="form-label d-block mt-2">Summary' +
      '<textarea class="form-control" required rows="3" maxlength="1500">' + U.esc(call.summary) + '</textarea></label>' +
      (canTask ? '<label class="d-block mb-3"><input type="checkbox" id="callTask"> Create an internal task due in 24 hours</label>' : '') +
      '<button class="btn btn-primary">Save review</button></form>';
  }

  EQ.voicePanel = function (lead, reload) {
    var host = document.getElementById('voicePanel');
    var key = crypto.randomUUID();
    var pending = false;
    function refresh() {
      if (!host.isConnected || host.parentElement.hidden) return;
      EQ.api.voice(lead.id).then(function (data) {
        if (!host.isConnected) return;
        var last = data.calls[0];
        var active = last && !last.finishedAt;
        var status = last ? U.esc(last.status) + (last.duration == null ? '' : ' · ' + last.duration + 's') : '';
        host.innerHTML = '<section class="card-panel mb-16"><div class="section-heading"><div>' +
          '<h2 class="section-title">Call lead</h2><p class="section-subtitle" role="status">' +
          (active ? status : U.esc(data.reason || 'Twilio rings you first. Press 1 to connect the lead.')) +
          '</p></div><button type="button" class="btn btn-primary btn-sm" id="dialLead"' +
          (active || data.reason ? ' disabled' : '') + '>Call lead</button></div>' +
          (last && !active ? '<div class="field-help">Last call · ' + status + ' · ' + U.esc(U.formatDateTime(last.startedAt)) + '</div>' : '') +
          (active && last.status === 'Unconfirmed' ? '<p>Check the Twilio call log before retrying.</p>' : '') +
          '<div role="alert" class="text-danger" id="voiceError"></div></section>';
        if (active) {
          pending = true;
          setTimeout(refresh, 2500);
          return;
        }
        if (pending) {
          reload();
          return;
        }
        var button = host.querySelector('#dialLead');
        button.onclick = function () {
          button.disabled = true;
          U.confirm({ title: 'Place a phone call?', message: 'Twilio will ring your phone ' + data.agentPhone +
            '. Press 1 to connect to ' + lead.name + ' at ' + lead.phone + '. Call charges may apply.',
            confirmText: 'Call my phone' }).then(function (approved) {
            if (!approved) { button.disabled = false; return; }
            EQ.api.voice(lead.id, { requestId: key, agentPhone: data.agentPhone, leadPhone: lead.phone })
              .then(reload).catch(function (error) {
                button.disabled = false;
                host.querySelector('#voiceError').textContent = error.message;
              });
          });
        };
      }).catch(function (error) {
        host.textContent = error.message;
        if (pending) setTimeout(refresh, 5000);
      });
    }
    host.textContent = 'Checking calling availability…';
    refresh();
  };

  EQ.callPanel = function (lead, owner, consents, reload) {
    var panel = document.getElementById('callsPanel');
    var key = crypto.randomUUID();
    panel.textContent = 'Loading simulations…';
    function render(calls) {
      var current = calls.find(function (call) { return call.state === 'greeting' || call.state === 'conversation'; });
      var pending = calls.find(function (call) { return call.state === 'ended'; });
      var content = current ? conversation(current) : pending ? review(pending, lead.doNotContact) : setup(lead, owner, consents);
      panel.innerHTML = '<section class="card-panel mb-16"><h2 class="section-title">AI call simulation</h2>' +
        '<p class="section-subtitle">Text practice only. No phone call is placed. Simulated opt-outs leave real consent unchanged.</p>' +
        content + '<p class="text-danger mt-2" role="alert" id="callError"></p></section>' +
        (calls.length ? '<section class="card-panel"><h2 class="section-title">Call history</h2>' +
          calls.map(function (call) {
            return '<details class="border-top py-2"><summary>' + U.esc(call.outcome || 'In progress') +
              ' · ' + U.esc(call.purpose) + ' · ' + U.esc(U.formatDateTime(call.startedAt)) + '</summary>' +
              '<p>' + U.esc(call.summary) + '</p><small>' + U.esc(call.language) + ' · ' + call.seconds + 's · ' +
              U.esc(call.evidence) + (call.taskId ? ' · Task created' : '') + '</small>' + transcript(call) + '</details>';
          }).join('') + '</section>' : '');
      function submit(payload, call, operation) {
        var controls = U.qsa('button', panel);
        controls.forEach(function (button) { button.disabled = true; });
        if (call) payload.revision = call.revision;
        EQ.api.calls(lead.id, payload, call && call.id, operation).then(reload).catch(function (error) {
          controls.forEach(function (button) { button.disabled = false; });
          panel.querySelector('#callError').textContent = error.message;
        });
      }
      var start = panel.querySelector('#startCall');
      if (start) start.onsubmit = function (event) {
        event.preventDefault();
        submit({ mode: 'simulation', requestId: key, purpose: start.querySelector('#callPurpose').value,
          language: start.querySelector('#callLanguage').value, evidence: start.querySelector('#callEvidence').value });
      };
      U.qsa('[data-turn]', panel).forEach(function (button) {
        button.onclick = function () { submit({ action: button.dataset.turn }, current, 'turn'); };
      });
      var reply = panel.querySelector('#callReply');
      if (reply) reply.onsubmit = function (event) {
        event.preventDefault();
        submit({ action: 'reply', text: reply.querySelector('textarea').value }, current, 'turn');
      };
      var form = panel.querySelector('#reviewCall');
      if (form) form.onsubmit = function (event) {
        event.preventDefault();
        var task = form.querySelector('#callTask');
        submit({ summary: form.querySelector('textarea').value, createTask: !!task && task.checked }, pending, 'review');
      };
    }
    EQ.api.calls(lead.id).then(render).catch(function (error) { panel.textContent = error.message; });
  };
})();
