import React, { useCallback, useEffect, useState } from 'react';
import { Image, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Avatar } from '../components/Avatar';
import { CloudStackLogo } from '../components/Logo';
import { Card, ErrorLine, Screen } from '../components/Kit';
import { useToast } from '../components/Toast';
import { describeApiError, fetchCommunityFeed, fetchPeople, toggleCommunityLike, type CommunityPost, type Person } from '../api';
import type { HomeScreenData } from '../data';
import { useTheme, F } from '../theme';

type Props = {
  topInset: number;
  token: string;
  data: HomeScreenData;
  photoUri: string | null;
  onPickPhoto: () => void;
  onRefresh: () => void;
  onOpenProfile: () => void;
  onOpenAccounts: () => void;
  onOpenServers: () => void;
  onOpenNotifications: () => void;
  onOpenAdmin: () => void;
  onOpenChat: () => void;
  onCreate: (protocol?: string) => void;
};

function greeting(): string {
  const h = new Date().getHours();
  if (h < 12) return 'Good morning';
  if (h < 17) return 'Good afternoon';
  return 'Good evening';
}

function shortTime(ts: string): string {
  const t = String(ts || '');
  const d = t.slice(0, 10);
  const tm = t.slice(11, 16);
  if (!d) return '';
  const today = new Date().toISOString().slice(0, 10);
  return d === today ? tm : d.slice(5);
}

export function HomeScreen({
  topInset,
  token,
  data,
  photoUri,
  onPickPhoto,
  onRefresh,
  onOpenProfile,
  onOpenAccounts,
  onOpenServers,
  onOpenNotifications,
  onOpenAdmin,
  onOpenChat,
  onCreate,
}: Props) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const insets = useSafeAreaInsets();
  void insets;
  const { show } = useToast();
  const hd = data.data;
  const me = hd?.me || null;
  const ps = me?.plan_state || null;
  const name = me?.first_name || me?.username || 'there';
  const unread = hd ? hd.unread : null;
  const showBadge = typeof unread === 'number' && unread > 0;

  const [people, setPeople] = useState<Person[]>([]);
  const [posts, setPosts] = useState<CommunityPost[]>([]);
  const [feedLoading, setFeedLoading] = useState(false);
  const [feedError, setFeedError] = useState<string | null>(null);

  const loadSocial = useCallback(async () => {
    if (!token) return;
    setFeedLoading(true);
    try {
      const [pRes, fRes] = await Promise.all([
        fetchPeople(token, '', 0),
        fetchCommunityFeed(token),
      ]);
      setPeople((pRes.people || []).slice(0, 12));
      setPosts((fRes.posts || []).slice(0, 8));
      setFeedError(null);
    } catch (err) {
      setFeedError(describeApiError(err));
    } finally {
      setFeedLoading(false);
    }
  }, [token]);

  useEffect(() => {
    let alive = true;
    (async () => { if (alive) await loadSocial(); })();
    return () => { alive = false; };
  }, [loadSocial, data]);

  return (
    <Screen topInset={topInset}>
      <View>
        {/* Top navigation */}
        <View style={styles.topRow}>
          <View style={styles.brand}>
            <CloudStackLogo width={54} height={36} />
            <View style={{ marginLeft: 6 }}>
              <Text style={[styles.brandTop, { color: theme.white }]}>DEIZZEN</Text>
              <Text style={[styles.brandBottom, { color: theme.cyan }]}>STACK</Text>
            </View>
          </View>
          <View style={styles.topActions}>
            <Pressable style={styles.iconBtn} onPress={onOpenAccounts} accessibilityRole="button" accessibilityLabel="Search and discover">
              <MaterialCommunityIcons name="magnify" size={24} color={theme.textDim} />
            </Pressable>
            <Pressable style={styles.iconBtn} onPress={onOpenNotifications} accessibilityRole="button" accessibilityLabel="Notifications">
              <MaterialCommunityIcons name="bell-outline" size={24} color={theme.textDim} />
              {showBadge ? <View style={styles.badge}><Text style={styles.badgeText}>{unread > 99 ? '99+' : unread}</Text></View> : null}
            </Pressable>
            <Pressable onPress={onOpenProfile} accessibilityRole="button" accessibilityLabel="Open profile">
              <Avatar size={34} uri={photoUri} />
            </Pressable>
          </View>
        </View>

        <Text style={[styles.greet, { color: theme.textDim }]}>
          {greeting()}, <Text style={{ fontFamily: F.s, color: theme.white }}>{name}</Text>
        </Text>

        {hd?.maintenance ? (
          <Card contentStyle={{ padding: 12 }}>
            <Text style={styles.maint}>Maintenance is on. Some services may be paused.</Text>
          </Card>
        ) : null}
        {hd?.server?.server_message ? (
          <Card contentStyle={{ padding: 12 }}>
            <Text style={[styles.serverMsg, { color: theme.textDim }]}>{hd.server.server_message}</Text>
          </Card>
        ) : null}
        {data.error ? <ErrorLine message={data.error} /> : null}

        {/* Members / stories-style row (real people only) */}
        <View style={styles.sectionHead}>
          <Text style={[styles.sectionTitle, { color: theme.white }]}>Members</Text>
          <Pressable onPress={onOpenAccounts} accessibilityRole="button" accessibilityLabel="See all members">
            <Text style={[styles.sectionLink, { color: theme.electric }]}>See all</Text>
          </Pressable>
        </View>
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.storyRow}>
          <Pressable style={styles.storyItem} onPress={onPickPhoto} accessibilityRole="button" accessibilityLabel="Your photo">
            <View style={[styles.storyRing, { borderColor: theme.electric }]}>
              <Avatar size={58} uri={photoUri} />
            </View>
            <Text style={[styles.storyName, { color: theme.textDim }]} numberOfLines={1}>You</Text>
          </Pressable>
          {people.map((p) => (
            <Pressable key={p.id} style={styles.storyItem} onPress={() => onOpenAccounts()} accessibilityRole="button" accessibilityLabel={p.display_name}>
              <View style={[styles.storyRing, { borderColor: p.online ? '#2BE38A' : 'rgba(74,150,255,0.35)' }]}>
                {p.avatar_url ? (
                  <Image source={{ uri: p.avatar_url }} style={{ width: 58, height: 58, borderRadius: 29 }} />
                ) : (
                  <View style={[styles.storyPlaceholder, { backgroundColor: theme.bgElevated }]}>
                    <Text style={{ fontFamily: F.b, fontSize: 18, color: theme.white }}>{(p.display_name || p.username || 'M').slice(0, 1).toUpperCase()}</Text>
                  </View>
                )}
              </View>
              <Text style={[styles.storyName, { color: theme.textDim }]} numberOfLines={1}>{p.display_name || p.username}</Text>
            </Pressable>
          ))}
        </ScrollView>

        {/* DEIZZEN Services */}
        <View style={styles.sectionHead}>
          <Text style={[styles.sectionTitle, { color: theme.white }]}>DEIZZEN Services</Text>
          <Pressable onPress={onOpenAccounts} accessibilityRole="button" accessibilityLabel="Open My Stack">
            <Text style={[styles.sectionLink, { color: theme.electric }]}>My Stack</Text>
          </Pressable>
        </View>
        <Card contentStyle={{ padding: 14 }}>
          <Text style={[styles.serviceLead, { color: theme.textDim }]}>Secure connection services by DEIZZEN. Manage your access in one place.</Text>
          <View style={styles.protocolRow}>
            {(hd?.protocols || []).map((p) => (
              <Pressable key={p.key} style={[styles.protocolChip, { borderColor: theme.cardBorder[1], backgroundColor: theme.bgElevated }]} onPress={() => onCreate(p.key)} accessibilityRole="button" accessibilityLabel={`Create ${p.label}`}>
                <Text style={[styles.protocolText, { color: theme.white }]}>{p.label}</Text>
              </Pressable>
            ))}
          </View>
          <View style={styles.serviceActions}>
            <Pressable style={[styles.primaryAction, { backgroundColor: theme.primary }]} onPress={() => onCreate('')} accessibilityRole="button" accessibilityLabel="Create account">
              <MaterialCommunityIcons name="plus-circle-outline" size={18} color="#fff" />
              <Text style={styles.primaryActionText}>Create account</Text>
            </Pressable>
            <Pressable style={[styles.secondaryAction, { borderColor: theme.cardBorder[1] }]} onPress={onOpenAccounts} accessibilityRole="button" accessibilityLabel="Manage accounts">
              <Text style={[styles.secondaryActionText, { color: theme.white }]}>Manage</Text>
            </Pressable>
          </View>
          {ps ? <Text style={[styles.planNote, { color: theme.textMute }]}>Plan: {ps.mode === 'none' ? 'No active plan' : ps.plan_name} · Accounts: {ps.owned}{ps.mode === 'paid' || ps.mode === 'admin' ? ` of ${ps.limits.max_accounts}` : ''}</Text> : null}
        </Card>

        {/* Quick access */}
        <View style={styles.quickRow}>
          <QuickIcon icon="server-network" label="Servers" color={theme.electric} onPress={onOpenServers} theme={theme} />
          <QuickIcon icon="message-text-outline" label="Messages" color="#7C8CFF" onPress={onOpenChat} theme={theme} />
          <QuickIcon icon="account-circle-outline" label="Profile" color="#C084FC" onPress={onOpenProfile} theme={theme} />
          {hd?.me?.is_admin ? <QuickIcon icon="shield-crown-outline" label="Admin" color="#FFB454" onPress={onOpenAdmin} theme={theme} /> : <QuickIcon icon="bell-outline" label="Alerts" color="#34D399" onPress={onOpenNotifications} theme={theme} />}
        </View>

        {/* Community feed (real posts) */}
        <View style={styles.sectionHead}>
          <Text style={[styles.sectionTitle, { color: theme.white }]}>Community feed</Text>
          <Pressable onPress={onOpenChat} accessibilityRole="button" accessibilityLabel="Open messages">
            <Text style={[styles.sectionLink, { color: theme.electric }]}>Open chat</Text>
          </Pressable>
        </View>
        {feedError ? <ErrorLine message={feedError} /> : null}
        {feedLoading ? <Text style={[styles.planNote, { color: theme.textDim }]}>Loading feed…</Text> : null}
        {posts.length === 0 && !feedLoading ? (
          <Card contentStyle={{ padding: 14 }}>
            <Text style={{ fontFamily: F.r, fontSize: 13, lineHeight: 20, color: theme.textDim }}>No community posts yet. Be the first to share in Discover.</Text>
          </Card>
        ) : null}
        {posts.map((p) => (
          <Card key={p.id} contentStyle={{ padding: 12 }}>
            <View style={styles.postHead}>
              <View style={[styles.postAvatar, { backgroundColor: theme.bgElevated }]}><Text style={{ fontFamily: F.b, fontSize: 14, color: theme.white }}>{(p.author_name || 'M').slice(0, 1).toUpperCase()}</Text></View>
              <View style={{ flex: 1 }}>
                <Text style={[styles.postAuthor, { color: theme.white }]}>{p.author_name}</Text>
                <Text style={[styles.postTime, { color: theme.textMute }]}>{shortTime(p.created_at)}</Text>
              </View>
            </View>
            <Text style={[styles.postText, { color: theme.textDim }]}>{p.text}</Text>
            <View style={styles.postActions}>
              <Pressable onPress={async () => { try { const r = await toggleCommunityLike(token, p.id); setPosts((prev) => prev.map((x) => x.id === p.id ? { ...x, liked: r.liked, like_count: r.like_count } : x)); } catch (e) { show(describeApiError(e)); } }} accessibilityRole="button" accessibilityLabel="Like">
                <View style={styles.postAction}><MaterialCommunityIcons name={p.liked ? 'heart' : 'heart-outline'} size={18} color={p.liked ? '#EF4444' : theme.textDim} /><Text style={[styles.postActionText, { color: theme.textDim }]}>{p.like_count}</Text></View>
              </Pressable>
              <View style={styles.postAction}><MaterialCommunityIcons name="comment-outline" size={18} color={theme.textDim} /><Text style={[styles.postActionText, { color: theme.textDim }]}>{p.comment_count}</Text></View>
            </View>
          </Card>
        ))}
      </View>
    </Screen>
  );
}

function QuickIcon({ icon, label, color, onPress, theme }: { icon: any; label: string; color: string; onPress: () => void; theme: ReturnType<typeof useTheme> }) {
  return (
    <Pressable style={stylesQuick.item} onPress={onPress} accessibilityRole="button" accessibilityLabel={label}>
      <View style={[stylesQuick.circle, { backgroundColor: theme.bgElevated, borderColor: theme.cardBorder[1] }]}>
        <MaterialCommunityIcons name={icon} size={22} color={color} />
      </View>
      <Text style={[stylesQuick.label, { color: theme.textDim }]}>{label}</Text>
    </Pressable>
  );
}

const stylesQuick = StyleSheet.create({
  item: { flex: 1, alignItems: 'center' },
  circle: { width: 52, height: 52, borderRadius: 18, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
  label: { fontFamily: F.m, fontSize: 11, marginTop: 6 },
});

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
    topRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingTop: 10, paddingBottom: 18 },
    brand: { flexDirection: 'row', alignItems: 'center' },
    brandTop: { fontFamily: F.b, fontSize: 17, lineHeight: 20, letterSpacing: 1.8 },
    brandBottom: { fontFamily: F.b, fontSize: 17, lineHeight: 20, letterSpacing: 2.8 },
    topActions: { flexDirection: 'row', alignItems: 'center', gap: 10 },
    iconBtn: { width: 36, height: 36, alignItems: 'center', justifyContent: 'center' },
    badge: { position: 'absolute', top: -2, right: -2, minWidth: 16, height: 16, borderRadius: 8, backgroundColor: '#EF4444', alignItems: 'center', justifyContent: 'center', paddingHorizontal: 3 },
    badgeText: { fontFamily: F.b, fontSize: 9, color: '#fff' },
    greet: { fontFamily: F.r, fontSize: 17, lineHeight: 25, marginBottom: 20 },
    maint: { fontFamily: F.m, fontSize: 13, color: '#FFB454' },
    serverMsg: { fontFamily: F.r, fontSize: 13, lineHeight: 19 },
    sectionHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 28, marginBottom: 14 },
    sectionTitle: { fontFamily: F.s, fontSize: 20, letterSpacing: -0.2 },
    sectionLink: { fontFamily: F.m, fontSize: 12 },
    storyRow: { paddingRight: 8, gap: 18 },
    storyItem: { width: 72, alignItems: 'center' },
    storyRing: { width: 76, height: 76, borderRadius: 38, borderWidth: 2, alignItems: 'center', justifyContent: 'center' },
    storyPlaceholder: { width: 58, height: 58, borderRadius: 29, alignItems: 'center', justifyContent: 'center' },
    addBadge: { position: 'absolute', right: -2, bottom: -2, width: 20, height: 20, borderRadius: 10, alignItems: 'center', justifyContent: 'center', borderWidth: 2, borderColor: '#050B18' },
    storyName: { fontFamily: F.m, fontSize: 12, marginTop: 8, textAlign: 'center' },
    serviceLead: { fontFamily: F.r, fontSize: 15, lineHeight: 23, marginBottom: 18 },
    protocolRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
    protocolChip: { paddingHorizontal: 15, paddingVertical: 11, borderRadius: 999, borderWidth: 1 },
    protocolText: { fontFamily: F.m, fontSize: 12 },
    serviceActions: { flexDirection: 'row', gap: 12, marginTop: 20 },
    primaryAction: { flex: 1, minHeight: 54, borderRadius: 17, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8 },
    primaryActionText: { fontFamily: F.s, fontSize: 13, color: '#fff' },
    secondaryAction: { minHeight: 54, paddingHorizontal: 16, borderRadius: 14, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
    secondaryActionText: { fontFamily: F.s, fontSize: 13 },
    planNote: { fontFamily: F.r, fontSize: 11, marginTop: 10 },
    quickRow: { flexDirection: 'row', marginTop: 24, gap: 12 },
    postHead: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 8 },
    postAvatar: { width: 36, height: 36, borderRadius: 18, alignItems: 'center', justifyContent: 'center' },
    postAuthor: { fontFamily: F.s, fontSize: 13 },
    postTime: { fontFamily: F.r, fontSize: 10.5, marginTop: 1 },
    postText: { fontFamily: F.r, fontSize: 15, lineHeight: 23 },
    postActions: { flexDirection: 'row', gap: 16, marginTop: 10 },
    postAction: { flexDirection: 'row', alignItems: 'center', gap: 4 },
    postActionText: { fontFamily: F.m, fontSize: 12 },
  });
}
