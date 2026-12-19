import axios from 'axios';

export const API_BASE_URL: string = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

const api = axios.create({
  baseURL: API_BASE_URL,
});

// Проверка срока действия JWT (без криптографии): позволяет обновить access-токен
// один раз ДО отправки пачки параллельных запросов и избежать шторма 401 в консоли.
function isJwtExpiringSoon(token: string, skewSeconds = 15): boolean {
  try {
    const parts = token.split('.');
    if (parts.length !== 3) return false;
    const base64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, '=');
    const payload = JSON.parse(atob(padded)) as { exp?: number };
    if (typeof payload.exp !== 'number') return false;
    return payload.exp * 1000 <= Date.now() + skewSeconds * 1000;
  } catch {
    return false;
  }
}

let refreshInFlight: Promise<string> | null = null;
let redirectingToLogin = false;

const redirectToLoginOnce = () => {
  localStorage.removeItem('access_token');
  localStorage.removeItem('refresh_token');
  if (!redirectingToLogin && window.location.pathname !== '/login') {
    redirectingToLogin = true;
    window.location.href = '/login';
  }
};

const refreshAccessToken = (): Promise<string> => {
  const refresh = localStorage.getItem('refresh_token');
  if (!refresh) {
    return Promise.reject(new Error('Missing refresh token'));
  }
  if (!refreshInFlight) {
    refreshInFlight = axios
      .post(`${API_BASE_URL}/auth/token/refresh/`, { refresh })
      .then((response) => {
        const { access, refresh: nextRefresh } = response.data;
        localStorage.setItem('access_token', access);
        if (nextRefresh) localStorage.setItem('refresh_token', nextRefresh);
        return access as string;
      })
      .finally(() => { refreshInFlight = null; });
  }
  return refreshInFlight;
};

// Request interceptor for JWT (proactive refresh avoids parallel 401 storms)
api.interceptors.request.use(async (config) => {
  const url = String(config.url || '');
  const isAuthBypass = url.includes('/auth/token/') || url.includes('/auth/logout/');
  let token = localStorage.getItem('access_token');
  if (token && !isAuthBypass && isJwtExpiringSoon(token) && localStorage.getItem('refresh_token')) {
    try {
      token = await refreshAccessToken();
    } catch {
      redirectToLoginOnce();
      token = null;
    }
  }
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

/** Выход: сервер аннулирует refresh-токен, чтобы им нельзя было воспользоваться после выхода. */
export async function serverLogout(): Promise<void> {
  const refresh = localStorage.getItem('refresh_token');
  if (!refresh || !localStorage.getItem('access_token')) return;
  try {
    await api.post('/auth/logout/', { refresh });
  } catch {
    // сеть недоступна или токен уже истёк — локальный выход всё равно выполняется
  }
}

// Response interceptor for refresh token
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;
    const isLogout = String(originalRequest?.url || '').includes('/auth/logout/');
    if (error.response?.status === 401 && originalRequest && !originalRequest._retry && !isLogout && localStorage.getItem('refresh_token')) {
      originalRequest._retry = true;
      try {
        const access = await refreshAccessToken();
        originalRequest.headers.Authorization = `Bearer ${access}`;
        return api(originalRequest);
      } catch (refreshError) {
        redirectToLoginOnce();
        return Promise.reject(refreshError);
      }
    }
    return Promise.reject(error);
  }
);

/** Загружает все страницы постраничного списка DRF (PAGE_SIZE на сервере — 50). */
export async function fetchAllPages<T = unknown>(url: string): Promise<T[]> {
  let res = await api.get(url);
  if (Array.isArray(res.data)) return res.data;
  let items: T[] = Array.isArray(res.data?.results) ? res.data.results : [];
  while (res.data?.next) {
    res = await api.get(res.data.next);
    items = items.concat(Array.isArray(res.data?.results) ? res.data.results : []);
  }
  return items;
}

/** Скачивает файл с авторизацией (прямые ссылки на /media/ права доступа не проверяют). */
export async function downloadFile(url: string, fallbackName = 'file'): Promise<void> {
  const res = await api.get(url, { responseType: 'blob' });
  const disposition: string = res.headers['content-disposition'] || '';
  const utfName = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  const plainName = disposition.match(/filename="?([^";]+)"?/i);
  const name = utfName ? decodeURIComponent(utfName[1]) : plainName ? plainName[1] : fallbackName;

  const blobUrl = URL.createObjectURL(res.data);
  const link = document.createElement('a');
  link.href = blobUrl;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(blobUrl);
}

export default api;
