import React, { useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import * as Clipboard from 'expo-clipboard';
import QRCode from 'react-native-qrcode-svg';
import { apiPost, describeApiError, PlanState } from '../api';
import { useToast } from '../components/Toast';
import { Btn, BtnRow, Card, Chips, ErrorLine, Input, Notice, Row, Screen, Title } from '../components/Kit';
import type { AccountDetail } from './AccountsScreen';
import { useTheme, F } from '../theme';

const PROTOCOLS = [
  { key: 'ssh', label: 'SSH' },
  { key: 'trojan', label: 'Trojan' },
  { key: 'vless', label: 'VLESS' },
  { key: 'vmess', label: 'VMess' },
];

export function CreateScreen({
  topInset,
  token,
  planState,
  initialProtocol,
  onCreated,
  onOpenProfile,
}: {
  topInset: number;
  token: string;
  planState: PlanState | null;
  initialProtocol?: string;
  onCreated: () => void;
  onOpenProfile: () => void;
}) {
  const theme = useTheme();
  const k = makeCreateStyles(theme);
  const { show } = useToast();
  const [protocol, setProtocol] = useState(initialProtocol || 'ssh');
  const [username, setUsername] = useState('');
  const [days, setDays] = useState('');
  const [dataGb, setDataGb] = useState('');
  const [devices, setDevices] = useState('');
  const [speed, setSpeed] = useState('');
  const [pwMode, setPwMode] = useState<'auto' | 'custom'>('auto');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AccountDetail | null>(null);
  const [receipt, setReceipt] = useState('');
  const [showQr, setShowQr] = useState(false);

  const ps = planState;
  const limits = ps?.limits;
  const mode = ps?.mode || 'none';
  const trial = ps?.trial;
  const isSsh = protocol === 'ssh';
  const protocolBlocked =
    mode === 'none' ||
    (ps && !ps.allowed_protocols.includes(protocol)) ||
    (mode === 'trial' && (isSsh ? !!trial?.ssh_used : !!trial?.xray_used));

  const resetForm = (keepProtocol = true) => {
    if (!keepProtocol) setProtocol('ssh');
    setUsername('');
    setDays('');
    setDataGb('');
    setDevices('');
    setSpeed('');
    setPassword('');
    setPwMode('auto');
    setResult(null);
    setReceipt('');
    setError(null);
  };

  const submit = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const body: Record<string, unknown> = { protocol };
      if (username.trim()) body.username = username.trim();
      if (days.trim()) body.days = Number(days);
      if (dataGb.trim()) body.data_gb = Number(dataGb);
      if (devices.trim()) body.device_limit = Number(devices);
      if (isSsh && speed.trim()) body.speed_mbps = Number(speed);
      if (isSsh && pwMode === 'custom' && password.trim()) body.password = password.trim();
      const res = await apiPost<{ account: AccountDetail; receipt: string }>('/app/create', body, token);
      setResult(res.account);
      setReceipt(res.receipt || res.account.receipt_text || '');
      onCreated();
      show('Account created');
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setBusy(false);
    }
  };

  if (result) {
    const active = result.status === 'active';
    return (
      <Screen topInset={topInset} title="Account ready">
        <Notice message="Your account is ready." tone="ok" />
        <Card>
          <Title>{result.label} account details</Title>
          <Row label="Username" value={result.username} mono />
          {isSsh && result.password ? <Row label="Password" value={result.password} mono /> : null}
          <Row label="Expires" value={result.expires_at ? result.expires_at.slice(0, 10) : '—'} />
          <Row label="Bandwidth" value={result.quota_bytes ? `${(result.quota_bytes / 1024 ** 3).toFixed(2)} GB` : 'Unlimited'} />
          {isSsh
            ? result.payloads.map((p) => (
                <View key={p.label} style={{ marginTop: 6 }}>
                  <Text style={k.sub}>{p.label}</Text>
                  <Text style={k.mono} selectable>
                    {p.value}
                  </Text>
                </View>
              ))
            : (
              <View style={{ marginTop: 6 }}>
                <Text style={k.sub}>Share link</Text>
                <Text style={k.mono} selectable>
                  {result.link || 'Set the server DOMAIN to make the share link.'}
                </Text>
              </View>
            )}
          {result.links.map((l) => (
            <Row key={l.label} label={l.label} value={l.value} />
          ))}
          <Text style={[k.sub, { marginTop: 8 }]}>Status: {active ? 'On' : result.status}</Text>
          <BtnRow>
            <Btn kind="small" label="Copy all" icon="content-copy" onPress={() => { Clipboard.setStringAsync(receipt); show('Copied'); }} />
            <Btn kind="small" label={showQr ? 'Hide QR' : 'Show QR'} icon="qrcode" onPress={() => setShowQr((v) => !v)} />
          </BtnRow>
          {showQr && result.qr_payload ? (
            <View style={k.qrWrap}>
              <QRCode value={result.qr_payload} size={180} backgroundColor="#FFFFFF" color="#000000" />
            </View>
          ) : null}
        </Card>
        <Btn label="Create another" icon="plus" onPress={() => resetForm(false)} />
        <Btn kind="ghost" label="Done" onPress={() => resetForm(true)} />
      </Screen>
    );
  }

  return (
    <Screen topInset={topInset} title="Create account">
      {ps ? (
        <Card contentStyle={{ paddingHorizontal: 14, paddingVertical: 8 }}>
          {mode === 'none' ? (
            <Text style={k.warn}>Your trial has ended and there is no active plan. Choose a plan in Profile to create accounts.</Text>
          ) : mode === 'trial' ? (
            <Text style={k.sub}>
              Free trial: 1 SSH and 1 Trojan, VLESS or VMess account for 2 days. SSH {trial?.ssh_used ? 'used' : 'free'} · Xray {trial?.xray_used ? 'used' : 'free'}.
            </Text>
          ) : (
            <Text style={k.sub}>
              {ps.plan_name}: {ps.days_left} days left · limit {limits?.max_accounts} accounts · max {limits?.max_days} days per account
              {limits?.quota_gb ? ` · ${limits.quota_gb} GB` : ''}
              {limits?.max_devices ? ` · ${limits.max_devices} devices` : ''}
            </Text>
          )}
        </Card>
      ) : null}

      {mode === 'none' ? (
        <>
          <Btn label="See plans in Profile" onPress={onOpenProfile} />
        </>
      ) : (
        <>
          <Text style={k.label}>Protocol</Text>
          <Chips options={PROTOCOLS} value={protocol} onChange={setProtocol} />
          {protocolBlocked ? (
            <Notice
              tone="warn"
              message={
                !ps?.allowed_protocols.includes(protocol)
                  ? 'This protocol is not included in your plan right now.'
                  : 'This trial slot is already used.'
              }
            />
          ) : null}
          <Input label="Username (empty = auto)" value={username} onChangeText={setUsername} placeholder="Auto" />
          <Input
            label={`Days (max ${limits?.max_days ?? 2})`}
            value={days}
            onChangeText={setDays}
            keyboardType="numeric"
            placeholder={`Max ${Math.min(limits?.max_days ?? 2, ps?.days_left || 2)}`}
          />
          <Input
            label={`Data in GB${limits?.quota_gb ? ` (max ${limits.quota_gb})` : ''}`}
            value={dataGb}
            onChangeText={setDataGb}
            keyboardType="decimal-pad"
            placeholder={limits?.quota_gb ? String(limits.quota_gb) : 'Unlimited'}
          />
          <Input
            label={`Device limit${limits?.max_devices ? ` (max ${limits.max_devices})` : ''}`}
            value={devices}
            onChangeText={setDevices}
            keyboardType="numeric"
            placeholder={limits?.max_devices ? String(limits.max_devices) : 'Unlimited'}
          />
          {isSsh ? (
            <>
              <Input
                label="Speed limit in Mbps (0 = unlimited)"
                value={speed}
                onChangeText={setSpeed}
                keyboardType="decimal-pad"
                placeholder="Unlimited"
              />
              <Text style={k.label}>SSH password</Text>
              <Chips
                options={[
                  { key: 'auto', label: 'Auto password' },
                  { key: 'custom', label: 'My password' },
                ]}
                value={pwMode}
                onChange={(v) => setPwMode(v as 'auto' | 'custom')}
              />
              {pwMode === 'custom' ? (
                <Input label="Password (3 to 12 characters)" value={password} onChangeText={setPassword} placeholder="Your password" />
              ) : null}
            </>
          ) : null}
          <ErrorLine message={error} />
          <Btn
            label={`Create ${PROTOCOLS.find((p) => p.key === protocol)?.label || ''} account`}
            busy={busy}
            disabled={protocolBlocked}
            onPress={submit}
          />
        </>
      )}
    </Screen>
  );
}

function makeCreateStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  label: { fontFamily: F.m, fontSize: 12.5, color: theme.textDim, marginBottom: 5 },
  sub: { fontFamily: F.r, fontSize: 12.5, lineHeight: 18, color: theme.textDim, marginBottom: 4 },
  warn: { fontFamily: F.m, fontSize: 13, lineHeight: 19, color: '#FFB454' },
  mono: { fontFamily: F.r, fontSize: 12, lineHeight: 17, color: theme.white, backgroundColor: theme.isDark ? 'rgba(17,16,22,0.7)' : 'rgba(250,246,242,0.7)', padding: 8, borderRadius: 8 },
  qrWrap: { alignItems: 'center', marginTop: 12, backgroundColor: '#FFFFFF', padding: 12, borderRadius: 16, alignSelf: 'center' },
  });
}
