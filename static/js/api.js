const API = (() => {
  const TOKEN_KEY = 'ut_auth_token';

  function getToken() {
    return sessionStorage.getItem(TOKEN_KEY) || '';
  }

  function setToken(token) {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  }

  async function request(url, options = {}) {
    const headers = Object.assign({}, options.headers || {});
    const token = getToken();
    if (token) headers['Authorization'] = `Bearer ${token}`;
    if (options.json !== undefined) {
      headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(options.json);
      delete options.json;
    }

    const res = await fetch(url, {
      ...options,
      headers,
      credentials: 'same-origin',
    });

    if (res.status === 401 && !url.includes('/api/auth/login')) {
      setToken('');
      if (window.onUnauthorized) window.onUnauthorized();
      const err = new Error('انتهت الجلسة، يرجى تسجيل الدخول مجدداً');
      err.status = 401;
      throw err;
    }

    const contentType = res.headers.get('content-type') || '';
    if (!res.ok) {
      let msg = `خطأ في الطلب (${res.status})`;
      if (contentType.includes('application/json')) {
        try {
          const data = await res.json();
          msg = data.detail || data.message || msg;
        } catch (_) {}
      }
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }

    if (contentType.includes('application/json')) {
      return res.json();
    }
    return res;
  }

  function qs(params = {}) {
    const sp = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) {
        sp.set(k, String(v));
      }
    });
    const str = sp.toString();
    return str ? `?${str}` : '';
  }

  return {
    getToken,
    setToken,
    get: (url) => request(url, { method: 'GET' }),
    post: (url, json) => request(url, { method: 'POST', json }),
    put: (url, json) => request(url, { method: 'PUT', json }),
    del: (url) => request(url, { method: 'DELETE' }),
    upload: (url, formData) => request(url, { method: 'POST', body: formData }),
    download: async (url, fallbackName, method = 'GET') => {
      const headers = {};
      const token = getToken();
      if (token) headers['Authorization'] = `Bearer ${token}`;
      const res = await fetch(url, { method, headers, credentials: 'same-origin' });
      if (!res.ok) {
        let msg = `تعذر التحميل (${res.status})`;
        try {
          const d = await res.json();
          if (d.detail) msg = d.detail;
        } catch (_) {}
        throw new Error(msg);
      }
      const blob = await res.blob();
      const cd = res.headers.get('content-disposition') || '';
      let fname = fallbackName;
      const m = cd.match(/filename="?([^"]+)"?/i);
      if (m && m[1]) fname = m[1];
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = fname;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => {
        URL.revokeObjectURL(a.href);
        a.remove();
      }, 100);
      return fname;
    },
    qs,
  };
})();
