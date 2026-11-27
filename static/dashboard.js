(() => {
  const root = document.documentElement;
  const csrf = document.querySelector('meta[name="csrf-token"]')?.content || '';
  const toastContainer = document.getElementById('toastContainer');

  const sidebar = document.getElementById('sidebar');
  const sidebarToggle = document.getElementById('sidebarToggle');
  const mobileSidebarToggle = document.getElementById('mobileSidebarToggle');
  const sidebarBackdrop = document.getElementById('sidebarBackdrop');
  const mobileBreakpoint = 900;

  function isMobile() {
    return window.innerWidth <= mobileBreakpoint;
  }

  function syncSidebarAria() {
    const collapsed = root.dataset.sidebar === 'collapsed';
    const mobileOpen = root.dataset.sidebarMobile === 'open';
    sidebarToggle?.setAttribute('aria-expanded', String(!collapsed));
    sidebarToggle?.setAttribute('aria-label', collapsed ? 'توسيع القائمة الجانبية' : 'طي القائمة الجانبية');
    sidebarToggle?.setAttribute('title', collapsed ? 'توسيع القائمة' : 'طي القائمة');
    mobileSidebarToggle?.setAttribute('aria-expanded', String(mobileOpen));
    mobileSidebarToggle?.setAttribute('aria-label', mobileOpen ? 'إغلاق القائمة' : 'فتح القائمة');
  }

  function setDesktopSidebar(collapsed) {
    if (collapsed) root.dataset.sidebar = 'collapsed';
    else delete root.dataset.sidebar;
    try {
      localStorage.setItem('supcloud.sidebar', collapsed ? 'collapsed' : 'expanded');
    } catch (_) {}
    syncSidebarAria();
  }

  function setMobileSidebar(open) {
    if (open) root.dataset.sidebarMobile = 'open';
    else delete root.dataset.sidebarMobile;
    syncSidebarAria();
  }

  sidebarToggle?.addEventListener('click', () => {
    setDesktopSidebar(root.dataset.sidebar !== 'collapsed');
  });
  mobileSidebarToggle?.addEventListener('click', () => {
    setMobileSidebar(root.dataset.sidebarMobile !== 'open');
  });
  sidebarBackdrop?.addEventListener('click', () => setMobileSidebar(false));
  sidebar?.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', () => {
      if (isMobile()) setMobileSidebar(false);
    });
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && root.dataset.sidebarMobile === 'open') {
      setMobileSidebar(false);
      mobileSidebarToggle?.focus();
    }
  });
  window.addEventListener('resize', () => {
    if (!isMobile()) setMobileSidebar(false);
  });
  syncSidebarAria();

  function toast(message, type = 'info') {
    if (!toastContainer) return;
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = message;
    toastContainer.appendChild(el);
    setTimeout(() => el.classList.add('show'), 10);
    setTimeout(() => {
      el.classList.remove('show');
      setTimeout(() => el.remove(), 250);
    }, 3500);
  }

  async function submitAsync(form) {
    const button = form.querySelector('button[type="submit"], button:not([type])');
    const old = button?.textContent;
    if (button) {
      button.disabled = true;
      button.textContent = 'جارٍ الإدراج...';
    }
    try {
      const response = await fetch(form.action, {
        method: (form.method || 'POST').toUpperCase(),
        headers: {
          'X-Requested-With': 'XMLHttpRequest',
          'Accept': 'application/json',
          'X-CSRF-Token': csrf,
        },
        body: new FormData(form),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.message || `HTTP ${response.status}`);
      toast(data.message || 'تم تنفيذ الطلب', 'success');
      const targetId = form.dataset.resultTarget;
      if (targetId) {
        const target = document.getElementById(targetId);
        if (target) {
          target.classList.remove('ok', 'fail');
          target.classList.add(data.ok === false ? 'fail' : 'ok');
          const lines = Array.isArray(data.results)
            ? data.results.map((row) => `${row.probe}: ${row.ok ? 'OK' : row.category}${row.http_code ? ` · HTTP ${row.http_code}` : ''} · ${row.duration_ms}ms`)
            : [];
          target.replaceChildren();
          const strong = document.createElement('strong');
          strong.textContent = data.message || 'تم تنفيذ التشخيص';
          target.appendChild(strong);
          if (lines.length) {
            const span = document.createElement('span');
            span.textContent = lines.join(' | ');
            target.appendChild(span);
          }
        }
      }
      if (form.dataset.noReload !== '1') {
        setTimeout(() => window.location.reload(), 900);
      } else if (button) {
        button.disabled = false;
        button.textContent = old;
      }
    } catch (error) {
      toast(error.message || 'فشل الطلب', 'error');
      if (button) {
        button.disabled = false;
        button.textContent = old;
      }
    }
  }

  document.addEventListener('submit', (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const confirmText = form.dataset.confirm;
    if (confirmText && !window.confirm(confirmText)) {
      event.preventDefault();
      return;
    }
    if (form.classList.contains('js-async-form')) {
      event.preventDefault();
      submitAsync(form);
    }
  });

  const projectSearch = document.getElementById('projectSearch');
  const projectState = document.getElementById('projectStateFilter');
  function filterProjects() {
    const query = (projectSearch?.value || '').trim().toLowerCase();
    const state = projectState?.value || 'all';
    document.querySelectorAll('[data-project-card]').forEach((card) => {
      const haystack = (card.dataset.search || '').toLowerCase();
      const matchesQuery = !query || haystack.includes(query);
      const matchesState = state === 'all' || card.dataset.state === state;
      card.hidden = !(matchesQuery && matchesState);
    });
  }
  projectSearch?.addEventListener('input', filterProjects);
  projectState?.addEventListener('change', filterProjects);

  const initialType = document.querySelector('[data-probe-type]');
  function syncInitialFields() {
    const type = initialType?.value || 'rest_table';
    document.querySelectorAll('[data-initial-field]').forEach((el) => {
      el.hidden = el.dataset.initialField !== type;
    });
  }
  initialType?.addEventListener('change', syncInitialFields);
  syncInitialFields();

  const probeType = document.querySelector('[data-probe-form-type]');
  function syncProbeFields() {
    const type = probeType?.value || 'rest_table';
    document.querySelectorAll('[data-probe-fields]').forEach((el) => {
      el.hidden = el.dataset.probeFields !== type;
    });
  }
  probeType?.addEventListener('change', syncProbeFields);
  syncProbeFields();
})();
