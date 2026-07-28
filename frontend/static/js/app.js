// Global fetch guard: if any API call comes back 401 (expired or stale session
// cookie), send the user to the login page instead of failing silently in the
// console. Loaded in <head> before page scripts so it wraps every fetch.
(function () {
  const orig = window.fetch;
  window.fetch = async function (...args) {
    const resp = await orig.apply(this, args);
    if (resp.status === 401) {
      window.location = '/web/login';
    }
    return resp;
  };
})();
