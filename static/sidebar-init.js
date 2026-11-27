(() => {
  try {
    if (localStorage.getItem('supcloud.sidebar') === 'collapsed') {
      document.documentElement.dataset.sidebar = 'collapsed';
    }
  } catch (_) {
    // Storage can be unavailable in hardened/private browser contexts.
  }
})();
