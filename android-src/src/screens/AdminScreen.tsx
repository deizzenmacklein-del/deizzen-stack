import React, { useCallback, useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { apiGet, apiPost, describeApiError } from '../api';
import { useToast } from '../components/Toast';
import { Btn, BtnRow, Busy, Card, Chips, confirm, Empty, ErrorLine, Input, Notice, Row, Screen, Title } from '../components/Kit';
import { useTheme, F } from '../theme';

const TABS = [
  { key: 'overview', label: 'Overview' },
  { key: 'users', label: 'Users' },
  { key: 'accounts', label: 'Accounts' },
  { key: 'payments', label: 'Payments' },
  { key: 'plans', label: 'Plans' },
  { key: 'sales', label: 'Sales' },
  { key: 'broadcast', label: 'Broadcast' },
  { key: 'alerts', label: 'Alerts' },
  { key: 'activity', label: 'Activity' },
  { key: 'server', label: 'Server' },
];

export function AdminScreen({ topInset, token, onBack, onOpenAccount }: { topInset: number; token: string; onBack: () => void; onOpenAccount?: (id: number) => void }) {
  const theme = useTheme();
  const st = makeStyles(theme);
  const { show } = useToast();
  const [tab, setTab] = useState('overview');
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState('');
  const [search, setSearch] = useState('');
  const [days, setDays] = useState('30');
  const [bcText, setBcText] = useState('');
  const [bcAud, setBcAud] = useState('all');
  const [selectedPlan, setSelectedPlan] = useState<number | null>(null);
  const [planForm, setPlanForm] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      let path = '/admin/overview';
      if (tab === 'users') path = `/admin/users?kind=all&q=${encodeURIComponent(search.trim())}`;
      else if (tab === 'accounts') path = `/admin/accounts?q=${encodeURIComponent(search.trim())}`;
      else if (tab === 'payments') path = '/admin/payments?status=pending';
      else if (tab === 'plans') path = '/admin/plans';
      else if (tab === 'sales') path = '/admin/sales';
      else if (tab === 'alerts') path = '/admin/alerts';
      else if (tab === 'activity') path = '/admin/activity?limit=80';
      else if (tab === 'server') path = '/admin/server';
      const res = await apiGet<any>(path, token);
      setData(res);
      if (tab === 'plans') {
        const std = (res.plans || []).find((p: any) => p.name === 'Standard') || res.plans?.[0];
        if (std && selectedPlan === null) {
          setSelectedPlan(std.id);
          setPlanForm({
            max_days: String(std.max_days),
            quota_gb: String(std.quota_gb),
            max_devices: String(std.max_devices),
            speed_mbps: String(std.speed_mbps),
            max_accounts: String(std.max_accounts),
          });
        }
      }
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [tab, token, search, tick, selectedPlan]);

  useEffect(() => {
    load();
  }, [load]);

  const act = async (key: string, path: string, body: Record<string, unknown>, okText: string) => {
    if (busy) return;
    setBusy(key);
    setMsg(null);
    setError(null);
    try {
      await apiPost(path, body, token);
      setMsg(okText);
      show(okText);
      setTick((t) => t + 1);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setBusy('');
    }
  };

  return (
    <Screen topInset={topInset} title="Admin Panel" onBack={onBack} right={<Btn kind="small" label="Refresh" icon="refresh" onPress={() => setTick((t) => t + 1)} />}>
      <View style={{ height: 4 }} />
      <Chips options={TABS} value={tab} onChange={(t) => { setTab(t); setData(null); setMsg(null); setError(null); }} />
      {error ? <ErrorLine message={error} /> : null}
      <Notice message={msg} tone="ok" />
      {loading && !data ? <Busy /> : null}

      {tab === 'overview' && data ? (
        <>
          <Card>
            <Title>Overview</Title>
            <Row label="Pending payments" value={String(data.pending_payments ?? 0)} />
            <Row label="Pending renew/top-up" value={String(data.pending_requests ?? 0)} />
            <Row label="Accounts" value={String(data.accounts ?? 0)} />
            <Row label="App users" value={String(data.app_users ?? 0)} />
            <Row label="Telegram users" value={String(data.user_counts?.total ?? 0)} />
            <Row label="Active users" value={String(data.user_counts?.active ?? 0)} />
            <Row label="Blocked" value={String(data.user_counts?.blocked ?? 0)} />
            <Row label="Suspended" value={String(data.user_counts?.suspended ?? 0)} />
            <Row label="Maintenance" value={data.maintenance ? 'On' : 'Off'} />
            <Row label="Server health" value={data.health ? `${data.health.score_percent}% · ${data.health.server_up ? 'Online' : 'Offline'}` : '—'} />
            <Row label="Online users" value={String(data.stats?.online_users ?? 0)} />
          </Card>
          <Btn label="Open Payments" onPress={() => { setTab('payments'); setData(null); }} />
          <Btn kind="ghost" label="Open Users" onPress={() => { setTab('users'); setData(null); }} />
        </>
      ) : null}

      {tab !== 'overview' && tab !== 'broadcast' && tab !== 'users' && tab !== 'accounts' ? (
        <Input label="Search" value={search} onChangeText={setSearch} placeholder="Name, username or ID" />
      ) : null}
      {tab === 'users' || tab === 'accounts' ? (
        <>
          <Input label="Search" value={search} onChangeText={setSearch} placeholder="Name, username or ID" />
          <Btn kind="small" label="Search" onPress={() => setTick((t) => t + 1)} />
        </>
      ) : null}

      {tab === 'users' && data ? (
        <>
          <Card>
            <Title>Add or reduce days</Title>
            <Input label="Days" value={days} onChangeText={setDays} keyboardType="numeric" />
          </Card>
          {(data.users || []).map((u: any) => (
            <Card key={u.key} contentStyle={{ padding: 12 }}>
              <Text style={st.name}>
                {u.name || u.username} {u.kind === 'telegram' ? `(tg ${u.id})` : `(app ${u.username})`}
              </Text>
              <Text style={st.sub}>
                {u.status} · {u.plan || 'No plan'} · {u.days_left} days · {u.accounts} accounts{u.tg_id && u.kind === 'app' ? ` · linked tg ${u.tg_id}` : ''}
              </Text>
              <BtnRow>
                {u.blocked || u.status === 'blocked' ? (
                  <Btn kind="small" label="Unblock" onPress={() => act(`u${u.key}`, '/admin/users/action', { kind: u.kind, id: u.id, action: 'unblock' }, 'User unblocked')} />
                ) : (
                  <>
                    <Btn kind="small" label="Block" onPress={() => confirm('Block this user?', 'They cannot use the app or bot until you unblock them.', () => act(`u${u.key}`, '/admin/users/action', { kind: u.kind, id: u.id, action: 'block' }, 'User blocked'))} />
                    <Btn kind="small" label="Suspend" onPress={() => act(`u${u.key}`, '/admin/users/action', { kind: u.kind, id: u.id, action: 'suspend' }, 'User suspended')} />
                  </>
                )}
                <Btn kind="small" label={`+${days || 0} days`} onPress={() => act(`ud${u.key}`, '/admin/users/action', { kind: u.kind, id: u.id, action: 'add_days', days: Number(days) || 0 }, 'Days added')} />
                <Btn kind="small" label={`-${days || 0} days`} onPress={() => confirm('Reduce days?', `Reduce ${days} days from this user.`, () => act(`ur${u.key}`, '/admin/users/action', { kind: u.kind, id: u.id, action: 'reduce_days', days: Number(days) || 0 }, 'Days reduced'))} />
              </BtnRow>
            </Card>
          ))}
          {!data.users?.length ? <Empty text="No users found." /> : null}
        </>
      ) : null}

      {tab === 'accounts' && data ? (
        <>
          <Card>
            <Title>Add or reduce days on an account</Title>
            <Input label="Days" value={days} onChangeText={setDays} keyboardType="numeric" />
          </Card>
          {(data.accounts || []).map((a: any) => (
            <Card key={a.id} contentStyle={{ padding: 12 }}>
              <Text style={st.name}>
                {a.username} · {a.label}
              </Text>
              <Text style={st.sub}>
                Owner: {a.owner} · {a.status} · {a.days_left} days left · {a.expires_at ? String(a.expires_at).slice(0, 10) : '—'}
              </Text>
              <BtnRow>
                <Btn kind="small" label={`+${days || 0} days`} onPress={() => act(`a${a.id}`, '/admin/accounts/action', { account_id: a.id, action: 'add_days', days: Number(days) || 0 }, 'Days added')} />
                <Btn kind="small" label={`-${days || 0} days`} onPress={() => confirm('Reduce days?', `Reduce ${days} days from ${a.username}.`, () => act(`ar${a.id}`, '/admin/accounts/action', { account_id: a.id, action: 'reduce_days', days: Number(days) || 0 }, 'Days reduced'))} />
                <Btn kind="small" label={a.status === 'active' ? 'Turn off' : 'Turn on'} onPress={() => act(`ao${a.id}`, '/admin/accounts/action', { account_id: a.id, action: a.status === 'active' ? 'off' : 'on' }, 'Account updated')} />
                {onOpenAccount ? <Btn kind="small" label="Manage" icon="wrench" onPress={() => onOpenAccount(Number(a.id))} /> : null}
              </BtnRow>
            </Card>
          ))}
          {!data.accounts?.length ? <Empty text="No accounts found." /> : null}
        </>
      ) : null}

      {tab === 'payments' && data ? (
        <>
          <Card>
            <Title>Pending app orders</Title>
            {(data.orders || []).map((o: any) => (
              <View key={o.id} style={st.payItem}>
                <Text style={st.name}>
                  #{o.id} {o.customer} · {o.plan_label} · Ksh {o.amount}
                </Text>
                <Text style={st.sub}>
                  {o.access === 'full' ? 'SSH + Xray' : o.access === 'xray' ? 'Xray' : 'SSH'}
                  {o.xray_proto ? ` (${o.xray_proto})` : ''} · {o.days} days · {o.status}
                </Text>
                {o.message ? <Text style={st.mono} selectable>{o.message}</Text> : null}
                <BtnRow>
                  <Btn kind="small" label="Confirm and apply" busy={busy === `o${o.id}`} onPress={() => confirm('Confirm payment?', `Apply ${o.days} days for ${o.customer}.`, () => act(`o${o.id}`, `/admin/orders/${o.id}/decide`, { action: 'grant' }, 'Order confirmed'))} />
                  <Btn kind="small" label="Reject" onPress={() => confirm('Reject payment?', 'The order is closed as rejected.', () => act(`or${o.id}`, `/admin/orders/${o.id}/decide`, { action: 'reject' }, 'Order rejected'))} />
                </BtnRow>
              </View>
            ))}
            {!data.orders?.length ? <Empty text="No pending app orders." /> : null}
          </Card>
          <Card>
            <Title>Pending app renew / top-up</Title>
            {(data.requests || []).map((r: any) => (
              <View key={r.id} style={st.payItem}>
                <Text style={st.name}>
                  #{r.id} {r.customer} · {r.kind === 'renew' ? `Renew ${r.account_username} +${r.days} days` : `Top up ${r.account_username} +${r.gb} GB`}
                </Text>
                {r.message ? <Text style={st.mono} selectable>{r.message}</Text> : null}
                <BtnRow>
                  <Btn kind="small" label="Confirm and apply" onPress={() => confirm('Confirm payment?', 'The request is applied to the account.', () => act(`q${r.id}`, `/admin/requests/${r.id}/decide`, { action: 'approve' }, 'Request approved'))} />
                  <Btn kind="small" label="Reject" onPress={() => act(`qr${r.id}`, `/admin/requests/${r.id}/decide`, { action: 'reject' }, 'Request rejected')} />
                </BtnRow>
              </View>
            ))}
            {!data.requests?.length ? <Empty text="No pending app renew or top-up requests." /> : null}
          </Card>
          <Card>
            <Title>Pending bot orders</Title>
            {(data.bot_orders || []).map((o: any) => (
              <View key={o.id} style={st.payItem}>
                <Text style={st.name}>
                  #{o.id} {o.customer} · {o.plan_label} · Ksh {o.amount}
                </Text>
                {o.message ? <Text style={st.mono} selectable>{o.message}</Text> : null}
                <BtnRow>
                  <Btn kind="small" label="Confirm and apply" onPress={() => confirm('Confirm bot payment?', 'Apply the plan to the Telegram user.', () => act(`bo${o.id}`, `/admin/orders/${o.id}/decide`, { action: 'grant', source: 'bot' }, 'Bot order confirmed'))} />
                  <Btn kind="small" label="Reject" onPress={() => act(`bor${o.id}`, `/admin/orders/${o.id}/decide`, { action: 'reject', source: 'bot' }, 'Bot order rejected')} />
                </BtnRow>
              </View>
            ))}
            {!data.bot_orders?.length ? <Empty text="No pending bot orders." /> : null}
          </Card>
          <Card>
            <Title>Pending bot renew / top-up</Title>
            {(data.bot_requests || []).map((r: any) => (
              <View key={`${r.kind}-${r.id}`} style={st.payItem}>
                <Text style={st.name}>
                  #{r.id} {r.customer} · {r.kind === 'renew' ? `Renew ${r.account_username} +${r.days} days` : `Top up ${r.account_username} +${r.gb} GB`}
                </Text>
                <BtnRow>
                  <Btn kind="small" label="Approve" onPress={() => act(`bq${r.kind}${r.id}`, `/admin/requests/${r.id}/decide`, { action: 'approve', source: 'bot', kind: r.kind }, 'Bot request approved')} />
                  <Btn kind="small" label="Reject" onPress={() => act(`bqr${r.kind}${r.id}`, `/admin/requests/${r.id}/decide`, { action: 'reject', source: 'bot', kind: r.kind }, 'Bot request rejected')} />
                </BtnRow>
              </View>
            ))}
            {!data.bot_requests?.length ? <Empty text="No pending bot renew or top-up requests." /> : null}
          </Card>
        </>
      ) : null}

      {tab === 'plans' && data ? (
        <>
          {(data.plans || []).map((p: any) => (
            <Card key={p.id} contentStyle={{ padding: 12 }}>
              <Text style={st.name}>{p.name}</Text>
              <Text style={st.sub}>
                Max {p.max_days} days · {p.quota_gb} GB · {p.max_devices} devices · speed {p.speed_mbps || 'unlimited'} Mbps · {p.max_accounts} accounts
              </Text>
              <BtnRow>
                <Btn
                  kind="small"
                  label={selectedPlan === p.id ? 'Selected for edit' : 'Edit'}
                  onPress={() => {
                    setSelectedPlan(p.id);
                    setPlanForm({
                      max_days: String(p.max_days),
                      quota_gb: String(p.quota_gb),
                      max_devices: String(p.max_devices),
                      speed_mbps: String(p.speed_mbps),
                      max_accounts: String(p.max_accounts),
                    });
                  }}
                />
              </BtnRow>
            </Card>
          ))}
          {selectedPlan ? (
            <Card>
              <Title>Edit plan #{selectedPlan}</Title>
              {['max_days', 'quota_gb', 'max_devices', 'speed_mbps', 'max_accounts'].map((key) => (
                <Input
                  key={key}
                  label={key.replace(/_/g, ' ')}
                  value={planForm[key] || ''}
                  onChangeText={(v) => setPlanForm((f) => ({ ...f, [key]: v }))}
                  keyboardType="decimal-pad"
                />
              ))}
              <Btn
                label="Save plan"
                busy={busy === 'plan'}
                onPress={() =>
                  act('plan', `/admin/plans/${selectedPlan}`, {
                    max_days: Number(planForm.max_days) || 0,
                    quota_gb: Number(planForm.quota_gb) || 0,
                    max_devices: Number(planForm.max_devices) || 0,
                    speed_mbps: Number(planForm.speed_mbps) || 0,
                    max_accounts: Number(planForm.max_accounts) || 1,
                  }, 'Plan saved')
                }
              />
            </Card>
          ) : null}
          <Card>
            <Title>Subscription prices</Title>
            {(data.subscription_plans || []).map((p: any) => (
              <Row key={p.key} label={`${p.label} (${p.days} days)`} value={`Ksh ${p.amount}`} />
            ))}
          </Card>
        </>
      ) : null}

      {tab === 'sales' && data ? (
        <>
          <Card>
            <Title>Sales (bot)</Title>
            <Row label="Today" value={`Ksh ${data.totals?.today ?? 0} (${data.totals?.today_count ?? 0})`} />
            <Row label="This month" value={`Ksh ${data.totals?.month ?? 0} (${data.totals?.month_count ?? 0})`} />
            <Row label="Active subscriptions" value={String(data.totals?.active ?? 0)} />
            <Row label="Expiring in 3 days" value={String(data.totals?.expiring ?? 0)} />
          </Card>
          <Card>
            <Title>Sales (app)</Title>
            <Row label="Today" value={`Ksh ${data.app_totals?.today ?? 0}`} />
            <Row label="This month" value={`Ksh ${data.app_totals?.month ?? 0}`} />
            <Row label="Confirmed orders" value={String(data.app_totals?.count ?? 0)} />
          </Card>
          <Card>
            <Title>Recent app payments</Title>
            {(data.app_history || []).map((o: any) => (
              <Row key={o.id} label={`${o.customer} · ${o.plan_label}`} value={`Ksh ${o.amount} · ${String(o.granted_at || '').slice(0, 10)}`} />
            ))}
            {!data.app_history?.length ? <Empty text="No confirmed app payments yet." /> : null}
          </Card>
          <Card>
            <Title>Recent bot payments</Title>
            {(Array.isArray(data.history) ? data.history : data.history?.rows || []).map((o: any, i: number) => (
              <Row key={i} label={`${o.plan_label || 'Order'} ${o.tg_id ? `tg ${o.tg_id}` : ''}`} value={`Ksh ${o.amount ?? ''} · ${String(o.granted_at || o.created_at || '').slice(0, 10)}`} />
            ))}
            {!(Array.isArray(data.history) ? data.history.length : data.history?.rows?.length) ? <Empty text="No bot payments yet." /> : null}
          </Card>
        </>
      ) : null}

      {tab === 'broadcast' ? (
        <Card>
          <Title>Broadcast</Title>
          <Text style={st.sub}>The message goes to app notifications for app users and bot notifications for Telegram users. It does not send Telegram chat messages.</Text>
          <Input label="Message" value={bcText} onChangeText={setBcText} placeholder="Write a message" multiline />
          <Chips options={[{ key: 'all', label: 'Everyone' }, { key: 'active', label: 'Active only' }]} value={bcAud} onChange={setBcAud} />
          <Btn
            label="Send broadcast"
            busy={busy === 'bc'}
            onPress={() =>
              confirm('Send this to all selected users?', bcText.trim(), () =>
                act('bc', '/admin/broadcast', { text: bcText.trim(), audience: bcAud }, 'Broadcast sent').then(() => setBcText('')),
              )
            }
          />
        </Card>
      ) : null}

      {tab === 'alerts' && data ? (
        <>
          <Card>
            <Title>Server checks</Title>
            {(data.checks || []).map((c: any, i: number) => (
              <Row key={i} label={c.label} value={`${c.ok ? 'OK' : 'Problem'} · ${c.detail || ''}`} />
            ))}
            {!data.checks?.length ? <Empty text="No checks available." /> : null}
            <Row label="Maintenance" value={data.maintenance ? 'On' : 'Off'} />
          </Card>
          <Card>
            <Title>Alert history</Title>
            {(data.history || []).map((h: any, i: number) => (
              <Row key={i} label={h.label || h.kind || 'Alert'} value={`${h.event || ''} ${String(h.ts || '').slice(0, 16).replace('T', ' ')}`} />
            ))}
            {!data.history?.length ? <Empty text="No alerts." /> : null}
          </Card>
          <Card>
            <Title>Maintenance notices</Title>
            {(data.notices || []).map((n: any) => (
              <Row key={n.id} label={`#${n.id} ${n.audience}`} value={`${n.status} · ${n.duration_min} min · ${String(n.start_at || '').slice(0, 16).replace('T', ' ')}`} />
            ))}
            {!data.notices?.length ? <Empty text="No notices." /> : null}
          </Card>
        </>
      ) : null}

      {tab === 'activity' && data ? (
        <Card>
          <Title>Activity log</Title>
          {(data.activity || []).map((a: any) => (
            <Row key={a.id} label={`${a.action}${a.target ? ` · ${a.target}` : ''}`} value={`${String(a.ts || '').slice(0, 16).replace('T', ' ')} · ${a.actor}`} />
          ))}
          {!data.activity?.length ? <Empty text="No activity yet." /> : null}
        </Card>
      ) : null}

      {tab === 'server' && data ? (
        <>
          <Card>
            <Title>Server</Title>
            <Row label="OS" value={String(data.server?.os || '—')} />
            <Row label="Domain" value={String(data.server?.domain || '—')} />
            <Row label="CPU" value={`${data.server?.cpu_pct ?? '—'}% (${data.server?.cpu_cores ?? '—'} cores)`} />
            <Row label="RAM" value={`${data.server?.ram_pct ?? '—'}% (${data.server?.ram_used_gb ?? '—'} of ${data.server?.ram_total_gb ?? '—'} GB)`} />
            <Row label="Disk" value={`${data.server?.disk_pct ?? '—'}% (${data.server?.disk_used_gb ?? '—'} of ${data.server?.disk_total_gb ?? '—'} GB)`} />
            <Row label="Uptime" value={String(data.server?.uptime || '—')} />
            <Row label="VPS expiry" value={data.vps_expiry ? `${data.vps_expiry} (${data.vps_days_left} days)` : 'Not set'} />
            <Row label="Torrent blocking" value={data.torrent_blocked ? 'On' : 'Off'} />
            <Row label="Maintenance" value={data.maintenance ? 'On' : 'Off'} />
          </Card>
          <Card>
            <Title>Backups</Title>
            {(data.backups || []).map((b: any) => (
              <Row key={b.filename || b.name} label={String(b.filename || b.name)} value={b.size ? `${Math.round(Number(b.size) / 1024)} KB` : ''} onPress={() => confirm('Restore backup?', `Server data goes back to ${b.filename || b.name}.`, () => act('restore', '/admin/server/action', { action: 'restore', confirm: true, filename: b.filename || b.name }, 'Restore started'))} />
            ))}
            {!data.backups?.length ? <Empty text="No backups yet." /> : null}
            <Btn kind="small" label="Back up now" onPress={() => confirm('Create a backup now?', 'A backup is made on the server.', () => act('backup', '/admin/server/action', { action: 'backup', confirm: true }, 'Backup created'))} />
          </Card>
          <Text style={st.sub}>Maintenance, notices, VPS expiry and torrent controls are in the Servers tab.</Text>
        </>
      ) : null}
    </Screen>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  name: { fontFamily: F.s, fontSize: 13.5, color: theme.white },
  sub: { fontFamily: F.r, fontSize: 12, lineHeight: 17, color: theme.textDim, marginTop: 2, marginBottom: 4 },
  mono: { fontFamily: F.r, fontSize: 12, lineHeight: 17, color: theme.white, backgroundColor: theme.isDark ? 'rgba(17,16,22,0.7)' : 'rgba(250,246,242,0.7)', padding: 8, borderRadius: 8, marginBottom: 4 },
  payItem: { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: 'rgba(120,170,255,0.22)', paddingVertical: 10 },
  });
}
