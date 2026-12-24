import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios';

// Collecct's backend base (baked at build from NEXT_PUBLIC_API_BASE). Callers include the
// full `/api/...` path, so there is no `/api` suffix here.
const API_BASE = process.env.NEXT_PUBLIC_API_BASE || 'http://localhost:8000';

// Create axios instance
export const apiClient = axios.create({
  baseURL: API_BASE,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Track if a refresh is in progress to prevent multiple simultaneous refreshes.
let isRefreshing = false;
// A request waiting on that refresh: given the new token, or failed if the refresh failed
// (left waiting, it would spin on screen for ever).
let refreshSubscribers: { resolve: (token: string) => void; reject: (reason: unknown) => void }[] = [];

function onRefreshed(token: string) {
  refreshSubscribers.forEach((s) => s.resolve(token));
  refreshSubscribers = [];
}

function onRefreshFailed(reason: unknown) {
  refreshSubscribers.forEach((s) => s.reject(reason));
  refreshSubscribers = [];
}

// Request interceptor — add Authorization header from localStorage.
apiClient.interceptors.request.use(
  (config: InternalAxiosRequestConfig) => {
    const accessToken =
      typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;

    if (accessToken) {
      config.headers.Authorization = `Bearer ${accessToken}`;
    }

    // The JSON default above would make axios turn a file upload into JSON. Left unset, the
    // browser writes the multipart header with its boundary.
    if (config.data instanceof FormData) {
      config.headers.delete('Content-Type');
    }

    return config;
  },
  (error) => Promise.reject(error)
);

// Response interceptor — on 401, refresh the access token once and retry.
apiClient.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const originalRequest = error.config as InternalAxiosRequestConfig & {
      _retry?: boolean;
    };

    if (error.response?.status === 401 && originalRequest && !originalRequest._retry) {
      // Don't try to refresh on public auth routes — let them fail through.
      const isPublicRoute =
        originalRequest.url?.includes('/api/auth/login') ||
        originalRequest.url?.includes('/api/auth/signup') ||
        originalRequest.url?.includes('/api/auth/me') || // allow /me to fail silently
        originalRequest.url?.includes('/api/auth/refresh');

      if (isPublicRoute) {
        // If the refresh endpoint itself 401s, the session is dead — bounce to login.
        if (
          originalRequest.url?.includes('/api/auth/refresh') &&
          typeof window !== 'undefined'
        ) {
          localStorage.removeItem('access_token');
          localStorage.removeItem('refresh_token');
          window.location.href = '/auth/login';
        }
        return Promise.reject(error);
      }

      originalRequest._retry = true;

      // If a refresh is already in flight, queue this request until it resolves.
      if (isRefreshing) {
        return new Promise((resolve, reject) => {
          refreshSubscribers.push({
            resolve: (token: string) => {
              originalRequest.headers.Authorization = `Bearer ${token}`;
              resolve(apiClient(originalRequest));
            },
            reject,
          });
        });
      }

      isRefreshing = true;

      try {
        const refreshToken =
          typeof window !== 'undefined'
            ? localStorage.getItem('refresh_token')
            : null;

        if (!refreshToken) {
          throw new Error('No refresh token available');
        }

        const response = await apiClient.post('/api/auth/refresh', {
          refresh_token: refreshToken,
        });

        // Store the rotated tokens.
        localStorage.setItem('access_token', response.data.access_token);
        localStorage.setItem('refresh_token', response.data.refresh_token);

        isRefreshing = false;
        onRefreshed(response.data.access_token);

        // Retry the original request with the new token.
        originalRequest.headers.Authorization = `Bearer ${response.data.access_token}`;
        return apiClient(originalRequest);
      } catch (refreshError) {
        isRefreshing = false;
        onRefreshFailed(refreshError);

        // Sign the person out only when the server REFUSED the refresh. A refresh that could
        // not reach the server (a restart, a dropped connection) says nothing about the
        // session: keep the tokens, fail this one request, and let the next one try again.
        const refused = (refreshError as AxiosError)?.response?.status;
        if (typeof window !== 'undefined' && refused !== undefined && refused < 500) {
          localStorage.removeItem('access_token');
          localStorage.removeItem('refresh_token');
          window.location.href = '/auth/login';
        }

        return Promise.reject(refreshError);
      }
    }

    return Promise.reject(error);
  }
);

export default apiClient;
