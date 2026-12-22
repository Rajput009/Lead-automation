/* Admin team management. */
(function () {
  'use strict';
  var EQ = window.EQ, U = EQ.utils, host = EQ.app.content(), user = EQ.app.user();
  if (user.role !== 'admin') { window.location.replace('dashboard.html'); return; }
  var members = [], editing = null;

  function val(id) { var el = document.getElementById(id); return el ? String(el.value || '').trim() : ''; }
  function checked(id) { var el = document.getElementById(id); return !!el && el.checked; }
  function form(m) {
    m = m || {};
    return '<section class="card-panel mb-16"><h2 class="section-title">' + (m.id ? 'Edit team member' : 'Add team member') + '</h2><form id="teamForm" class="row g-3 mt-2"><input type="hidden" id="memberId" value="' + U.esc(m.id || '') + '">' +
      '<div class="col-md-6"><label class="form-label" for="memberName">Name</label><input class="form-control" id="memberName" required value="' + U.esc(m.name || '') + '"></div><div class="col-md-6"><label class="form-label" for="memberEmail">Email</label><input class="form-control" id="memberEmail" type="email" required value="' + U.esc(m.email || '') + '"></div>' +
      '<div class="col-md-4"><label class="form-label" for="memberRole">Role</label><select class="form-select" id="memberRole"><option value="agent"' + (m.role === 'agent' ? ' selected' : '') + '>Sales agent</option><option value="admin"' + (m.role === 'admin' ? ' selected' : '') + '>Administrator</option></select></div><div class="col-md-4"><label class="form-label" for="memberPhone">Phone</label><input class="form-control" id="memberPhone" value="' + U.esc(m.phone || '') + '"></div><div class="col-md-4"><label class="form-label" for="memberTitle">Title</label><input class="form-control" id="memberTitle" value="' + U.esc(m.title || '') + '"></div>' +
      '<div class="col-md-8"><label class="form-label" for="memberPassword">' + (m.id ? 'New password (optional)' : 'Password') + '</label><input class="form-control" id="memberPassword" type="password" minlength="8"' + (m.id ? '' : ' required') + ' autocomplete="new-password"></div><div class="col-md-4 d-flex align-items-end"><div class="form-check"><input class="form-check-input" type="checkbox" id="memberActive"' + (m.active === false ? '' : ' checked') + '><label class="form-check-label" for="memberActive">Active</label></div></div>' +
      '<div class="col-12 form-bottom-actions"><button class="btn btn-light" type="button" id="cancelMember">Cancel</button><button class="btn btn-primary" type="submit">Save member</button></div></form></section>';
  }
  function render() {
    EQ.app.setHeading('Team management', 'Admins, agents, roles and access.', 'Team');
    EQ.app.setActions('<button class="btn btn-outline-primary" type="button" id="backupButton">' + EQ.icon('download') + 'Download backup</button><button class="btn btn-outline-secondary" type="button" id="restoreButton">' + EQ.icon('upload') + 'Restore backup</button><button class="btn btn-primary" type="button" id="addMember">' + EQ.icon('person-plus-fill') + 'Add team member</button>');
    var backup = document.getElementById('backupButton');
    if (backup) backup.addEventListener('click', function () {
      var btn = this;
      U.setLoading(btn, true, 'Preparing...');
      EQ.api.downloadBackup().then(function (blob) {
        U.setLoading(btn, false);
        var url = URL.createObjectURL(blob);
        var link = document.createElement('a');
        link.href = url;
        link.download = 'estateiq-backup.sqlite3';
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
        U.toast('Backup downloaded.', 'success');
      }).catch(function (err) {
        U.setLoading(btn, false);
        U.toast(err.message || 'Backup failed.', 'danger');
      });
    });
    var restore = document.getElementById('restoreButton');
    if (restore) {
      var restoreInput = document.getElementById('restoreBackupInput');
      if (!restoreInput) {
        restoreInput = document.createElement('input');
        restoreInput.id = 'restoreBackupInput';
        restoreInput.type = 'file';
        restoreInput.accept = '.sqlite3,.sqlite,.db';
        restoreInput.style.display = 'none';
        document.body.appendChild(restoreInput);
      }
      restore.addEventListener('click', function () { restoreInput.click(); });
      restoreInput.onchange = function () {
        var file = restoreInput.files && restoreInput.files[0];
        restoreInput.value = '';
        if (!file) return;
        if (!window.confirm('Restore "' + file.name + '"? This replaces the current database with the backup.')) return;
        U.setLoading(restore, true, 'Restoring...');
        EQ.api.restoreBackup(file).then(function () {
          U.setLoading(restore, false);
          U.toast('Backup restored. Reloading...', 'success');
          setTimeout(function () { window.location.reload(); }, 900);
        }).catch(function (err) {
          U.setLoading(restore, false);
          U.toast(err.message || 'Restore failed.', 'danger');
        });
      };
    }
    host.innerHTML = (editing ? form(editing === true ? {} : editing) : '') + '<section class="card-panel table-card"><div class="table-responsive"><table class="table data-table"><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Contact</th><th>Status</th><th><span class="visually-hidden">Actions</span></th></tr></thead><tbody>' + members.map(function (m) {
      return '<tr><td><strong>' + U.esc(m.name) + '</strong><small class="d-block text-muted">' + U.esc(m.title || '') + '</small></td><td>' + U.esc(m.email) + '</td><td>' + (m.role === 'admin' ? 'Administrator' : 'Sales agent') + '</td><td>' + U.esc(m.phone || '') + '</td><td><span class="pill ' + (m.active === false ? 'pill-gray' : 'pill-green') + '">' + (m.active === false ? 'Inactive' : 'Active') + '</span></td><td><div class="d-flex gap-1"><button class="btn btn-light btn-sm" type="button" data-edit="' + U.esc(m.id) + '">Edit</button><button class="btn btn-light btn-sm" type="button" data-toggle="' + U.esc(m.id) + '" data-active="' + (m.active === false ? 'true' : 'false') + '">' + (m.active === false ? 'Activate' : 'Deactivate') + '</button></div></td></tr>';
    }).join('') + '</tbody></table></div></section>';
    var add = document.getElementById('addMember'); if (add) add.addEventListener('click', function () { editing = true; render(); });
    var cancel = document.getElementById('cancelMember'); if (cancel) cancel.addEventListener('click', function () { editing = null; render(); });
    var f = document.getElementById('teamForm'); if (f) f.addEventListener('submit', save);
    U.qsa('[data-edit]', host).forEach(function (b) { b.addEventListener('click', function () { editing = members.find(function (x) { return x.id === b.dataset.edit; }) || true; render(); }); });
    U.qsa('[data-toggle]', host).forEach(function (b) { b.addEventListener('click', function () { update(b.dataset.toggle, { active: b.dataset.active === 'true' }); }); });
  }
  function payload() { return { name: val('memberName'), email: val('memberEmail'), role: val('memberRole'), phone: val('memberPhone'), title: val('memberTitle'), active: checked('memberActive') }; }
  function save(event) {
    event.preventDefault(); var id = val('memberId'); var data = payload(); var password = val('memberPassword'); if (password) data[id ? 'newPassword' : 'password'] = password;
    var operation = id ? EQ.api.updateTeamMember(id, data) : EQ.api.saveTeamMember(data);
    operation.then(function () { editing = null; U.toast('Team member saved.', 'success'); return EQ.auth.refresh().then(reload); }).catch(function (err) { U.toast(err.message, 'danger'); });
  }
  function update(id, patch) { EQ.api.updateTeamMember(id, patch).then(reload).catch(function (err) { U.toast(err.message, 'danger'); }); }
  function reload() { return EQ.api.getTeam().then(function (rows) { members = rows; render(); }); }
  reload().catch(function (err) { host.innerHTML = '<div class="card-panel">' + U.emptyState({ title: 'Team could not load', text: err.message }) + '</div>'; });
})();
