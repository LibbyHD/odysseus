// Version dropdown for Libby. Lists the builds in versions.json.
// Choosing a different version does not switch anything: switching the live Libby needs Matthew's explicit go.
(function () {
  var select = document.getElementById('libby-version');
  var status = document.getElementById('libby-version-status');
  if (!select) return;

  fetch('/static/libby/versions.json', { cache: 'no-store' })
    .then(function (r) { return r.json(); })
    .then(function (data) {
      select.innerHTML = '';
      (data.versions || []).forEach(function (v) {
        var opt = document.createElement('option');
        opt.value = v.id;
        opt.textContent = v.label + (v.id === data.current ? ' (running)' : '');
        if (v.id === data.current) opt.selected = true;
        select.appendChild(opt);
      });
      if (status) status.textContent = data.note || '';
    })
    .catch(function () {
      select.innerHTML = '<option>Version list unavailable</option>';
    });

  select.addEventListener('change', function () {
    var running = select.options[select.selectedIndex] && select.options[select.selectedIndex].textContent.indexOf('(running)') !== -1;
    if (status) {
      status.textContent = running
        ? 'This is the running version.'
        : 'Switching to this version needs Matthew\'s explicit go. Nothing has changed.';
    }
    select.value = select.options[select.selectedIndex].value;
  });
})();
