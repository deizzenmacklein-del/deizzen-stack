import * as SecureStore from 'expo-secure-store';

const TOKEN_KEY = 'deizzen_token';

// Secure store calls must settle. A failure is reported to the caller, so the
// app can show an error and Retry instead of silently starting pairing again.
export class TokenStoreError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'TokenStoreError';
  }
}

function withTimeout<T>(work: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new TokenStoreError('secure store timeout')), ms);
    work.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (err) => {
        clearTimeout(timer);
        reject(err instanceof TokenStoreError ? err : new TokenStoreError('secure store failed'));
      },
    );
  });
}

const SAVE_TIMEOUT_MS = 8000;
const READ_TIMEOUT_MS = 6000;
const CLEAR_TIMEOUT_MS = 3000;

function isValidToken(token: unknown): token is string {
  return typeof token === 'string' && token.length > 0 && !/\s/.test(token);
}

export async function saveToken(token: string): Promise<void> {
  if (!isValidToken(token)) throw new TokenStoreError('bad token');
  try {
    await withTimeout(SecureStore.setItemAsync(TOKEN_KEY, token), SAVE_TIMEOUT_MS);
  } catch (err) {
    throw err instanceof TokenStoreError ? err : new TokenStoreError('secure store save failed');
  }
}

// Returns null only when no token is saved. A read error or timeout is thrown
// so the app does not treat it as "signed out".
export async function loadToken(): Promise<string | null> {
  let token: string | null = null;
  try {
    token = await withTimeout(SecureStore.getItemAsync(TOKEN_KEY), READ_TIMEOUT_MS);
  } catch (err) {
    throw err instanceof TokenStoreError ? err : new TokenStoreError('secure store read failed');
  }
  if (token === null || token === undefined) return null;
  if (!isValidToken(token)) throw new TokenStoreError('saved token is not valid');
  return token;
}

export async function clearToken(): Promise<void> {
  try {
    await withTimeout(SecureStore.deleteItemAsync(TOKEN_KEY), CLEAR_TIMEOUT_MS);
  } catch {
    // nothing to clear
  }
}
