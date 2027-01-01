import React, { useCallback, useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import * as Clipboard from 'expo-clipboard';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import QRCode from 'react-native-qrcode-svg';
import {
  apiGet,
  apiPost,
  describeApiError,
  HomeData,
  PlanState,
} from '../api';
import { useToast } from '../components/Toast';
import {
  Btn,
  BtnRow,
  Busy,
  Card,
  Chips,
  confirm,
  Empty,
  ErrorLine,
  Input,
  Notice,
  Row,
  Screen,
  Title,
} from '../components/Kit';
import { useTheme, F } from '../theme';

export type AccountSummary = {
  id: number;
  username: string;
  protocol: string;
  label: string;
  status: string;
  created_at: string | null;
  expires_at: string | null;
  days_left: number;
  quota_bytes: number;
  used_bytes: number;
  device_limit: number;
  rate_limit_kbps: number;
};

export type AccountDetail = AccountSummary & {
  host: string;
  server_message: string;
  online: boolean | null;
  live_devices: number | null;
  password?: string;
  payloads: { label: string; value: string }[];
  links: { label: string; value: string }[];
  link?: string;
  credential?: string;
  qr_payload: string;
  receipt_text: string;
  history: { ts: string; action: string; status: string; detail: string | null }[];
  requests: { id: number; kind: string; days: number; gb: number; status: string; created_at: string }[];
  max_speed_mbps?: number;
  admin_view?: boolean;
  owner?: string;
};

export function gb(bytes: number): string {
  if (!bytes) return 'Unlimited';
  return `${(bytes / (1024 ** 3)).toFixed(2).replace(/\.00$/, '')} GB`;
}

function statusColor(status: string, theme: ReturnType<typeof useTheme>): string {
  if (status === 'active') return theme.green;
  if (status === 'suspended') return '#FFB454';
  if (status === 'expired') return theme.red;
  return theme.textDim;
}

const FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'on', label: 'On' },
  { key: 'off', label: 'Off' },
  { key: 'ssh', label: 'SSH' },
  { key: 'xray', label: 'Xray' },
];

export function AccountsScreen({
  topInset,
  token,
  isAdmin,
  reloadKey,
  onOpen,
}: {
  topInset: number;
  token: string;
  isAdmin: boolean;
  reloadKey: number;
  onOpen: (id: number) => void;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const k2 = makeK2(theme);
  const [accounts, setAccounts] = useState<AccountSummary[]>([]);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('all');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiGet<{ accounts: AccountSummary[] }>('/app/accounts', token);
      setAccounts(res.accounts || []);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    load();
  }, [load, reloadKey, tick]);

  const filtered = accounts.filter((a) => {
    const q = search.trim().toLowerCase();
    if (q && !a.username.toLowerCase().includes(q) && !a.protocol.includes(q)) return false;
    if (filter === 'all') return true;
    if (filter === 'on') return a.status === 'active';
    if (filter === 'off') return a.status !== 'active';
    if (filter === 'ssh') return a.protocol === 'ssh';
    return a.protocol !== 'ssh';
  });

  return (
    <Screen topInset={topInset} title={isAdmin ? 'Accounts' : 'My Accounts'} right={<Btn kind="small" label="Refresh" onPress={() => setTick((t) => t + 1)} icon="refresh" />}>
      <Input label="Search" value={search} onChangeText={setSearch} placeholder="Username or protocol" />
      <Chips options={FILTERS} value={filter} onChange={setFilter} />
      {error ? <ErrorLine message={error} /> : null}
      {loading && !accounts.length ? <Busy /> : null}
      {!loading && !filtered.length && !error ? <Empty text="No accounts yet. Tap + to create one." /> : null}
      {filtered.map((a) => (
        <Pressable key={a.id} onPress={() => onOpen(a.id)} accessibilityRole="button" accessibilityLabel={`Open ${a.username}`}>
          <Card contentStyle={{ padding: 13 }}>
            <View style={styles.itemRow}>
              <View style={{ flex: 1 }}>
                <Text style={styles.itemName}>{a.username}</Text>
                <Text style={styles.itemSub}>
                  {a.label} · {a.status === 'active' ? 'On' : a.status} · {a.days_left} days left
                </Text>
                <Text style={styles.itemSub}>
                  Data: {gb(a.used_bytes)} / {gb(a.quota_bytes)}
                  {a.protocol === 'ssh' ? ` · ${a.device_limit || '∞'} devices` : ''}
                </Text>
              </View>
              <View style={[styles.dot, { backgroundColor: statusColor(a.status, theme) }]} />
              <MaterialCommunityIcons name="chevron-right" size={22} color={theme.textDim} />
            </View>
          </Card>
        </Pressable>
      ))}
    </Screen>
  );
}

export function AccountDetailScreen({
  topInset,
  token,
  accountId,
  isAdmin = false,
  onBack,
  onChanged,
}: {
  topInset: number;
  token: string;
  accountId: number;
  isAdmin?: boolean;
  onBack: () => void;
  onChanged: () => void;
}) {
  const theme = useTheme();
  const k2 = makeK2(theme);
  const { show } = useToast();
  const [acct, setAcct] = useState<AccountDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState('');
  const [showQr, setShowQr] = useState(false);
  const [pw, setPw] = useState('');
  const [speed, setSpeed] = useState('');
  const [renewDays, setRenewDays] = useState('30');
  const [renewMsg, setRenewMsg] = useState('');
  const [topupGb, setTopupGb] = useState('5');
  const [topupMsg, setTopupMsg] = useState('');
  const [adminDays, setAdminDays] = useState('30');
  const [adminGb, setAdminGb] = useState('5');
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiGet<AccountDetail>(`/app/accounts/${accountId}`, token);
      setAcct(res);
      setSpeed(res.rate_limit_kbps ? String(res.rate_limit_kbps / 1024) : '');
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [accountId, token]);

  useEffect(() => {
    load();
  }, [load, tick]);

  const copy = async (label: string, value: string) => {
    await Clipboard.setStringAsync(value || '');
    show(`${label} copied`);
  };

  const run = async (action: string, body: Record<string, unknown> = {}) => {
    if (busy) return;
    setBusy(action);
    setMsg(null);
    setError(null);
    try {
      await apiPost(`/app/accounts/${accountId}/action`, { action, ...body }, token);
      show('Done');
      setMsg('Done.');
      setTick((t) => t + 1);
      onChanged();
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setBusy('');
    }
  };

  const sendRequest = async (kind: 'renew' | 'topup') => {
    if (busy) return;
    setBusy(kind);
    setMsg(null);
    setError(null);
    try {
      const body =
        kind === 'renew'
          ? { account_id: accountId, days: Number(renewDays) || 0, message: renewMsg.trim() }
          : { account_id: accountId, gb: Number(topupGb) || 0, message: topupMsg.trim() };
      const res = await apiPost<{ message: string }>(`/app/accounts/${kind}`, body, token);
      setMsg(res.message || 'Request sent.');
      if (kind === 'renew') setRenewMsg('');
      else setTopupMsg('');
      setTick((t) => t + 1);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setBusy('');
    }
  };

  if (loading && !acct) {
    return (
      <Screen topInset={topInset} title="Account" onBack={onBack}>
        <Busy />
      </Screen>
    );
  }
  if (!acct) {
    return (
      <Screen topInset={topInset} title="Account" onBack={onBack}>
        <ErrorLine message={error || 'Account not found.'} />
        <Btn label="Retry" onPress={() => setTick((t) => t + 1)} />
      </Screen>
    );
  }

  const isSsh = acct.protocol === 'ssh';
  const active = acct.status === 'active';
  return (
    <Screen topInset={topInset} title={acct.username} onBack={onBack} right={<Btn kind="small" label="Refresh" onPress={() => setTick((t) => t + 1)} icon="refresh" />}>
      {error ? <ErrorLine message={error} /> : null}
      <Notice message={msg} tone="ok" />

      <Card>
        <Title>{acct.label} account</Title>
        <Row label="Status" value={active ? 'On' : acct.status} />
        <Row label="Expires" value={acct.expires_at ? acct.expires_at.slice(0, 10) : '—'} />
        <Row label="Days left" value={String(acct.days_left)} />
        <Row label="Bandwidth" value={`${gb(acct.used_bytes)} used of ${gb(acct.quota_bytes)}`} />
        <Row label="Monitor" value={acct.online === null ? 'Not available' : acct.online ? 'Online now' : 'Offline'} />
        {isSsh ? (
          <>
            <Row label="Device limit" value={acct.device_limit ? String(acct.device_limit) : 'Unlimited'} />
            <Row label="Live devices" value={acct.live_devices === null || acct.live_devices === undefined ? 'Not available' : String(acct.live_devices)} />
            <Row label="Speed limit" value={acct.rate_limit_kbps ? `${acct.rate_limit_kbps / 1024} Mbps` : 'Unlimited'} />
          </>
        ) : null}
        {acct.server_message ? <Notice message={`Server message: ${acct.server_message}`} /> : null}
      </Card>

      <Card>
        <Title>On / off and connection</Title>
        <BtnRow>
          <Btn
            kind={active ? 'ghost' : 'primary'}
            label={active ? 'Turn off' : 'Turn on'}
            icon={active ? 'power-plug-off' : 'power-plug'}
            busy={busy === (active ? 'off' : 'on')}
            onPress={() => run(active ? 'off' : 'on')}
            style={{ flexGrow: 1 }}
          />
          <Btn
            kind="small"
            label="Disconnect"
            icon="lan-disconnect"
            onPress={() => confirm('End all sessions?', `All live sessions for ${acct.username} will end.`, () => run('disconnect'))}
          />
        </BtnRow>
        <BtnRow>
          <Btn
            kind="small"
            label="Reset ID"
            icon="identifier"
            onPress={() =>
              confirm(
                'Reset ID?',
                isSsh
                  ? 'A new SSH password is made. The old password stops working.'
                  : 'A new ID is made. The old link stops working.',
                () => run('reset_id'),
              )
            }
          />
          <Btn
            kind="small"
            label="Delete account"
            icon="trash-can-outline"
            onPress={() =>
              confirm('Delete account?', `${acct.username} is deleted for good. This cannot be undone.`, () =>
                run('delete', { confirm: true }),
              )
            }
          />
        </BtnRow>
      </Card>

      {isSsh ? (
        <Card>
          <Title>SSH password</Title>
          {acct.password ? (
            <>
              <Row label="Password" value={acct.password} mono />
              <BtnRow>
                <Btn kind="small" label="Copy password" icon="content-copy" onPress={() => copy('Password', acct.password || '')} />
              </BtnRow>
            </>
          ) : null}
          <Input label="New password (3 to 12 characters)" value={pw} onChangeText={setPw} placeholder="Leave empty for auto" />
          <BtnRow>
            <Btn kind="small" label="Change password" onPress={() => run('ssh_password', { password: pw || 'auto' })} />
            <Btn kind="small" label="Auto password" onPress={() => run('ssh_password', { password: 'auto' })} />
          </BtnRow>

          <Text style={[k2.sub, { marginTop: 12 }]}>Device limit</Text>
          <Chips
            options={[
              { key: '1', label: '1 device' },
              { key: '2', label: '2 devices' },
              { key: '0', label: 'Unlimited' },
            ]}
            value={String(acct.device_limit || 0)}
            onChange={(v) => run('devices', { limit: Number(v) })}
          />

          <Text style={k2.sub}>Speed limit (Mbps, 0 = unlimited)</Text>
          <Input label="Speed limit Mbps" value={speed} onChangeText={setSpeed} keyboardType="decimal-pad" placeholder="0" />
          <Btn kind="small" label="Save speed limit" onPress={() => run('speed', { speed_mbps: Number(speed) || 0 })} />
        </Card>
      ) : null}

      <Card>
        <Title>Details and links</Title>
        {isSsh ? (
          <>
            {acct.payloads.map((p, i) => (
              <View key={p.label} style={{ marginBottom: 8 }}>
                <Text style={k2.sub}>{p.label}</Text>
                <Text style={k2.mono} selectable>
                  {p.value}
                </Text>
                <Btn kind="small" label={`Copy${i === 0 ? ' payload 1' : ' payload 2'}`} icon="content-copy" onPress={() => copy('Payload', p.value)} style={{ alignSelf: 'flex-start', marginTop: 4 }} />
              </View>
            ))}
          </>
        ) : (
          <>
            <Text style={k2.sub}>Share link</Text>
            <Text style={k2.mono} selectable>
              {acct.link || 'Set the server DOMAIN to make the share link.'}
            </Text>
            {acct.credential ? <Row label="ID / password" value={acct.credential} mono /> : null}
            {acct.link ? (
              <Btn kind="small" label="Copy link" icon="content-copy" onPress={() => copy('Link', acct.link || '')} style={{ alignSelf: 'flex-start' }} />
            ) : null}
          </>
        )}
        {acct.links.map((l) => (
          <Row key={l.label} label={l.label} value={l.value} onPress={() => copy(l.label, l.value)} icon="content-copy" />
        ))}
        <BtnRow>
          <Btn kind="small" label={showQr ? 'Hide QR' : 'Show QR'} icon="qrcode" onPress={() => setShowQr((v) => !v)} />
          <Btn kind="small" label="Copy all" icon="content-copy" onPress={() => copy('Account details', acct.receipt_text || '')} />
          <Btn kind="small" label="Receipt" icon="receipt" onPress={() => copy('Receipt', acct.receipt_text || '')} />
        </BtnRow>
        {showQr && acct.qr_payload ? (
          <View style={k2.qrWrap}>
            <QRCode value={acct.qr_payload} size={190} backgroundColor="#FFFFFF" color="#000000" />
            <Text style={k2.qrHint}>Scan with your VPN app or copy the details.</Text>
          </View>
        ) : null}
      </Card>

      {isAdmin || acct.admin_view ? (
        <Card>
          <Title>Admin: manage this account</Title>
          {acct.owner ? <Row label="Owner" value={acct.owner} /> : null}
          <Text style={k2.sub}>You are the admin. Changes here apply to this member's account immediately.</Text>
          <Input label="Add or reduce days" value={adminDays} onChangeText={setAdminDays} keyboardType="numeric" />
          <BtnRow>
            <Btn
              kind="small"
              label={`Add ${adminDays || 0} days`}
              busy={busy === 'add_days'}
              onPress={() => run('add_days', { days: Number(adminDays) || 0 })}
            />
            <Btn
              kind="small"
              label={`Reduce ${adminDays || 0} days`}
              busy={busy === 'reduce_days'}
              onPress={() =>
                confirm('Reduce days?', `Reduce ${adminDays || 0} days from ${acct.username}.`, () =>
                  run('reduce_days', { days: Number(adminDays) || 0 }),
                )
              }
            />
          </BtnRow>
          <Input label="Top up by admin (GB)" value={adminGb} onChangeText={setAdminGb} keyboardType="decimal-pad" />
          <Btn
            kind="small"
            label="Apply top-up"
            busy={busy === 'topup'}
            onPress={() => confirm('Apply top-up?', `Add ${adminGb || 0} GB to ${acct.username} without payment?`, () => run('topup', { gb: Number(adminGb) || 0 }))}
          />
        </Card>
      ) : null}

      <Card>
        <Title>Renew or top up</Title>
        <Text style={k2.sub}>Pay by M-Pesa to Pochi la Biashara 0114489522, then paste the M-Pesa code or message. DEIZZEN confirms it, then it is applied.</Text>
        <Text style={[k2.sub, { marginTop: 10, fontFamily: F.s, color: theme.white }]}>Renew (add days)</Text>
        <Input label="Days" value={renewDays} onChangeText={setRenewDays} keyboardType="numeric" />
        <Input label="M-Pesa code or message" value={renewMsg} onChangeText={setRenewMsg} placeholder="Paste the M-Pesa message" multiline />
        <Btn label="Send renew request" busy={busy === 'renew'} onPress={() => sendRequest('renew')} />
        <Text style={[k2.sub, { marginTop: 12, fontFamily: F.s, color: theme.white }]}>Top up (add data)</Text>
        <Input label="Data in GB" value={topupGb} onChangeText={setTopupGb} keyboardType="decimal-pad" />
        <Input label="M-Pesa code or message" value={topupMsg} onChangeText={setTopupMsg} placeholder="Paste the M-Pesa message" multiline />
        <Btn label="Send top-up request" busy={busy === 'topup'} onPress={() => sendRequest('topup')} />
        {acct.requests?.length ? (
          <View style={{ marginTop: 10 }}>
            {acct.requests.map((r) => (
              <Row
                key={r.id}
                label={r.kind === 'renew' ? `Renew +${r.days} days` : `Top up +${r.gb} GB`}
                value={`${r.status} · ${r.created_at.slice(0, 10)}`}
              />
            ))}
          </View>
        ) : null}
      </Card>

      <Card>
        <Title>History</Title>
        {acct.history.length ? (
          acct.history.map((h, i) => (
            <Row key={i} label={h.action} value={`${h.ts.slice(0, 16).replace('T', ' ')}${h.status !== 'ok' ? ` · ${h.status}` : ''}`} />
          ))
        ) : (
          <Empty text="No history yet." />
        )}
      </Card>
    </Screen>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
    itemRow: { flexDirection: 'row', alignItems: 'center' },
    itemName: { fontFamily: F.s, fontSize: 15.5, color: theme.white },
    itemSub: { fontFamily: F.r, fontSize: 12.5, color: theme.textDim, marginTop: 2 },
    dot: { width: 10, height: 10, borderRadius: 5, marginRight: 8 },
  });
}

function makeK2(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
    sub: { fontFamily: F.r, fontSize: 12.5, lineHeight: 18, color: theme.textDim, marginBottom: 5 },
    mono: { fontFamily: F.r, fontSize: 12, lineHeight: 17, color: theme.white, backgroundColor: theme.isDark ? 'rgba(17,16,22,0.7)' : 'rgba(250,246,242,0.7)', padding: 8, borderRadius: 8 },
    qrWrap: { alignItems: 'center', marginTop: 12, backgroundColor: '#FFFFFF', padding: 12, borderRadius: 16, alignSelf: 'center' },
    qrHint: { fontFamily: F.r, fontSize: 11.5, color: '#123', marginTop: 6 },
  });
}
