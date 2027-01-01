import React, { useCallback, useEffect, useState } from 'react';
import { Linking, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { apiGet, apiPost, describeApiError } from '../api';
import { Btn, Busy, Card, Empty, ErrorLine, Notice, Row, Screen, Title } from '../components/Kit';
import { useTheme, F } from '../theme';

export type InfoTopic = 'how' | 'setup' | 'cant' | 'tips' | 'support' | 'terms';

const INFO: Record<InfoTopic, { title: string; body: string[] }> = {
  how: {
    title: 'How It Works',
    body: [
      '1. Create your account in the app or log in with your username and password.',
      '2. New accounts get a free 2-day trial: one SSH account and one Trojan, VLESS or VMess account.',
      '3. Pick a plan to continue after the trial. Pay by M-Pesa to Pochi la Biashara 0114489522.',
      '4. Paste the M-Pesa code or message in the app. DEIZZEN confirms it, then your days are applied.',
      '5. Create your accounts and copy the details into your VPN app (HTTP Custom, v2rayN, Clash and others).',
      '6. Renew or top up any time. You get a 12-hour warning before an account ends. Sessions end at expiry.',
      '7. No access request or join approval is needed in the app.',
    ],
  },
  setup: {
    title: 'Setup Guide',
    body: [
      'SSH (HTTP Custom): copy Payload 1 and Payload 2 from your SSH account, the host and the SSH-WS port. Set the SSH username and password in the app.',
      'Trojan / VLESS / VMess: copy the share link from the account, or scan its QR code. Import it into v2rayN, Clash, HTTP Injector or another client that supports the protocol.',
      'Turn TLS on for Xray links. The port is 443 and the transport is WebSocket.',
      'Only one Xray slot is used per account: Trojan, VLESS or VMess all count as the Xray slot.',
    ],
  },
  cant: {
    title: "Can't Connect?",
    body: [
      'Check that the account is On in My Accounts and that days are left.',
      'Check your data: an account turns off when it uses all of its GB. Top up to turn it back on.',
      'Check that you copied the password, payload and port exactly.',
      'Turn the account off and on again, then reconnect.',
      'Restart your VPN app and try mobile data instead of Wi-Fi.',
      'Still stuck? Message @deizzen on Telegram or WhatsApp.',
    ],
  },
  tips: {
    title: 'Tips & FAQ',
    body: [
      'One trial per phone or imported Telegram account: 1 SSH and 1 Xray account for 2 days.',
      'Standard allows 2 accounts per user.',
      'SSH speed limits apply per connection. Set 0 for unlimited.',
      'Device limits apply to SSH accounts: 1, 2 or unlimited.',
      'Keep your username and password private. Use Reset ID if a link or password leaks.',
      'Expiry reminders, data warnings and announcements can be turned on or off in Profile.',
    ],
  },
  support: {
    title: 'Support',
    body: [
      'Owner: DEIZZEN (@deizzen)',
      'Telegram: https://t.me/deizzen',
      'WhatsApp: https://wa.me/254114489522',
      'Payments: M-Pesa Pochi la Biashara 0114489522',
      'Send your app username and a clear screenshot of the problem. Never send your password.',
    ],
  },
  terms: {
    title: 'Terms of Use',
    body: [
      'Use the service for lawful activity only. Do not use it for fraud, abuse, spam or attacks.',
      'BitTorrent is blocked on SSH accounts. Do not try to bypass the block.',
      'Sharing an account beyond its device limit is not allowed.',
      'Payments are confirmed by DEIZZEN after the M-Pesa message is checked.',
      'Trial accounts end automatically after 2 days. Sessions end at expiry.',
      'DEIZZEN may suspend or block an account that breaks these terms.',
      'Tap I Agree in Profile to accept these terms.',
    ],
  },
};

export function InfoScreen({ topInset, topic, onBack, onAgree }: { topInset: number; topic: InfoTopic; onBack: () => void; onAgree?: () => void }) {
  const theme = useTheme();
  const st = makeStyles(theme);
  const info = INFO[topic];
  return (
    <Screen topInset={topInset} title={info.title} onBack={onBack}>
      <Card>
        {info.body.map((line, i) => (
          <Text key={i} style={st.para} selectable>
            {line}
          </Text>
        ))}
      </Card>
      {topic === 'support' ? (
        <>
          <Btn label="Open @deizzen on Telegram" icon="send" onPress={() => Linking.openURL('https://t.me/deizzen')} />
          <Btn kind="ghost" label="Open WhatsApp" icon="whatsapp" onPress={() => Linking.openURL('https://wa.me/254114489522')} />
        </>
      ) : null}
      {topic === 'terms' && onAgree ? <Btn label="I Agree" icon="check" onPress={onAgree} /> : null}
      {topic === 'terms' && !onAgree ? (
        <Btn kind="ghost" label="Read terms again" icon="book" onPress={() => {}} />
      ) : null}
    </Screen>
  );
}

export function NotificationsScreen({ topInset, token, onBack }: { topInset: number; token: string; onBack: () => void }) {
  const theme = useTheme();
  const st = makeStyles(theme);
  const [notes, setNotes] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiGet<{ notifications: any[] }>('/app/notifications', token);
      setNotes(res.notifications || []);
      await apiPost('/app/profile/notifications/seen', {}, token).catch(() => {});
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <Screen topInset={topInset} title="Notifications" onBack={onBack}>
      {error ? <ErrorLine message={error} /> : null}
      {loading && !notes.length ? <Busy /> : null}
      {!loading && !notes.length ? <Empty text="No notifications yet." /> : null}
      {notes.map((n, i) => (
        <Card key={`${n.source}-${n.id}-${i}`} contentStyle={{ padding: 13 }}>
          <View style={{ flexDirection: 'row', alignItems: 'center', marginBottom: 4 }}>
            <MaterialCommunityIcons name={n.seen ? 'bell-outline' : 'bell-ring'} size={16} color={n.seen ? theme.textMute : theme.cyan} />
            <Text style={st.noteKind}>{String(n.kind || 'notice').replace(/_/g, ' ')}</Text>
            <Text style={st.noteTime}>{String(n.created_at || '').slice(0, 16).replace('T', ' ')}</Text>
          </View>
          <Text style={st.noteText}>{String(n.text || '')}</Text>
        </Card>
      ))}
    </Screen>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  para: { fontFamily: F.r, fontSize: 13.5, lineHeight: 21, color: theme.textDim, marginBottom: 10 },
  noteKind: { fontFamily: F.s, fontSize: 12.5, color: theme.white, marginLeft: 6, flex: 1, textTransform: 'capitalize' },
  noteTime: { fontFamily: F.r, fontSize: 11.5, color: theme.textMute },
  noteText: { fontFamily: F.r, fontSize: 13.5, lineHeight: 20, color: theme.textDim },
  });
}
