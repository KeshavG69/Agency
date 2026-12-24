import { create } from 'zustand';
import axios from 'axios';
import apiClient from '@/lib/api/client';
import { User, LoginCredentials, SignupData } from '@/lib/types';
import { authApi } from '@/lib/api/auth';
import { useConnectionStore } from '@/lib/stores/connectionStore';
import { useUiStore } from '@/lib/stores/uiStore';
import { useToastStore } from '@/lib/stores/toastStore';

/**
 * What a sign-in / sign-up failure may SAY on screen. A 4xx carries our own message
 * ("Invalid email or password"); anything else is a server fault whose text is not for users —
 * it can carry hostnames or stack detail — so it gets a fixed sentence instead.
 */
function authErrorMessage(error: any, fallback: string): string {
  const status = error?.response?.status;
  const detail = error?.response?.data?.detail;
  if (typeof detail === 'string' && typeof status === 'number' && status >= 400 && status < 500) {
    return detail;
  }
  if (!error?.response) return "Can't reach the server. Check your connection and try again.";
  return fallback;
}

/**
 * Trade the refresh token for new tokens. "denied" means the server refused it (the session is
 * really over); "unreachable" means the server did not answer, which says nothing about the
 * session. A bare axios call, so the API client's own 401 handling does not run on top of this.
 */
async function refreshTokens(): Promise<'ok' | 'denied' | 'unreachable'> {
  const refreshToken = typeof window !== 'undefined' ? localStorage.getItem('refresh_token') : null;
  if (!refreshToken) return 'denied';
  try {
    const res = await axios.post(`${apiClient.defaults.baseURL}/api/auth/refresh`, { refresh_token: refreshToken });
    localStorage.setItem('access_token', res.data.access_token);
    localStorage.setItem('refresh_token', res.data.refresh_token);
    return 'ok';
  } catch (error: any) {
    const status: number | undefined = error?.response?.status;
    return status !== undefined && status < 500 ? 'denied' : 'unreachable';
  }
}

interface SignupResult {
  email: string;
  message: string;
  requires_verification: boolean;
}

interface AuthState {
  user: User | null;
  isLoading: boolean;
  error: string | null;
  isInitializing: boolean;
  // The server is not answering (restarting, or the network dropped). Not a sign-out.
  serverUnreachable: boolean;

  // Actions
  login: (
    credentials:
      | LoginCredentials
      | { access_token: string; refresh_token: string; user: User }
  ) => Promise<void>;
  signup: (data: SignupData) => Promise<SignupResult>;
  logout: () => Promise<void>;
  fetchUser: () => Promise<void>;
  initializeAuth: () => Promise<void>;
  clearError: () => void;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  user: null,
  isLoading: false,
  error: null,
  isInitializing: true,
  serverUnreachable: false,

  login: async (credentials) => {
    try {
      set({ isLoading: true, error: null });

      // Support both email/password login and direct token login (email verify / invite accept).
      let response;
      if ('access_token' in credentials) {
        response = credentials;
      } else {
        response = await authApi.login(credentials);
      }

      localStorage.setItem('access_token', response.access_token);
      localStorage.setItem('refresh_token', response.refresh_token);

      set({ user: response.user, isLoading: false });
    } catch (error: any) {
      set({
        error: authErrorMessage(error, 'Sign-in is temporarily unavailable. Please try again in a moment.'),
        isLoading: false,
      });
      throw error;
    }
  },

  signup: async (data) => {
    try {
      set({ isLoading: true, error: null });
      const response = await authApi.signup(data);
      // No auto-login — the user must verify their email first.
      set({ isLoading: false });
      return response;
    } catch (error: any) {
      set({
        error: authErrorMessage(error, "Couldn't create your account. Please try again."),
        isLoading: false,
      });
      throw error;
    }
  },

  logout: async () => {
    try {
      await authApi.logout();
    } catch (error) {
      console.error('Logout error:', error);
    } finally {
      localStorage.removeItem('access_token');
      localStorage.removeItem('refresh_token');
      // Clear cached connection + UI state so neither leaks to the next user on this browser.
      try {
        useConnectionStore.getState().reset();
        useUiStore.getState().reset();
        useToastStore.getState().clear();
      } catch {
        /* store not ready — ignore */
      }
      set({ user: null });
    }
  },

  fetchUser: async () => {
    // Only the server saying "you are not signed in" signs a person out. A server that is
    // restarting, a dropped connection or a 5xx is not that: the tokens are still good, so keep
    // trying until it answers. (It used to sign people out on any failed request.)
    const wait = (attempt: number) => new Promise((r) => setTimeout(r, Math.min(1000 * 2 ** attempt, 8000)));
    let refreshed = false;
    for (let attempt = 0; ; attempt++) {
      try {
        const user = await authApi.getCurrentUser();
        set({ user, serverUnreachable: false });
        return;
      } catch (error: any) {
        const status: number | undefined = error?.response?.status;
        if (status === 401 && !refreshed) {
          // The access token lasts 30 minutes. Before giving up, trade the refresh token for a
          // new one, the same way every other request does.
          const got = await refreshTokens();
          if (got === 'ok') {
            refreshed = true;
            continue;
          }
          if (got === 'unreachable') {
            set({ serverUnreachable: true });
            await wait(attempt);
            continue;
          }
        }
        if (status !== undefined && status < 500) {
          if (status !== 401) console.error('Failed to fetch user:', error);
          set({ user: null, serverUnreachable: false });
          return;
        }
        set({ serverUnreachable: true });
        await wait(attempt);
      }
    }
  },

  initializeAuth: async () => {
    set({ isInitializing: true });
    try {
      const accessToken =
        typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;

      if (accessToken) {
        await get().fetchUser();
      } else {
        set({ user: null });
      }
    } finally {
      set({ isInitializing: false });
    }
  },

  clearError: () => set({ error: null }),
}));
