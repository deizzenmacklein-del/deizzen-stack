import React, { useCallback, useEffect, useState } from 'react';
import { Linking, Pressable, StyleSheet, Text, View } from 'react-native';
import * as Clipboard from 'expo-clipboard';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { LinearGradient } from 'expo-linear-gradient';
import { apiGet, apiPost, describeApiError, HomeData, Plan } from '../api';
import { GlowCard } from '../components/GlowCard';
import { Avatar } from '../components/Avatar';
import { useToast } from '../components/Toast';
import { Btn, BtnRow, Card, Chips, ErrorLine, Input, Notice, Row, Screen, Title } from '../components/Kit';
import { outcomeText, useUpdateCheck } from '../updateCheck';
import { APP_VERSION, BUILD_NUMBER, CHANNEL, RELEASES_URL, RUNTIME_VERSION, UPDATE_LABEL } from '../updates';
import { useTheme, F } from '../theme';
import type { InfoTopic } from './MoreScreens';

const TONE_COLOR = { ok: '#2BE38A', warn: '#FFB454', info: '#94A3B8' } as const;

const ZONES = [
  'Africa/Nairobi',
  'Africa/Kampala',
  'Africa/Dar_es_Salaam',
  'Africa/Johannesburg',
  'Africa/Lagos',
  'Europe/London',
  'America/New_York',
  'Asia/Dubai',
  'Asia/Kolkata',
  'UTC',
];

export function ProfileScreen({
  topInset,
  token,
  data,
  photoUri,
  onPickPhoto,
  onSignOut,
  onConnectTelegram,
  onOpenAdmin,
  onOpenNotifications,
  onOpenInfo,
  onReload,
  pushStatus,
  pushMessage,
  onEnablePush,
}: {
  topInset: number;
  token: string;
  data: HomeData | null;
  photoUri: string | null;
  onPickPhoto: () => void;
  onSignOut: () => void;
  onConnectTelegram: () => void;
  onOpenAdmin: () => void;
  onOpenNotifications: () => void;
  onOpenInfo: (topic: InfoTopic) => void;
  onReload: () => void;
  pushStatus: 'idle' | 'checking' | 'on' | 'denied' | 'unsupported' | 'error';
  pushMessage: string;
  onEnablePush: () => void;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const { show } = useToast();
  const { status, busy, onCheck } = useUpdateCheck();
  const [profile, setProfile] = useState<any>(null);
  const [plansInfo, setPlansInfo] = useState<{ plans: Plan[]; terms_accepted: boolean } | null>(null);
  const [orders, setOrders] = useState<any[]>([]);
  const [referrals, setReferrals] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [actionBusy, setActionBusy] = useState('');
  const [selectedPlan, setSelectedPlan] = useState('fl31');
  const [access, setAccess] = useState('ssh');
  const [proto, setProto] = useState('vless');
  const [payMsg, setPayMsg] = useState('');

  const load = useCallback(async () => {
    setError(null);
    try {
      const [p, pl, o, r] = await Promise.allSettled([
        apiGet<any>('/app/profile', token),
        apiGet<any>('/app/plans', token),
        apiGet<any>('/app/orders', token),
        apiGet<any>('/app/referrals', token),
      ]);
      if (p.status === 'fulfilled') setProfile(p.value);
      if (pl.status === 'fulfilled') setPlansInfo(pl.value);
      if (o.status === 'fulfilled') setOrders(o.value.orders || []);
      if (r.status === 'fulfilled') setReferrals(r.value);
    } catch (err) {
      setError(describeApiError(err));
    }
  }, [token]);

  useEffect(() => {
    load();
  }, [load, tick]);

  const run = async (key: string, work: () => Promise<any>, okText?: string) => {
    if (actionBusy) return;
    setActionBusy(key);
    setMsg(null);
    setError(null);
    try {
      const res = await work();
      if (okText) setMsg(okText);
      setTick((t) => t + 1);
      onReload();
      return res;
    } catch (err) {
      setError(describeApiError(err));
      return null;
    } finally {
      setActionBusy('');
    }
  };

  const me = profile?.me || data?.me || null;
  const ps = profile?.plan_state || me?.plan_state || null;
  const name = me?.first_name || me?.username || 'Not available';
  const premium = ps ? ps.mode === 'paid' || ps.mode === 'admin' : false;
  const meta = ps
    ? [premium ? 'Premium' : 'Free', ps.mode === 'none' ? 'No active plan' : ps.plan_name, `${ps.days_left} days left`].filter(Boolean).join(' · ')
    : 'Not available';
  const timezone = profile?.timezone || me?.timezone || 'Africa/Nairobi';
  const orderPlans = plansInfo?.plans || data?.plans || [];
  const activeOrder = orders.find((o) => o.status === 'awaiting_payment' || o.status === 'pending');
  const outcome = status.state === 'done' ? status.outcome : null;
  const updateText = outcome ? outcomeText(outcome) : null;
  const selectedPlanObj = orderPlans.find((p) => p.key === selectedPlan);
  const mpesa = profile?.mpesa || '0114489522';

  const createOrder = async () => {
    const plan = selectedPlanObj;
    if (!plan) return;
    const body: Record<string, unknown> = { plan_key: plan.key };
    if (plan.group === 'starter') {
      body.access = access;
      if (access === 'xray') body.xray_proto = proto;
    } else {
      body.access = 'full';
      body.xray_proto = proto;
    }
    setPayMsg('');
    await run('order', () => apiPost('/app/orders', body, token), 'Order created. Pay by M-Pesa, then paste the code or message.');
  };

  const submitPay = async () => {
    if (!activeOrder) return;
    await run('pay', () => apiPost(`/app/orders/${activeOrder.id}/message`, { message: payMsg.trim() }, token), 'Payment details received. DEIZZEN will confirm and apply it.');
    setPayMsg('');
  };

  return (
    <Screen topInset={topInset} title="Profile" right={<Btn kind="small" label="Refresh" icon="refresh" onPress={() => setTick((t) => t + 1)} />}>
      {error ? <ErrorLine message={error} /> : null}
      <Notice message={msg} tone="ok" />

      <Card contentStyle={{ flexDirection: 'row', alignItems: 'center', padding: 14 }}>
        <Pressable onPress={onPickPhoto} accessibilityRole="button" accessibilityLabel="Change profile photo">
          <View style={styles.avatarRing}>
            <Avatar size={60} uri={photoUri} />
          </View>
        </Pressable>
        <View style={{ marginLeft: 12, flex: 1 }}>
          <Text style={styles.name} numberOfLines={1}>
            {name}
          </Text>
          <Text style={styles.meta}>{meta}</Text>
          {me?.username ? <Text style={styles.meta}>@{me.username}</Text> : null}
        </View>
        <Pressable onPress={onPickPhoto} style={styles.camBtn} accessibilityRole="button" accessibilityLabel="Choose profile photo">
          <MaterialCommunityIcons name="camera" size={17} color={theme.white} />
        </Pressable>
      </Card>

      <Card>
        <Title>Subscription and days</Title>
        <Row label="Plan" value={ps ? (ps.mode === 'none' ? 'No active plan' : ps.plan_name) : 'Not available'} />
        <Row label="Days balance" value={ps ? String(ps.days_left) : '—'} />
        <Row label="Expires" value={ps?.expires_at ? String(ps.expires_at).slice(0, 10) : '—'} />
        {ps?.mode === 'trial' ? <Notice message={`Trial: 1 SSH ${ps.trial.ssh_used ? 'used' : 'free'} · Xray ${ps.trial.xray_used ? 'used' : 'free'}. Ends at the 2-day clock.`} /> : null}
        {ps?.subscription && !ps.subscription.terms_accepted ? (
          <>
            <Notice tone="warn" message="Read the terms and tap I Agree to keep using the plan." />
            <BtnRow>
              <Btn kind="small" label="Read terms" onPress={() => onOpenInfo('terms')} />
              <Btn kind="small" label="I Agree" icon="check" busy={actionBusy === 'terms'} onPress={() => run('terms', () => apiPost('/app/profile/terms', { agree: true }, token), 'Terms accepted')} />
            </BtnRow>
          </>
        ) : !ps?.subscription ? (
          <BtnRow>
            <Btn kind="small" label="Read terms" onPress={() => onOpenInfo('terms')} />
            <Btn kind="small" label="I Agree" icon="check" busy={actionBusy === 'terms'} onPress={() => run('terms', () => apiPost('/app/profile/terms', { agree: true }, token), 'Terms accepted')} />
          </BtnRow>
        ) : (
          <Row label="Terms" value="Accepted" />
        )}
      </Card>

      <Card>
        <Title>Plans and M-Pesa</Title>
        <Row label="M-Pesa" value={`Pochi la Biashara ${mpesa}`} onPress={() => { Clipboard.setStringAsync(mpesa); show('Number copied'); }} icon="content-copy" />
        <Text style={styles.hint}>Pick a plan. Pay by M-Pesa to {mpesa}. Paste the M-Pesa code or message. DEIZZEN confirms it, then it is applied.</Text>
        {orderPlans.map((p) => (
          <Pressable
            key={p.key}
            onPress={() => setSelectedPlan(p.key)}
            style={[styles.planRow, selectedPlan === p.key && styles.planOn]}
            accessibilityRole="button"
            accessibilityLabel={`${p.label} Ksh ${p.amount}`}
          >
            <Text style={styles.planLabel}>{p.label}</Text>
            <Text style={styles.planMeta}>
              {p.days} days · Ksh {p.amount} · {p.group === 'starter' ? 'SSH or Xray' : 'SSH + Xray'}
            </Text>
          </Pressable>
        ))}
        {selectedPlanObj?.group === 'starter' ? (
          <>
            <Text style={styles.label}>Access</Text>
            <Chips options={[{ key: 'ssh', label: 'SSH' }, { key: 'xray', label: 'Xray' }]} value={access} onChange={setAccess} />
          </>
        ) : null}
        {selectedPlanObj && (selectedPlanObj.group === 'full' || access === 'xray') ? (
          <>
            <Text style={styles.label}>Xray type</Text>
            <Chips options={[{ key: 'trojan', label: 'Trojan' }, { key: 'vless', label: 'VLESS' }, { key: 'vmess', label: 'VMess' }]} value={proto} onChange={setProto} />
          </>
        ) : null}
        <Btn label={activeOrder ? 'Order open below' : `Order ${selectedPlanObj?.label || ''} (Ksh ${selectedPlanObj?.amount || ''})`} disabled={!!activeOrder} busy={actionBusy === 'order'} onPress={createOrder} />

        {activeOrder ? (
          <View style={styles.orderBox}>
            <Text style={styles.orderTitle}>
              Order #{activeOrder.id}: {activeOrder.plan_label} · Ksh {activeOrder.amount} · {activeOrder.days} days
            </Text>
            <Text style={styles.hint}>
              Send Ksh {activeOrder.amount} by M-Pesa to Pochi la Biashara {mpesa}. Then paste the M-Pesa code or message here.
            </Text>
            <Text style={styles.orderStatus}>Status: {activeOrder.status === 'awaiting_payment' ? 'Waiting for payment message' : 'Waiting for DEIZZEN to confirm'}</Text>
            {activeOrder.status === 'awaiting_payment' ? (
              <>
                <Input label="M-Pesa code or message" value={payMsg} onChangeText={setPayMsg} placeholder="Paste the M-Pesa message" multiline />
                <BtnRow>
                  <Btn kind="small" label="Submit payment" busy={actionBusy === 'pay'} onPress={submitPay} />
                  <Btn kind="small" label="Cancel order" onPress={() => run('cancel', () => apiPost('/app/orders/cancel', { order_id: activeOrder.id }, token), 'Order cancelled')} />
                </BtnRow>
              </>
            ) : (
              <Btn kind="small" label="Cancel order" onPress={() => run('cancel', () => apiPost('/app/orders/cancel', { order_id: activeOrder.id }, token), 'Order cancelled')} />
            )}
          </View>
        ) : null}
        {orders.filter((o) => o.status !== 'awaiting_payment' && o.status !== 'pending').slice(0, 5).map((o) => (
          <Row key={o.id} label={`#${o.id} ${o.plan_label}`} value={`${o.status} · Ksh ${o.amount}`} />
        ))}
      </Card>

      <Card>
        <Title>Telegram bot and App ID</Title>
        {me?.linked ? (
          <Text style={styles.botText}>Connected. Your plan, days left and accounts come from your Telegram bot account.</Text>
        ) : (
          <>
            <Text style={styles.botText}>
              Already use the Telegram bot? Open the bot, tap Get App ID, then paste it here to bring in your plan, days left and accounts.
            </Text>
            <Btn label="Connect Telegram bot (App ID)" icon="link-variant" onPress={onConnectTelegram} />
          </>
        )}
      </Card>

      <Card>
        <Title>Profile settings</Title>
        <Row label="Notifications" value={profile ? `${profile.unread ?? 0} unread` : '—'} icon="bell-outline" onPress={onOpenNotifications} />
        <Text style={styles.label}>Time zone (default Africa/Nairobi)</Text>
        <Chips options={ZONES.map((z) => ({ key: z, label: z.split('/').pop()?.replace(/_/g, ' ') || z }))} value={timezone} onChange={(v) => run('tz', () => apiPost('/app/profile/timezone', { timezone: v }, token), 'Time zone saved')} />
        <Row label="Current time zone" value={timezone} />
        <Text style={[styles.label, { marginTop: 8 }]}>Alert settings</Text>
        <BtnRow>
          {(['expiry', 'data', 'ann'] as const).map((key) => (
            <Btn
              key={key}
              kind="small"
              label={`${key === 'expiry' ? 'Expiry' : key === 'data' ? 'Data' : 'Announcements'}: ${profile?.alerts?.[key] === false ? 'Off' : 'On'}`}
              onPress={() => run(`alert-${key}`, () => apiPost('/app/profile/alerts', { key, value: profile?.alerts?.[key] === false }, token))}
            />
          ))}
        </BtnRow>
        <Row
          label="Phone alerts"
          value={
            profile?.push?.devices
              ? `On (${profile.push.devices} device${profile.push.devices === 1 ? '' : 's'})`
              : pushStatus === 'on'
                ? 'On'
                : 'Off'
          }
          icon="cellphone"
        />
        {pushStatus === 'unsupported' || pushStatus === 'denied' || pushStatus === 'error' || pushStatus === 'checking' ? (
          <Notice
            message={pushStatus === 'checking' ? 'Checking phone alerts…' : pushMessage}
            tone={pushStatus === 'error' || pushStatus === 'denied' ? 'warn' : 'info'}
          />
        ) : null}
        <Text style={styles.botText}>
          Payment decisions are always sent as phone alerts. Expiry, data and announcements follow the switches above.
        </Text>
        <BtnRow>
          <Btn
            label={pushStatus === 'checking' ? 'Checking phone alerts…' : 'Turn on phone alerts'}
            icon="bell-ring-outline"
            onPress={onEnablePush}
          />
        </BtnRow>
      </Card>

      <Card>
        <Title>Referrals</Title>
        {referrals?.available ? (
          <>
            <Text style={styles.botText}>
              Invite a friend. You earn {referrals.reward_days} free days when they join and pay. Invited: {referrals.invited} · Days earned: {referrals.earned}.
            </Text>
            <Text style={styles.mono} selectable>
              {referrals.link}
            </Text>
            <BtnRow>
              <Btn kind="small" label="Copy invite link" icon="content-copy" onPress={() => { Clipboard.setStringAsync(referrals.link || ''); show('Invite link copied'); }} />
              <Btn kind="small" label="Share on Telegram" icon="send" onPress={() => Linking.openURL(`https://t.me/share/url?url=${encodeURIComponent(referrals.link || '')}`)} />
            </BtnRow>
          </>
        ) : (
          <Text style={styles.botText}>{referrals?.text || 'Referrals need a Telegram account. Connect your bot account above.'}</Text>
        )}
      </Card>

      <Card>
        <Title>Help</Title>
        <Row label="How It Works" icon="information-outline" onPress={() => onOpenInfo('how')} />
        <Row label="Setup Guide" icon="cellphone-cog" onPress={() => onOpenInfo('setup')} />
        <Row label="Can't Connect?" icon="stethoscope" onPress={() => onOpenInfo('cant')} />
        <Row label="Tips & FAQ" icon="lightbulb-outline" onPress={() => onOpenInfo('tips')} />
        <Row label="Support" icon="lifebuoy" onPress={() => onOpenInfo('support')} />
        <Row label="Terms" icon="file-document-outline" onPress={() => onOpenInfo('terms')} />
      </Card>

      <Card>
        <Title>Owner</Title>
        <Row label="DEIZZEN" value="@deizzen" icon="account-star" onPress={() => Linking.openURL('https://t.me/deizzen')} />
        <Btn kind="ghost" label="Message @deizzen on Telegram" icon="send" onPress={() => Linking.openURL('https://t.me/deizzen')} />
      </Card>

      {me?.is_admin || data?.me?.is_admin ? (
        <Card>
          <Title>Admin</Title>
          <Btn label="Open Admin Panel" icon="shield-crown" onPress={onOpenAdmin} />
        </Card>
      ) : null}

      <Card>
        <Title>App updates</Title>
        <Row label="Version" value={APP_VERSION} />
        <Row label="Build" value={BUILD_NUMBER} />
        <Row label="Update ID" value={UPDATE_LABEL} />
        <Row label="Native runtime" value={RUNTIME_VERSION} />
        <Row label="Channel" value={CHANNEL} />
        <Pressable onPress={onCheck} disabled={busy} accessibilityRole="button" accessibilityLabel="Check for updates">
          <LinearGradient colors={busy ? ['#5E2A3C', '#3C1626'] : [theme.magenta, theme.primary, '#B22D4A']} start={{ x: 0.1, y: 0 }} end={{ x: 0.9, y: 1 }} style={styles.updateBtn}>
            <MaterialCommunityIcons name="cloud-refresh" size={20} color={theme.white} />
            <Text style={styles.updateBtnText}>
              {status.state === 'checking' ? 'Checking for updates…' : status.state === 'downloading' ? 'Downloading update…' : 'Check for updates'}
            </Text>
          </LinearGradient>
        </Pressable>
        {updateText ? <Text style={[styles.status, { color: TONE_COLOR[updateText.tone] }]}>{updateText.text}</Text> : null}
        {outcome?.kind === 'incompatible' ? (
          <Pressable onPress={() => Linking.openURL(RELEASES_URL)} style={styles.releaseBtn} accessibilityRole="link" accessibilityLabel="Open GitHub Releases">
            <MaterialCommunityIcons name="download" size={18} color={theme.cyan} />
            <Text style={styles.releaseText}>Open GitHub Releases</Text>
          </Pressable>
        ) : null}
        {!outcome && !busy ? (
          <Text style={styles.hint}>Checks for a new over-the-air update. If one is ready, the app downloads it and restarts.</Text>
        ) : null}
      </Card>

      <Pressable onPress={onSignOut} style={styles.signOutBtn} accessibilityRole="button" accessibilityLabel="Sign out of this phone">
        <MaterialCommunityIcons name="logout" size={20} color={theme.red} />
        <Text style={styles.signOutText}>Sign out</Text>
      </Pressable>
    </Screen>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  card: { marginBottom: 12 },
  avatarRing: { width: 68, height: 68, borderRadius: 34, borderWidth: 2, borderColor: theme.coral, alignItems: 'center', justifyContent: 'center' },
  name: { fontFamily: F.s, fontSize: 18, color: theme.white },
  meta: { fontFamily: F.r, fontSize: 12.5, color: theme.textDim, marginTop: 2 },
  camBtn: { width: 36, height: 36, borderRadius: 18, backgroundColor: theme.bgElevated, borderWidth: 1, borderColor: theme.coral, alignItems: 'center', justifyContent: 'center' },
  botText: { fontFamily: F.r, fontSize: 13, lineHeight: 19, color: theme.textDim, marginBottom: 6 },
  hint: { fontFamily: F.r, fontSize: 12.5, lineHeight: 18, color: theme.textMute, marginTop: 4, marginBottom: 8 },
  label: { fontFamily: F.m, fontSize: 12.5, color: theme.textDim, marginBottom: 5, marginTop: 6 },
  planRow: { borderWidth: 1, borderColor: 'rgba(232,85,109,0.3)', borderRadius: 12, padding: 10, marginBottom: 7, backgroundColor: theme.isDark ? 'rgba(36,22,49,0.5)' : 'rgba(255,255,255,0.6)' },
  planOn: { borderColor: theme.coral, backgroundColor: theme.isDark ? 'rgba(232,85,109,0.18)' : 'rgba(214,61,87,0.12)' },
  planLabel: { fontFamily: F.s, fontSize: 14, color: theme.white },
  planMeta: { fontFamily: F.r, fontSize: 12, color: theme.textDim, marginTop: 2 },
  orderBox: { marginTop: 12, padding: 10, borderRadius: 12, borderWidth: 1, borderColor: 'rgba(232,85,109,0.35)', backgroundColor: theme.isDark ? 'rgba(27,16,34,0.6)' : 'rgba(255,255,255,0.6)' },
  orderTitle: { fontFamily: F.s, fontSize: 13.5, color: theme.white, marginBottom: 4 },
  orderStatus: { fontFamily: F.m, fontSize: 12.5, color: theme.cyan, marginBottom: 6 },
  mono: { fontFamily: F.r, fontSize: 12, lineHeight: 17, color: theme.white, backgroundColor: theme.isDark ? 'rgba(18,10,24,0.7)' : 'rgba(243,231,239,0.7)', padding: 8, borderRadius: 8, marginBottom: 6 },
  updateBtn: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', height: 46, borderRadius: 14, marginTop: 12, borderWidth: 1.4, borderColor: 'rgba(255,177,142,0.7)' },
  updateBtnText: { fontFamily: F.s, fontSize: 14, color: theme.white, marginLeft: 8 },
  status: { fontFamily: F.r, fontSize: 13, lineHeight: 19, marginTop: 10 },
  releaseBtn: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', height: 42, borderRadius: 12, marginTop: 12, borderWidth: 1, borderColor: 'rgba(232,85,109,0.55)', backgroundColor: theme.isDark ? 'rgba(232,85,109,0.14)' : 'rgba(214,61,87,0.1)' },
  releaseText: { fontFamily: F.s, fontSize: 13.5, color: theme.cyan, marginLeft: 6 },
  signOutBtn: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', height: 48, borderRadius: 16, marginTop: 2, marginBottom: 12, borderWidth: 1.2, borderColor: 'rgba(255,59,78,0.55)', backgroundColor: 'rgba(255,59,78,0.12)' },
  signOutText: { fontFamily: F.s, fontSize: 14.5, color: theme.red, marginLeft: 8 },
  });
}
