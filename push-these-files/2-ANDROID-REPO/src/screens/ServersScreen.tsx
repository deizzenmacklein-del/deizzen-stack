import React, { useCallback, useEffect, useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import * as Clipboard from 'expo-clipboard';
import { apiGet, apiPost, describeApiError } from '../api';
import { useToast } from '../components/Toast';
import { Btn, BtnRow, Busy, Card, Chips, confirm, Empty, ErrorLine, Input, Notice, Row, Screen, Title, makeK } from '../components/Kit';
import { useTheme, F } from '../theme';

type ServersData = {
  health: { score_percent: number; checks_passed: number; checks_total: number; server_up: boolean; speed_mbps: number | null } | null;
  stats: { server_count: number; active_accounts: number; total_accounts: number; online_users: number } | null;
  server: { domain: string; ssh_ws_port: string; tls_port: string; server_message: string };
  protocols: { name: string; state: any }[];
  maintenance: boolean;
  latest_speed: null | { ping_ms: number | null; download_mbps: number | null; upload_mbps: number | null; server_name: string | null; result_url: string | null; measured_at: string | null };
  is_admin: boolean;
  speed_running: boolean;
};

type AdminServer = {
  server: Record<string, any>;
  vps_expiry: string | null;
  vps_days_left: number | null;
  torrent_blocked: boolean;
  backups: any[];
  notices: any[];
  maintenance: boolean;
};

function Bar({ label, pct, detail }: { label: string; pct: number | null | undefined; detail?: string }) {
  const theme = useTheme();
  const k = makeK(theme);
  const st = makeStyles(theme);
  const value = typeof pct === 'number' && Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0;
  return (
    <View style={{ marginBottom: 10 }}>
      <Text style={st.barLabel}>
        {label}: {typeof pct === 'number' ? `${value.toFixed(0)}%` : '—'} {detail || ''}
      </Text>
      <View style={k.bar}>
        <View style={[k.barFill, { width: `${value}%` }]} />
      </View>
    </View>
  );
}

export function ServersScreen({ topInset, token, onBack }: { topInset: number; token: string; onBack?: () => void }) {
  const theme = useTheme();
  const st = makeStyles(theme);
  const { show } = useToast();
  const [data, setData] = useState<ServersData | null>(null);
  const [admin, setAdmin] = useState<AdminServer | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState('');
  const [runId, setRunId] = useState<string | null>(null);
  const [runUrl, setRunUrl] = useState('');
  const [run, setRun] = useState<any>(null);
  const [noticeText, setNoticeText] = useState('');
  const [noticeMinutes, setNoticeMinutes] = useState('30');
  const [noticeAudience, setNoticeAudience] = useState('all');
  const [vpsDate, setVpsDate] = useState('');
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiGet<ServersData>('/app/servers', token);
      setData(res);
      if (res.is_admin) {
        try {
          const a = await apiGet<AdminServer>('/admin/server', token);
          setAdmin(a);
          setVpsDate(a.vps_expiry || '');
        } catch {
          setAdmin(null);
        }
      }
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    load();
  }, [load, tick]);

  useEffect(() => {
    return () => {
      if (timer.current) clearInterval(timer.current);
    };
  }, []);

  const poll = useCallback(
    async (id: string) => {
      try {
        const res = await apiGet<{ run: any }>(`/app/servers/speedtest/${id}`, token);
        setRun(res.run);
        if (res.run && (res.run.status === 'finished' || res.run.status === 'error' || res.run.status === 'failed')) {
          if (timer.current) {
            clearInterval(timer.current);
            timer.current = null;
          }
          setTick((t) => t + 1);
        }
      } catch {
        // keep polling
      }
    },
    [token],
  );

  const startSpeed = async () => {
    if (busy) return;
    setBusy('speed');
    setMsg(null);
    setError(null);
    try {
      const res = await apiPost<{ run_id: string; url: string }>('/app/servers/speedtest', {}, token);
      setRunId(res.run_id);
      setRunUrl(res.url || '');
      setRun(null);
      poll(res.run_id);
      if (timer.current) clearInterval(timer.current);
      timer.current = setInterval(() => poll(res.run_id), 2000);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setBusy('');
    }
  };

  const adminAction = async (key: string, path: string, body: Record<string, unknown>, okText: string) => {
    if (busy) return;
    setBusy(key);
    setMsg(null);
    setError(null);
    try {
      await apiPost(path, body, token);
      setMsg(okText);
      setTick((t) => t + 1);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setBusy('');
    }
  };

  if (loading && !data) {
    return (
      <Screen topInset={topInset} title="Servers">
        <Busy />
      </Screen>
    );
  }

  const health = data?.health || null;
  const stats = data?.stats || null;
  return (
    <Screen topInset={topInset} title="Servers" right={<Btn kind="small" label="Refresh" icon="refresh" onPress={() => setTick((t) => t + 1)} />}>
      {error ? <ErrorLine message={error} /> : null}
      <Notice message={msg} tone="ok" />

      <Card>
        <Title>Server status</Title>
        <Row label="Status" value={health ? (health.server_up ? 'Online' : 'Offline') : 'Not available'} />
        <Row label="Health" value={health ? `${health.score_percent}% (${health.checks_passed}/${health.checks_total} checks)` : 'Not available'} />
        <Row label="Domain" value={data?.server.domain || '—'} />
        <Row label="Servers" value={stats ? String(stats.server_count) : '—'} />
        <Row label="Online users" value={stats ? String(stats.online_users) : '—'} />
        <Row label="Active accounts" value={stats ? `${stats.active_accounts} of ${stats.total_accounts}` : '—'} />
        {data?.server.server_message ? <Notice message={`Server message: ${data.server.server_message}`} /> : null}
        {data?.maintenance ? <Notice tone="warn" message="Maintenance is on." /> : null}
      </Card>

      <Card>
        <Title>Protocols</Title>
        {(data?.protocols || []).map((p) => (
          <Row key={p.name} label={String(p.name).toUpperCase()} value={p.state === true ? 'On' : p.state === false ? 'Off' : String(p.state ?? '—')} />
        ))}
        {!data?.protocols?.length ? <Empty text="No protocol data." /> : null}
      </Card>

      <Card>
        <Title>Speed test</Title>
        <Text style={st.sub}>This test uses data and may slow connected users for a short time. It takes about 30 to 60 seconds. Only one test runs at a time. The share link works for 24 hours.</Text>
        {data?.latest_speed ? (
          <>
            <Row label="Last download" value={data.latest_speed.download_mbps != null ? `${data.latest_speed.download_mbps} Mbps` : '—'} />
            <Row label="Last upload" value={data.latest_speed.upload_mbps != null ? `${data.latest_speed.upload_mbps} Mbps` : '—'} />
            <Row label="Last ping" value={data.latest_speed.ping_ms != null ? `${data.latest_speed.ping_ms} ms` : '—'} />
            {data.latest_speed.measured_at ? <Row label="Tested" value={String(data.latest_speed.measured_at).slice(0, 16).replace('T', ' ')} /> : null}
          </>
        ) : (
          <Text style={st.sub}>No speed test result yet.</Text>
        )}
        <Btn label={busy === 'speed' ? 'Starting…' : 'Start speed test'} icon="speedometer" busy={busy === 'speed'} onPress={startSpeed} />
        {runUrl ? (
          <>
            <Text style={[st.sub, { marginTop: 10 }]}>Live share link</Text>
            <Text style={st.mono} selectable>
              {runUrl}
            </Text>
            <BtnRow>
              <Btn kind="small" label="Copy link" icon="content-copy" onPress={() => { Clipboard.setStringAsync(runUrl); show('Speed test link copied'); }} />
            </BtnRow>
          </>
        ) : null}
        {run ? (
          <View style={{ marginTop: 8 }}>
            <Row label="Phase" value={String(run.phase || run.status || '—')} />
            <Row label="Ping" value={run.ping_ms != null ? `${run.ping_ms} ms` : '—'} />
            <Row label="Download" value={run.download_mbps != null ? `${run.download_mbps} Mbps` : '—'} />
            <Row label="Upload" value={run.upload_mbps != null ? `${run.upload_mbps} Mbps` : '—'} />
            {run.server_name ? <Row label="Server" value={String(run.server_name)} /> : null}
            {run.error ? <Notice tone="warn" message={String(run.error)} /> : null}
          </View>
        ) : null}
      </Card>

      {data?.is_admin ? (
        <>
          <Card>
            <Title>Admin: server load</Title>
            <Bar label="CPU" pct={admin?.server.cpu_pct} detail={admin?.server.cpu_cores ? `(${admin.server.cpu_cores} cores)` : ''} />
            <Bar label="RAM" pct={admin?.server.ram_pct} detail={admin?.server.ram_total_gb ? `(${admin.server.ram_used_gb} of ${admin.server.ram_total_gb} GB)` : ''} />
            <Bar label="Disk" pct={admin?.server.disk_pct} detail={admin?.server.disk_total_gb ? `(${admin.server.disk_used_gb} of ${admin.server.disk_total_gb} GB)` : ''} />
            {admin?.server.uptime ? <Row label="Uptime" value={String(admin.server.uptime)} /> : null}
            {admin?.server.os ? <Row label="OS" value={String(admin.server.os)} /> : null}
            {admin?.server.monthly_total ? <Row label="Traffic this month" value={String(admin.server.monthly_total)} /> : null}
          </Card>

          <Card>
            <Title>Admin: maintenance and notice</Title>
            <Row label="Maintenance" value={data.maintenance ? 'On' : 'Off'} />
            <BtnRow>
              <Btn
                kind={data.maintenance ? 'ghost' : 'danger'}
                label={data.maintenance ? 'Turn maintenance off' : 'Turn maintenance on'}
                onPress={() =>
                  confirm(
                    data.maintenance ? 'Turn maintenance off?' : 'Turn maintenance on?',
                    'Users will see the maintenance state in the app.',
                    () => adminAction('maint', '/admin/maintenance', { on: !data.maintenance }, data.maintenance ? 'Maintenance off' : 'Maintenance on'),
                  )
                }
              />
            </BtnRow>
            <Input label="Notice message" value={noticeText} onChangeText={setNoticeText} placeholder="Server notice for users" multiline />
            <Input label="Duration in minutes (1 to 720)" value={noticeMinutes} onChangeText={setNoticeMinutes} keyboardType="numeric" />
            <Text style={st.label}>Audience</Text>
            <Chips options={[{ key: 'all', label: 'Everyone' }, { key: 'active', label: 'Active only' }]} value={noticeAudience} onChange={setNoticeAudience} />
            <Btn
              label="Send notice"
              busy={busy === 'notice'}
              onPress={() => adminAction('notice', '/admin/notice', { audience: noticeAudience, duration_min: Number(noticeMinutes) || 30, message: noticeText.trim() }, 'Notice saved and sent to app users')}
            />
          </Card>

          <Card>
            <Title>Admin: VPS expiry</Title>
            <Row label="Expiry date" value={admin?.vps_expiry || 'Not set'} />
            <Row label="Days left" value={admin?.vps_days_left != null ? String(admin.vps_days_left) : '—'} />
            <Input label="Set date (YYYY-MM-DD)" value={vpsDate} onChangeText={setVpsDate} placeholder="2027-01-01" />
            <BtnRow>
              <Btn kind="small" label="Save date" onPress={() => adminAction('vps', '/admin/vps-expiry', { date: vpsDate.trim() }, 'VPS expiry saved')} />
              <Btn kind="small" label="Clear" onPress={() => adminAction('vps', '/admin/vps-expiry', { date: '' }, 'VPS expiry cleared')} />
            </BtnRow>
          </Card>

          <Card>
            <Title>Admin: torrent blocking</Title>
            <Row label="BitTorrent blocking" value={admin?.torrent_blocked ? 'On' : 'Off'} />
            <BtnRow>
              <Btn
                kind="small"
                label={admin?.torrent_blocked ? 'Turn blocking off' : 'Turn blocking on'}
                onPress={() => adminAction('torrent', '/admin/torrent', { on: !admin?.torrent_blocked }, admin?.torrent_blocked ? 'Blocking off' : 'Blocking on')}
              />
            </BtnRow>
          </Card>

          <Card>
            <Title>Admin: backup and restore</Title>
            <Btn
              label="Back up now"
              busy={busy === 'backup'}
              onPress={() => confirm('Create a backup now?', 'A backup of the database and configuration is made on the server.', () => adminAction('backup', '/admin/server/action', { action: 'backup', confirm: true }, 'Backup created'))}
            />
            {(admin?.backups || []).map((b: any) => (
              <Row
                key={b.filename || b.name}
                label={String(b.filename || b.name)}
                value={`${b.size ? `${Math.round(Number(b.size) / 1024)} KB` : ''} Restore`}
                onPress={() =>
                  confirm('Restore this backup?', `Server data goes back to ${b.filename || b.name}. Services restart. Days of downtime: none expected.`, () =>
                    adminAction('restore', '/admin/server/action', { action: 'restore', confirm: true, filename: b.filename || b.name }, 'Restore started'),
                  )
                }
              />
            ))}
            {!admin?.backups?.length ? <Empty text="No backups on the server yet." /> : null}
          </Card>
        </>
      ) : null}
    </Screen>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  sub: { fontFamily: F.r, fontSize: 12.5, lineHeight: 18, color: theme.textDim, marginBottom: 5 },
  label: { fontFamily: F.m, fontSize: 12.5, color: theme.textDim, marginBottom: 5 },
  mono: { fontFamily: F.r, fontSize: 12, lineHeight: 17, color: theme.white, backgroundColor: theme.isDark ? 'rgba(18,10,24,0.7)' : 'rgba(243,231,239,0.7)', padding: 8, borderRadius: 8, marginBottom: 6 },
  barLabel: { fontFamily: F.r, fontSize: 12.5, color: theme.textDim },
  });
}
