import type { HealthData, MeData, StatsData } from './auth/types';

// Set EXPO_PUBLIC_API_BASE for local emulator tests. Release builds use the real server.
export const API_BASE = process.env.EXPO_PUBLIC_API_BASE || 'https://panel.deizzen.net/api';

// Every request must settle: a slow or hung network never blocks the UI.
const DEFAULT_TIMEOUT_MS = 15000;

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, message: string, detail = '') {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

async function request<T>(path: string, init: RequestInit = {}, token?: string, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (token) headers.Authorization = `Bearer ${token}`;
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const timeout = new Promise<never>((_, reject) => {
      timer = setTimeout(() => {
        try {
          controller.abort();
        } catch {
          // ignore
        }
        reject(new ApiError(0, 'timeout', `No answer within ${timeoutMs / 1000}s`));
      }, timeoutMs);
    });
    const res = await Promise.race([
      fetch(`${API_BASE}${path}`, { ...init, headers, signal: controller.signal }),
      timeout,
    ]);
    let data: unknown = null;
    try {
      data = await Promise.race([res.json(), timeout]);
    } catch (err) {
      if (err instanceof ApiError) throw err;
      data = null;
    }
    if (!res.ok) {
      const obj = data && typeof data === 'object' ? (data as { error?: unknown; detail?: unknown }) : {};
      throw new ApiError(res.status, obj.error ? String(obj.error) : 'server_error', obj.detail ? String(obj.detail) : '');
    }
    if (data && typeof data === 'object' && 'error' in data) {
      const obj = data as { error: unknown; detail?: unknown };
      throw new ApiError(res.status, String(obj.error), obj.detail ? String(obj.detail) : '');
    }
    return data as T;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    // Keep the underlying reason (e.g. 'Network request failed') so the
    // error screen can show why a request failed instead of a generic text.
    const reason = err instanceof Error ? err.message : String(err);
    throw new ApiError(0, 'offline', reason);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

export function describeApiError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 0) {
      if (err.message === 'timeout') return `The server did not answer in time. Try again in a moment. (${err.detail})`;
      return `Cannot reach the panel. If the Deizzen VPN is on, turn it off and try again — the panel cannot be reached through your own tunnel. (${err.detail})`;
    }
    if (err.status >= 500) return 'The server had a problem. Try again in a moment.';
    switch (err.message) {
      case 'no_active_plan':
        return 'Your trial has ended. Choose a plan to create an account.';
      case 'trial_limit':
        return 'You have used your trial accounts: one SSH and one Trojan, VLESS or VMess.';
      case 'limit_reached':
        return 'You reached the account limit for your plan.';
      case 'protocol_not_in_plan':
        return 'Your plan does not include this protocol.';
      case 'username_taken':
        return 'That username is already used. Choose another one.';
      case 'code_used':
        return 'That M-Pesa code was already sent.';
      case 'confirm_required':
        return 'Confirm first.';
      case 'admin_only':
        return 'Admin only. Link your Telegram owner account in Profile.';
      case 'account_blocked':
        return 'This account is blocked. Contact @deizzen.';
      case 'not_your_account':
        return 'This account belongs to another user.';
      case 'account_not_found':
        return 'Account not found.';
      case 'speedtest_busy':
        return err.detail || 'A speed test is already running. Try again in a minute.';
      case 'order_closed':
        return 'This order is already closed.';
      case 'not_signed_in':
        return 'Your sign-in ended. Log in again.';
      case 'rate_limited':
        return 'Too many tries. Wait a few minutes and try again.';
    }
    if (err.detail) return err.detail;
    if (err.status === 403) return 'You cannot do that.';
    return 'The server could not complete the request. Try again.';
  }
  return 'No internet or server problem. Check your connection and try again.';
}

export function apiGet<T = any>(path: string, token: string): Promise<T> {
  return request<T>(path, {}, token);
}

export function apiPost<T = any>(path: string, body: Record<string, unknown>, token: string): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body) }, token);
}

export interface AuthResult {
  token: string;
  me: MeData;
}

export type HomeData = {
  me: MeData & { plan_state: PlanState; is_admin: boolean; timezone: string; linked?: boolean; approved?: boolean; app_username?: string };
  health: HealthData | null;
  stats: StatsData | null;
  unread: number;
  server: { domain: string; server_message: string };
  maintenance: boolean;
  protocols: { key: string; label: string }[];
  plans: Plan[];
  is_admin?: boolean;
  chat_unread?: number;
};

export type PlanState = {
  mode: 'none' | 'trial' | 'paid' | 'admin';
  plan_name: string;
  days_left: number;
  expires_at: string | null;
  trial: { granted: boolean; ssh_used: boolean; xray_used: boolean; ends_at: string | null; ended: boolean };
  limits: { max_days: number; quota_gb: number; max_devices: number; speed_mbps: number; max_accounts: number };
  allowed_protocols: string[];
  owned: number;
  slots_left: number;
  subscription: null | { id: number; status: string; plan_key: string; plan_label: string; days: number; access: string; xray_proto: string; expires_at: string | null; days_left: number; terms_accepted: boolean };
};

export type Plan = { key: string; group: 'starter' | 'full'; label: string; days: number; amount: number };

export function fetchHealth(): Promise<HealthData> {
  return request<HealthData>('/health');
}

export function fetchMe(token: string): Promise<MeData> {
  return request<MeData>('/me', {}, token);
}

export function fetchStats(token: string): Promise<StatsData> {
  return request<StatsData>('/stats', {}, token);
}

export function fetchUnread(token: string): Promise<{ unread: number }> {
  return request<{ unread: number }>('/notifications/unread', {}, token);
}

export function appSignup(username: string, password: string): Promise<AuthResult> {
  return request<AuthResult>('/app/signup', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  });
}

export function appLogin(username: string, password: string): Promise<AuthResult> {
  return request<AuthResult>('/app/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  });
}

export function appLogout(token: string): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>('/app/logout', { method: 'POST', body: '{}' }, token, 5000);
}

export function updateProfileName(token: string, name: string): Promise<{ me: MeData }> {
  return request<{ me: MeData }>('/app/profile', { method: 'POST', body: JSON.stringify({ name }) }, token);
}

export function importAppId(token: string, appId: string): Promise<{ me: MeData }> {
  return request<{ me: MeData }>('/app/import', { method: 'POST', body: JSON.stringify({ app_id: appId }) }, token);
}

export function revokeToken(token: string): Promise<{ revoked: boolean }> {
  return request<{ revoked: boolean }>('/pair/revoke', { method: 'POST', body: '{}' }, token, 5000);
}

export function registerPushToken(
  authToken: string,
  pushToken: string,
  deviceId: string,
  platform: string,
): Promise<{ ok: boolean; devices: number }> {
  return request<{ ok: boolean; devices: number }>(
    '/app/push/register',
    { method: 'POST', body: JSON.stringify({ token: pushToken, device_id: deviceId, platform }) },
    authToken,
  );
}

export function unregisterPushToken(
  authToken: string,
  pushToken: string,
  deviceId = '',
): Promise<{ ok: boolean; devices: number }> {
  return request<{ ok: boolean; devices: number }>(
    '/app/push/unregister',
    { method: 'POST', body: JSON.stringify({ token: pushToken, device_id: deviceId }) },
    authToken,
    6000,
  );
}

// Community foundation
export type CommunityPost = {
  id: number;
  author_name: string;
  author_id: number | null;
  text: string;
  created_at: string;
  like_count: number;
  comment_count: number;
  liked: boolean;
};

export type CommunityComment = {
  id: number;
  author_name: string;
  author_id: number | null;
  text: string;
  created_at: string;
};

export function fetchCommunityFeed(token: string, before?: number): Promise<{ posts: CommunityPost[] }> {
  const q = before ? `?before=${before}` : '';
  return apiGet<{ posts: CommunityPost[] }>(`/app/community/feed${q}`, token);
}

export function createCommunityPost(token: string, text: string, opts?: { media_id?: number }): Promise<{ ok: boolean; id: number }> {
  return apiPost<{ ok: boolean; id: number }>('/app/community/posts', opts?.media_id ? { text, media_id: opts.media_id } : { text }, token);
}

export function toggleCommunityLike(token: string, postId: number): Promise<{ ok: boolean; liked: boolean; like_count: number }> {
  return apiPost<{ ok: boolean; liked: boolean; like_count: number }>(`/app/community/posts/${postId}/like`, {}, token);
}

export function fetchCommunityComments(token: string, postId: number): Promise<{ comments: CommunityComment[] }> {
  return apiGet<{ comments: CommunityComment[] }>(`/app/community/posts/${postId}/comments`, token);
}

export function createCommunityComment(token: string, postId: number, text: string): Promise<{ ok: boolean; id: number }> {
  return apiPost<{ ok: boolean; id: number }>(`/app/community/posts/${postId}/comments`, { text }, token);
}

// Pulse: posts with photos, delete, report, admin moderation.
export type PulseMedia = { id: number; mime: string; bytes: number };

export type PulsePost = CommunityPost & {
  mine: boolean;
  media: PulseMedia | null;
};

export function fetchPulseFeed(token: string, before?: number): Promise<{ posts: PulsePost[] }> {
  const q = before ? `?before=${before}` : '';
  return apiGet<{ posts: PulsePost[] }>(`/app/pulse${q}`, token);
}

export function deleteCommunityPost(token: string, postId: number): Promise<{ ok: boolean }> {
  return apiPost<{ ok: boolean }>(`/app/community/posts/${postId}/delete`, {}, token);
}

export function reportCommunityPost(token: string, postId: number, reason: string): Promise<{ ok: boolean }> {
  return apiPost<{ ok: boolean }>(`/app/community/posts/${postId}/report`, { reason }, token);
}

export async function uploadPulseMedia(token: string, uri: string, mime: string, fileName: string): Promise<{ media_id: number }> {
  const res = await fetch(`${API_BASE}/app/media`, {
    method: 'POST',
    headers: { 'Content-Type': mime, 'X-File-Name': fileName, Authorization: `Bearer ${token}` },
    body: await (await fetch(uri)).blob(),
  });
  if (!res.ok) {
    const obj = await res.json().catch(() => ({}));
    throw new ApiError(res.status, obj.error ? String(obj.error) : 'server_error', obj.detail ? String(obj.detail) : '');
  }
  return res.json();
}

// People / presence
export type Person = {
  id: number;
  username: string;
  display_name: string;
  bio: string;
  avatar_url: string;
  online: boolean;
  last_seen: string | null;
  show_online: boolean;
  is_me: boolean;
  post_count?: number;
};

export function fetchPeople(token: string, q = '', offset = 0): Promise<{ people: Person[]; online_now: Person[]; recent: Person[]; total: number; has_more: boolean }> {
  const params = new URLSearchParams();
  if (q) params.set('q', q);
  if (offset) params.set('offset', String(offset));
  const qs = params.toString() ? `?${params.toString()}` : '';
  return apiGet(`/app/people${qs}`, token);
}

export function fetchPublicProfile(token: string, id: number): Promise<{ profile: Person }> {
  return apiGet(`/app/users/${id}/profile`, token);
}

export function updateCommunityProfile(token: string, body: Record<string, unknown>): Promise<{ ok: boolean }> {
  return apiPost('/app/profile/community', body, token);
}

// Direct messages
export type DmConversation = {
  id: number;
  kind: string;
  title: string;
  updated_at: string;
  other_user: { id: number | null; username: string; display_name: string; online: boolean; last_seen: string | null } | null;
  last_message: { id: number; text: string; sender_id: number; created_at: string; mine: boolean } | null;
  unread: number;
  muted: boolean;
  pinned: boolean;
  archived: boolean;
  wallpaper: string;
  theme: string;
};

export type DmMessage = {
  id: number;
  conversation_id: number;
  sender_id: number;
  text: string;
  kind: string;
  created_at: string;
  deleted: boolean;
  edited: boolean;
  mine: boolean;
  reply_to_id: number | null;
  reactions: Record<string, number[]>;
  delivery_status: string;
};

export function fetchConversations(token: string): Promise<{ conversations: DmConversation[] }> {
  return apiGet('/app/conversations', token);
}

export function startConversation(token: string, userId: number): Promise<{ ok: boolean; conversation_id: number }> {
  return apiPost('/app/conversations', { user_id: userId }, token);
}

export function fetchDmMessages(token: string, convId: number, after?: number): Promise<{ messages: DmMessage[]; latest_id: number }> {
  const q = after ? `?after=${after}` : '';
  return apiGet(`/app/conversations/${convId}/messages${q}`, token);
}

export function sendDmMessage(token: string, convId: number, text: string, replyToId?: number): Promise<{ ok: boolean; message: DmMessage }> {
  return apiPost(`/app/conversations/${convId}/messages`, { text, reply_to_id: replyToId ?? null }, token);
}

export function markDmRead(token: string, convId: number, lastId?: number): Promise<{ ok: boolean; last_read_id: number }> {
  return apiPost(`/app/conversations/${convId}/read`, { last_id: lastId ?? null }, token);
}

export function updateConversationPrefs(token: string, convId: number, body: Record<string, unknown>): Promise<{ ok: boolean }> {
  return apiPost(`/app/conversations/${convId}/prefs`, body, token);
}

export function deleteDmMessage(token: string, msgId: number): Promise<{ ok: boolean }> {
  return apiPost(`/app/dm/${msgId}/delete`, {}, token);
}
