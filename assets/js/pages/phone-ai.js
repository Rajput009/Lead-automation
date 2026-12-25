(function (EQ) {
  'use strict';
  const names = {retell:'Retell AI', elevenlabs:'ElevenLabs', openai:'OpenAI Realtime'};
  function reviewList(host, lead) {
    const box = document.createElement('section');
    host.after(box);
    const esc = EQ.utils.esc;
    let stamp;
    return async function load() {
      const rows = await EQ.api.phoneReviews(lead.id);
      const next = JSON.stringify(rows.map(r => [r.id,r.revision]));
      if (stamp === next || !rows.length) return;
      stamp = next;
      box.className = 'card-panel mb-16';
      const target = EQ.utils.param('review');
      box.innerHTML = '<h2 class="section-title">Call reviews</h2>';
      for (const r of rows) {
        const item = document.createElement('details');
        box.append(item);
        item.className = 'mt-3';
        item.open = target === r.id || (!target && !r.reviewedAt && r === rows[0]);
        item.innerHTML = '<summary>' + (r.missed ? 'Recovery · ' : '') + esc(r.status) + ' · ' +
          esc(EQ.utils.formatDate(r.finishedAt)) + (r.duration != null ? ' · ' + r.duration + 's' : '') +
          (r.reviewedAt ? (r.taskId ? ' · Task created' : ' · Reviewed') : ' · Needs review') + '</summary>';
        if (r.reviewedAt) {
          const p = document.createElement('p');
          p.textContent = r.summary + (r.taskId ? ' — ' + r.title : '');
          item.append(p);
          continue;
        }
        const form = document.createElement('form');
        item.append(form);
        form.innerHTML = `<p class="field-help mt-2">${r.source === 'AI' ? esc(names[r.provider]) + ' draft · verify details' : 'Carrier report'} · No automatic outreach</p>
          <label class="d-block form-label">Call summary<textarea class="form-control" rows="3" name="summary" required maxlength="1500"></textarea></label>
          <label class="d-block form-label">Suggested follow-up<input class="form-control" name="title" maxlength="200"></label>
          <div class="row g-2">
            <label class="col-md-5 form-label">Task type<select class="form-select" name="kind"><option>Call</option><option>Site Visit</option><option>General</option><option>Escalation</option></select></label>
            <label class="col-md-7 form-label">Due (local time)<input type="datetime-local" class="form-control" name="due"></label>
          </div>
          <div class="d-flex flex-wrap gap-2 mt-2">
            <button class="btn btn-primary" value="task">Approve and create task</button>
            <button class="btn btn-light" value="note">Save summary only</button>
          </div><div class="text-danger" role="alert"></div>`;
        const fields = form.elements;
        fields.summary.value = r.summary;
        fields.title.value = r.title;
        fields.kind.value = r.kind;
        const due = new Date(Date.now() + (r.missed ? 2 : 24) * 3600000);
        fields.due.value = new Date(due - due.getTimezoneOffset() * 60000).toISOString().slice(0,16);
        form.onsubmit = async e => {
          e.preventDefault();
          const createTask = e.submitter?.value === 'task';
          const buttons = form.querySelectorAll('button');
          buttons.forEach(b => b.disabled = true);
          try {
            await EQ.api.phoneReviews(lead.id, r.id, {revision:r.revision,createTask,
              summary:fields.summary.value, title:fields.title.value, kind:fields.kind.value,
              dueAt:fields.due.value ? new Date(fields.due.value).toISOString() : null});
            location.reload();
          } catch (err) {
            form.querySelector('[role=alert]').textContent = err.message;
            buttons.forEach(b => b.disabled = false);
          }
        };
      }
      if (target) box.querySelector('details[open]')?.scrollIntoView({block:'nearest'});
    };
  }

  EQ.aiPhone = function (lead) {
    const host = document.getElementById('aiPhone');
    if (host.refresh) return setTimeout(host.refresh, 0);
    host.innerHTML = `<section class="card-panel mb-16">
      <div class="section-heading"><h2 class="section-title">AI phone call</h2><span class="pill pill-gray">Twilio</span></div>
      <p class="field-help">Request a viewing time. The recipient can choose AI, a person or opt out.</p>
      <p data-status role="status"></p>
      <div class="field-help mb-2" data-sync></div>
      <button class="btn btn-light mb-2" data-sync-now hidden>Check Twilio status</button>
      <details class="mb-3">
        <summary>Provider health and staff tests</summary>
        <p class="field-help">Checks account and agent access. Verify two-way audio separately on a staff call.</p>
        <button class="btn btn-light" data-health>Check providers</button>
        <div class="mt-2" data-report role="status"></div>
        <p class="field-help" data-eligibility></p>
        <div data-tests></div>
      </details>
      <form hidden>
        <label class="form-label" for="phoneProvider">Voice provider</label>
        <select class="form-select mb-2" id="phoneProvider"></select>
        <label class="form-label" for="phoneEvidence">When and how did they agree to an AI callback?</label>
        <input class="form-control mb-2" required maxlength="300" id="phoneEvidence">
        <button class="btn btn-primary" value="normal">Review call</button>
        <button class="btn btn-light" data-test value="test" hidden>Review staff test</button>
      </form>
      <div data-actions hidden>
        <button class="btn btn-primary" data-action="transfer">Transfer to my phone</button>
        <button class="btn btn-light" data-action="end">End call</button>
        <button class="btn btn-light" data-action="opt_out">Opt out and end</button>
      </div>
      <div role="alert" class="text-danger"></div>
      <button class="btn btn-link" data-refresh>Refresh status</button>
    </section>`;
    const loadReviews = reviewList(host, lead);
    const find = selector => host.querySelector(selector);
    const form = find('form'), provider = find('select'), evidence = find('input');
    const status = find('[data-status]'), error = find('[role=alert]'), actions = find('[data-actions]');
    let data, active, timer, busy = false, key;
    let checks;
    function showTests() {
      if (!data) return;
      const allowed = data.testAllowed && !active;
      const healthy = checks?.twilio === 'Available' && checks[provider.value] === 'Available';
      find('[data-test]').hidden = !allowed || !healthy;
      find('[data-eligibility]').textContent = !data.testAllowed ?
        'Staff tests require an eligible lead and two approved staff numbers.' :
        active ? 'Wait for the active call to finish.' : healthy ?
          'Enter permission details below and choose Review staff test.' :
          'Check providers and select an available provider to enable staff testing.';
      const tests = find('[data-tests]');
      tests.replaceChildren();
      for (const id of Object.keys(names)) {
        const call = data.calls.find(c => c.test && c.provider === id);
        const row = document.createElement('div');
        row.className = 'mb-2';
        row.textContent = names[id] + ' · ' + (call ? call.status + ' · ' +
          (call.verdict || 'Unverified') : 'No staff test');
        if (call?.finishedAt && !call.verdict && !data.reason) {
          for (const verdict of ['Audio passed', 'Audio failed']) {
            if (verdict === 'Audio passed' && !['Connected','Ended','Transferred'].includes(call.status)) continue;
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'btn btn-sm btn-light ms-1';
            button.textContent = verdict;
            button.onclick = () => {
              if (confirm('Record “' + verdict + '” for the latest ' + names[id] + ' test?'))
                submit(() => EQ.api.voiceCheck(lead.id, call.id, verdict));
            };
            row.append(button);
          }
        }
        tests.append(row);
      }
    }
    provider.onchange = showTests;
    find('[data-health]').onclick = () => submit(async () => {
      const report = find('[data-report]');
      checks = null;
      report.textContent = 'Checking provider access…';
      try {
        const result = await EQ.api.voiceHealth();
        checks = result.providers;
        report.textContent = 'Checked ' + new Date(result.checkedAt).toLocaleTimeString();
        for (const [id, label] of Object.entries({twilio:'Twilio', ...names})) {
          const row = document.createElement('div');
          row.textContent = label + ' · ' + checks[id];
          report.append(row);
        }
      } catch (e) { report.textContent = 'Health checks unavailable.'; throw e; }
    });
    find('[data-sync-now]').onclick = () => submit(() => EQ.api.voiceCheck(lead.id, active.id));
    async function refresh() {
      clearTimeout(timer);
      if (!host.isConnected || busy || host.closest('[hidden]')) return;
      try {
        data = await EQ.api.voice(lead.id);
        active = data.calls.find(c => !c.finishedAt);
        const last = active || data.calls.find(c => c.provider);
        const reason = data.reason || (!data.providers?.length ? 'No AI phone providers enabled.' : '');
        status.textContent = active ? (names[active.provider] || 'Twilio') + ' · ' + active.status :
          [last && 'Last call · ' + last.status, reason || lead.phone + ' · Transfer to ' + data.agentPhone].filter(Boolean).join(' — ');
        form.hidden = !!active || !!reason;
        actions.hidden = active?.status !== 'AI session' || !!data.reason;
        if (!provider.options.length) (data.providers || []).forEach(id => provider.add(new Option(names[id],id)));
        const latest = active || data.calls[0];
        find('[data-sync]').textContent = latest?.check ?
          latest.check + ' · ' + new Date(latest.checkedAt).toLocaleTimeString() : '';
        find('[data-sync-now]').hidden = !active || !!data.reason;
        showTests();
        if (active) timer = setTimeout(refresh, 2500);
        else await loadReviews();
      } catch (e) { error.textContent = e.message; }
    }
    async function submit(fn) {
      if (busy) return;
      busy = true;
      clearTimeout(timer);
      error.textContent = '';
      host.querySelectorAll('button').forEach(b => b.disabled = true);
      try { await fn(); }
      catch (e) { error.textContent = e.message; }
      finally {
        busy = false;
        host.querySelectorAll('button').forEach(b => b.disabled = false);
        refresh();
      }
    }
    form.onsubmit = event => {
      event.preventDefault();
      const staffTest = event.submitter?.value === 'test';
      if (!evidence.value.trim() || !confirm('Place a real ' + names[provider.value] +
          (staffTest ? ' staff test call to ' : ' viewing call to ') +
          lead.phone + '? Human transfers ring ' + data.agentPhone + '. Carrier and AI charges apply.')) return;
      key ||= crypto.randomUUID();
      submit(async () => {
        await EQ.api.voice(lead.id, {staffTest, provider:provider.value, agentPhone:data.agentPhone,
          leadPhone:lead.phone, evidence:evidence.value.trim(), requestId:key});
        key = null;
        evidence.value = '';
      });
    };
    actions.onclick = e => {
      const action = e.target.dataset.action;
      if (action && active && confirm(e.target.textContent + '?'))
        submit(() => EQ.api.phoneAction(lead.id, active.id, action));
    };
    host.refresh = find('[data-refresh]').onclick = refresh;
    setTimeout(refresh, 0);
  };
})(window.EQ);
