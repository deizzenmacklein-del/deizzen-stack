import { useCallback, useEffect, useRef, useState } from 'react';
import { revokeToken } from '../api';
import { clearToken, loadToken, saveToken } from './tokenStore';

export interface AuthState {
  loading: boolean;
  token: string | null;
  // True when the saved sign-in could not be read. The app shows an error
  // with Retry. It does not start a new pairing.
  readError: boolean;
}

export function useAuth() {
  const [state, setState] = useState<AuthState>({ loading: true, token: null, readError: false });
  const runId = useRef(0);

  const restore = useCallback(async () => {
    const id = ++runId.current;
    setState((prev) => ({ loading: true, token: prev.token, readError: false }));
    try {
      const token = await loadToken();
      if (id === runId.current) setState({ loading: false, token, readError: false });
    } catch {
      if (id === runId.current) setState({ loading: false, token: null, readError: true });
    }
  }, []);

  useEffect(() => {
    restore();
    return () => {
      runId.current++;
    };
  }, [restore]);

  const retryRead = useCallback(() => {
    restore();
  }, [restore]);

  // Saves the token on this phone first. If saving fails, the promise rejects
  // and the sign-in screen shows the error with Retry (no new pairing code).
  const signIn = useCallback(async (token: string) => {
    await saveToken(token);
    runId.current++;
    setState({ loading: false, token, readError: false });
  }, []);

  const signOut = useCallback(async () => {
    const current = state.token;
    runId.current++;
    setState({ loading: false, token: null, readError: false });
    await clearToken();
    if (current) {
      try {
        await revokeToken(current);
      } catch {
        // token is already gone from this phone
      }
    }
  }, [state.token]);

  return { state, signIn, signOut, retryRead };
}
