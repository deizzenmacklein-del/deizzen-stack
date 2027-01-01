import React, { useCallback, useEffect, useRef, useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Btn, ErrorLine, confirm } from '../components/Kit';
import { useToast } from '../components/Toast';
import { apiGet, apiPost, describeApiError, fetchConversations, fetchDmMessages, fetchPeople, markDmRead, sendDmMessage, startConversation, updateConversationPrefs, type DmConversation, type DmMessage, type Person } from '../api';
import { useTheme, F } from '../theme';

type ChatMessage = { id: number; sender_id: number | null; sender_name: string; text: string; deleted: boolean; mine: boolean; can_delete: boolean; created_at: string };
type ChatData = { messages: ChatMessage[]; latest_id: number; can_moderate: boolean; me: { id: number | null; name: string } };

function clock(ts: string): string {
  const t = String(ts || '');
  const d = t.slice(0, 10);
  const time = t.slice(11, 16);
  const today = new Date().toISOString().slice(0, 10);
  if (!d) return '';
  return d === today ? time : `${d.slice(5)} ${time}`;
}

const THEMES: Record<string, { bg: string; mine: string; theirs: string; border: string }> = {
  default: { bg: 'transparent', mine: '#E8556D', theirs: 'rgba(36,22,49,0.92)', border: 'rgba(240,57,156,0.3)' },
  midnight: { bg: '#050B18', mine: '#1E3A8A', theirs: '#0F1F3A', border: '#1E3A5F' },
  ocean: { bg: '#041826', mine: '#0F766E', theirs: '#0B2A3A', border: '#155E75' },
  sunset: { bg: '#1A1020', mine: '#BE185D', theirs: '#2A1830', border: '#7C2D5A' },
};

export function ChatScreen({ topInset, token, onReadChange, onBack }: { topInset: number; token: string; onReadChange?: () => void; onBack?: () => void }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const insets = useSafeAreaInsets();
  const { show } = useToast();
  const [mode, setMode] = useState<'chats' | 'people' | 'room' | 'dm'>('chats');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // people
  const [people, setPeople] = useState<Person[]>([]);
  const [query, setQuery] = useState('');
  // conversations
  const [convs, setConvs] = useState<DmConversation[]>([]);
  // active dm
  const [activeConv, setActiveConv] = useState<DmConversation | null>(null);
  const [dmMessages, setDmMessages] = useState<DmMessage[]>([]);
  const [dmLatest, setDmLatest] = useState(0);
  const [dmText, setDmText] = useState('');
  const [sendingDm, setSendingDm] = useState(false);
  const dmScroll = useRef<any>(null);
  const dmLatestRef = useRef(0);
  // room chat
  const [roomMessages, setRoomMessages] = useState<ChatMessage[]>([]);
  const [roomLatest, setRoomLatest] = useState(0);
  const [roomText, setRoomText] = useState('');
  const [canModerate, setCanModerate] = useState(false);
  const [sendingRoom, setSendingRoom] = useState(false);
  const roomScroll = useRef<any>(null);
  const roomLatestRef = useRef(0);

  const loadPeople = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetchPeople(token, query.trim(), 0);
      setPeople(res.people || []);
      setError(null);
    } catch (err) { setError(describeApiError(err)); }
    finally { setLoading(false); }
  }, [token, query]);

  const loadConvs = useCallback(async () => {
    try {
      const res = await fetchConversations(token);
      setConvs(res.conversations || []);
      setError(null);
    } catch (err) { setError(describeApiError(err)); }
  }, [token]);

  const loadRoom = useCallback(async () => {
    try {
      const res = await apiGet<ChatData>('/app/chat', token);
      setRoomMessages(res.messages || []);
      setRoomLatest(res.latest_id || 0);
      roomLatestRef.current = res.latest_id || 0;
      setCanModerate(!!res.can_moderate);
      setError(null);
      if (res.latest_id) { try { await apiPost('/app/chat/read', { last_id: res.latest_id }, token); onReadChange?.(); } catch {} }
    } catch (err) { setError(describeApiError(err)); }
  }, [token, onReadChange]);

  const loadDm = useCallback(async (conv: DmConversation) => {
    try {
      const res = await fetchDmMessages(token, conv.id);
      setDmMessages(res.messages || []);
      setDmLatest(res.latest_id || 0);
      dmLatestRef.current = res.latest_id || 0;
      setError(null);
      if (res.latest_id) { try { await markDmRead(token, conv.id, res.latest_id); onReadChange?.(); } catch {} }
    } catch (err) { setError(describeApiError(err)); }
  }, [token, onReadChange]);

  useEffect(() => { loadConvs(); }, [loadConvs]);
  useEffect(() => { if (mode === 'people') loadPeople(); }, [mode, loadPeople]);
  useEffect(() => { if (mode === 'room') loadRoom(); }, [mode, loadRoom]);

  // Poll conversations/active dm/room for live-ish updates, with backoff on failure.
  const [pollError, setPollError] = useState<string | null>(null);
  const pollBusyRef = useRef(false);
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let delay = 4000;
    const schedule = (ms: number) => { if (alive) timer = setTimeout(run, ms); };
    async function run() {
      if (!alive || pollBusyRef.current) { schedule(delay); return; }
      pollBusyRef.current = true;
      let ok = true;
      try {
        if (mode === 'chats') await loadConvs();
        if (mode === 'people') await loadPeople();
        if (mode === 'room') {
          const after = roomLatestRef.current;
          const res = await apiGet<ChatData>(`/app/chat?after=${after}`, token);
          const fresh = res.messages || [];
          if (fresh.length) {
            setRoomMessages((prev) => { const known = new Set(prev.map((m) => m.id)); return [...prev, ...fresh.filter((m) => !known.has(m.id))].slice(-200); });
            roomLatestRef.current = res.latest_id || after;
            setRoomLatest(res.latest_id || after);
            try { await apiPost('/app/chat/read', { last_id: res.latest_id || after }, token); onReadChange?.(); } catch {}
          }
        }
        if (mode === 'dm' && activeConv) {
          const after = dmLatestRef.current;
          const res = await fetchDmMessages(token, activeConv.id, after);
          const fresh = res.messages || [];
          if (fresh.length) {
            setDmMessages((prev) => { const known = new Set(prev.map((m) => m.id)); return [...prev, ...fresh.filter((m) => !known.has(m.id))].slice(-300); });
            dmLatestRef.current = res.latest_id || after;
            setDmLatest(res.latest_id || after);
            try { await markDmRead(token, activeConv.id, res.latest_id || after); onReadChange?.(); } catch {}
          }
        }
        setPollError(null);
      } catch (err: any) {
        ok = false;
        if (err?.status === 401 || err?.status === 403) {
          // Auth failure: stop retrying; surface once.
          setPollError('Session expired. Please sign in again.');
          pollBusyRef.current = false;
          return;
        }
        setPollError(describeApiError(err));
      } finally {
        pollBusyRef.current = false;
      }
      if (!alive) return;
      if (ok) { delay = 4000; schedule(4000); }
      else { delay = Math.min(delay * 2, 30000); schedule(delay); }
    }
    schedule(4000);
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [mode, activeConv, token, loadConvs, loadPeople, onReadChange]);

  const openPerson = async (p: Person) => {
    try {
      const res = await startConversation(token, p.id);
      const convsRes = await fetchConversations(token);
      const list = convsRes.conversations || [];
      setConvs(list);
      const found = list.find((c) => c.id === res.conversation_id) || null;
      if (found) { setActiveConv(found); setMode('dm'); await loadDm(found); }
      else { await loadConvs(); setMode('chats'); }
    } catch (err) { setError(describeApiError(err)); }
  };

  const openConv = async (c: DmConversation) => {
    setActiveConv(c);
    setMode('dm');
    await loadDm(c);
  };

  const sendDm = async () => {
    const clean = dmText.trim();
    if (!clean || !activeConv || sendingDm) return;
    setSendingDm(true);
    try {
      const res = await sendDmMessage(token, activeConv.id, clean);
      if (res.message) {
        setDmMessages((prev) => prev.some((m) => m.id === res.message.id) ? prev : [...prev, res.message]);
        dmLatestRef.current = Math.max(dmLatestRef.current, res.message.id);
      }
      setDmText('');
      loadConvs();
    } catch (err) { setError(describeApiError(err)); }
    finally { setSendingDm(false); }
  };

  const sendRoom = async () => {
    const clean = roomText.trim();
    if (!clean || sendingRoom) return;
    setSendingRoom(true);
    try {
      const res = await apiPost<{ ok: boolean; message: ChatMessage }>('/app/chat', { text: clean }, token);
      if (res.message) {
        setRoomMessages((prev) => (prev.some((m) => m.id === res.message.id) ? prev : [...prev, res.message].slice(-200)));
        roomLatestRef.current = Math.max(roomLatestRef.current, res.message.id);
      }
      setRoomText('');
    } catch (err) { setError(describeApiError(err)); }
    finally { setSendingRoom(false); }
  };

  const removeRoom = (m: ChatMessage) => {
    if (!m.can_delete) return;
    confirm('Remove this message?', 'Everyone will see "Message removed" instead of the text.', async () => {
      try {
        await apiPost(`/app/chat/${m.id}/delete`, {}, token);
        setRoomMessages((prev) => prev.map((x) => (x.id === m.id ? { ...x, deleted: true, text: 'Message removed', can_delete: false } : x)));
        show('Message removed');
      } catch (err) { setError(describeApiError(err)); }
    });
  };

  const setTheme = async (theme: string) => {
    if (!activeConv) return;
    try {
      await updateConversationPrefs(token, activeConv.id, { theme });
      setActiveConv({ ...activeConv, theme });
      setConvs((prev) => prev.map((c) => c.id === activeConv.id ? { ...c, theme } : c));
      show('Chat theme saved');
    } catch (err) { setError(describeApiError(err)); }
  };

  // Keep composer above the bottom bar. On Android rely on native resize; on iOS pad for the keyboard.
  const bottomPad = Math.max(insets.bottom, 8) + 78;
  const chatTheme = THEMES[(activeConv?.theme || 'default')] || THEMES.default;
  const kbBehavior = Platform.OS === 'ios' ? 'padding' : undefined;
  const kbOffset = Platform.OS === 'ios' ? topInset + 8 : 0;

  return (
    <View style={[styles.wrap, { paddingTop: topInset + 8 }]}>
      <View style={styles.head}>
        <View style={{ flex: 1 }}>
          <Text style={styles.title}>Messages</Text>
          <Text style={styles.sub}>{mode === 'dm' && activeConv ? (activeConv.other_user?.display_name || 'Conversation') : 'Chats, people, and community room.'}</Text>
        </View>
        {mode === 'dm' ? <Btn kind="small" label="Back" icon="arrow-left" onPress={() => { setMode('chats'); setActiveConv(null); loadConvs(); }} /> : <Btn kind="small" label="Refresh" icon="refresh" onPress={() => { if (mode === 'people') loadPeople(); else if (mode === 'room') loadRoom(); else loadConvs(); }} />}
      </View>

      {mode !== 'dm' ? (
        <View style={styles.tabs}>
          {(['chats', 'people', 'room'] as const).map((k) => (
            <Pressable key={k} onPress={() => setMode(k)} style={[styles.tab, mode === k && styles.tabOn]}>
              <Text style={[styles.tabText, mode === k && styles.tabTextOn]}>{k === 'chats' ? 'Chats' : k === 'people' ? 'People' : 'Room'}</Text>
            </Pressable>
          ))}
        </View>
      ) : null}

      {error ? <View style={{ paddingHorizontal: 16 }}><ErrorLine message={error} /></View> : null}
      {pollError ? <View style={{ paddingHorizontal: 16 }}><ErrorLine message={pollError} /></View> : null}

      {mode === 'people' ? (
        <ScrollView style={{ flex: 1 }} contentContainerStyle={styles.list} keyboardShouldPersistTaps="handled">
          <TextInput value={query} onChangeText={setQuery} placeholder="Search people..." placeholderTextColor={theme.textMute} style={styles.search} onSubmitEditing={loadPeople} returnKeyType="search" />
          <Btn kind="small" label="Search" icon="magnify" onPress={loadPeople} />
          {loading ? <Text style={styles.empty}>Loading people…</Text> : null}
          {!loading && people.length === 0 ? <Text style={styles.empty}>No people found.</Text> : null}
          {people.map((p) => (
            <Pressable key={p.id} style={styles.personRow} onPress={() => openPerson(p)}>
              <View style={[styles.avatar, p.online && styles.avatarOnline]}><Text style={styles.avatarText}>{(p.display_name || p.username || 'M').slice(0, 1).toUpperCase()}</Text></View>
              <View style={{ flex: 1 }}>
                <Text style={styles.personName}>{p.display_name}</Text>
                <Text style={styles.personMeta}>@{p.username}{p.online ? ' · Online now' : (p.last_seen ? ` · Last seen ${clock(p.last_seen)}` : '')}</Text>
              </View>
              <MaterialCommunityIcons name="message-text-outline" size={20} color={theme.electric} />
            </Pressable>
          ))}
        </ScrollView>
      ) : null}

      {mode === 'chats' ? (
        <ScrollView style={{ flex: 1 }} contentContainerStyle={styles.list}>
          {convs.length === 0 ? <Text style={styles.empty}>No conversations yet. Open People and start a chat.</Text> : null}
          {convs.map((c) => (
            <Pressable key={c.id} style={styles.personRow} onPress={() => openConv(c)}>
              <View style={[styles.avatar, c.other_user?.online && styles.avatarOnline]}><Text style={styles.avatarText}>{(c.other_user?.display_name || 'M').slice(0, 1).toUpperCase()}</Text></View>
              <View style={{ flex: 1 }}>
                <Text style={styles.personName}>{c.other_user?.display_name || c.title || 'Conversation'}</Text>
                <Text style={styles.personMeta} numberOfLines={1}>{c.last_message ? `${c.last_message.mine ? 'You: ' : ''}${c.last_message.text}` : 'No messages yet'}</Text>
              </View>
              {c.unread ? <View style={styles.unreadPill}><Text style={styles.unreadText}>{c.unread}</Text></View> : <Text style={styles.timeSmall}>{clock(c.updated_at)}</Text>}
            </Pressable>
          ))}
        </ScrollView>
      ) : null}

      {mode === 'dm' && activeConv ? (
        <>
          <View style={styles.themeRow}>
            {Object.keys(THEMES).map((k) => (
              <Pressable key={k} onPress={() => setTheme(k)} style={[styles.themeChip, (activeConv.theme || 'default') === k && styles.themeChipOn]}>
                <Text style={styles.themeChipText}>{k}</Text>
              </Pressable>
            ))}
          </View>
          <ScrollView ref={dmScroll} style={{ flex: 1, backgroundColor: chatTheme.bg }} contentContainerStyle={styles.list} onContentSizeChange={() => dmScroll.current?.scrollToEnd({ animated: false })} keyboardShouldPersistTaps="handled">
            {dmMessages.length === 0 ? <Text style={styles.empty}>No messages yet. Say hello.</Text> : null}
            {dmMessages.map((m) => (
              <View key={m.id} style={[styles.bubble, m.mine ? styles.mine : styles.theirs, { backgroundColor: m.mine ? chatTheme.mine : chatTheme.theirs, borderColor: chatTheme.border }, m.deleted && styles.deletedBubble]}>
                <Text style={[styles.msg, m.deleted && styles.deletedMsg]}>{m.text}</Text>
                <Text style={styles.time}>{clock(m.created_at)}{m.mine ? ` · ${m.delivery_status}` : ''}</Text>
              </View>
            ))}
          </ScrollView>
          <KeyboardAvoidingView behavior={kbBehavior} keyboardVerticalOffset={kbOffset}>
            <View style={[styles.inputRow, { paddingBottom: bottomPad }]}>
              <TextInput style={styles.input} value={dmText} onChangeText={setDmText} placeholder="Write a message…" placeholderTextColor="#7C90B5" multiline maxLength={4000} editable={!sendingDm} />
              <Pressable style={[styles.sendBtn, (!dmText.trim() || sendingDm) && styles.sendOff]} onPress={sendDm} disabled={!dmText.trim() || sendingDm} accessibilityRole="button" accessibilityLabel="Send message">
                <MaterialCommunityIcons name="send" size={20} color={theme.white} />
              </Pressable>
            </View>
          </KeyboardAvoidingView>
        </>
      ) : null}

      {mode === 'room' ? (
        <>
          <ScrollView ref={roomScroll} style={{ flex: 1 }} contentContainerStyle={styles.list} onContentSizeChange={() => roomScroll.current?.scrollToEnd({ animated: false })} keyboardShouldPersistTaps="handled">
            {roomMessages.length === 0 ? <Text style={styles.empty}>No messages yet. Say hello to the members.</Text> : null}
            {roomMessages.map((m) => (
              <Pressable key={m.id} onPress={() => removeRoom(m)} disabled={!m.can_delete} style={[styles.bubble, m.mine ? styles.mine : styles.theirs, m.deleted && styles.deletedBubble]}>
                {!m.mine && !m.deleted ? <Text style={styles.name}>{m.sender_name}</Text> : null}
                <Text style={[styles.msg, m.deleted && styles.deletedMsg]}>{m.text}</Text>
                <Text style={styles.time}>{clock(m.created_at)}{m.deleted ? ' · removed' : ''}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <KeyboardAvoidingView behavior={kbBehavior} keyboardVerticalOffset={kbOffset}>
            <View style={[styles.inputRow, { paddingBottom: bottomPad }]}>
              <TextInput style={styles.input} value={roomText} onChangeText={setRoomText} placeholder="Write to community room…" placeholderTextColor="#7C90B5" multiline maxLength={1000} editable={!sendingRoom} />
              <Pressable style={[styles.sendBtn, (!roomText.trim() || sendingRoom) && styles.sendOff]} onPress={sendRoom} disabled={!roomText.trim() || sendingRoom} accessibilityRole="button" accessibilityLabel="Send room message">
                <MaterialCommunityIcons name="send" size={20} color={theme.white} />
              </Pressable>
            </View>
          </KeyboardAvoidingView>
        </>
      ) : null}
    </View>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  wrap: { flex: 1 },
  head: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 16, paddingBottom: 8 },
  title: { fontFamily: F.b, fontSize: 20, color: theme.white },
  sub: { fontFamily: F.r, fontSize: 11.5, color: theme.textDim, marginTop: 2, lineHeight: 16 },
  tabs: { flexDirection: 'row', paddingHorizontal: 16, gap: 8, marginBottom: 8 },
  tab: { paddingHorizontal: 14, paddingVertical: 8, borderRadius: 999, backgroundColor: theme.isDark ? 'rgba(36,22,49,0.7)' : 'rgba(243,231,239,0.9)', borderWidth: 1, borderColor: 'rgba(232,85,109,0.22)' },
  tabOn: { backgroundColor: theme.primary, borderColor: 'rgba(255,177,142,0.7)' },
  tabText: { fontFamily: F.m, fontSize: 12.5, color: theme.textDim },
  tabTextOn: { color: theme.white },
  list: { paddingHorizontal: 14, paddingTop: 8, paddingBottom: 16 },
  empty: { fontFamily: F.r, fontSize: 13, color: theme.textDim, textAlign: 'center', marginTop: 40 },
  search: { minHeight: 44, borderRadius: 14, borderWidth: 1, borderColor: 'rgba(232,85,109,0.35)', backgroundColor: theme.isDark ? 'rgba(27,16,34,0.95)' : 'rgba(255,255,255,0.95)', color: theme.white, fontFamily: F.r, fontSize: 14, paddingHorizontal: 14, marginBottom: 10 },
  personRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: 'rgba(232,85,109,0.14)' },
  avatar: { width: 42, height: 42, borderRadius: 21, backgroundColor: theme.bgElevated, alignItems: 'center', justifyContent: 'center', marginRight: 12, borderWidth: 2, borderColor: 'transparent' },
  avatarOnline: { borderColor: '#2BE38A' },
  avatarText: { fontFamily: F.b, fontSize: 16, color: theme.white },
  personName: { fontFamily: F.s, fontSize: 14, color: theme.white },
  personMeta: { fontFamily: F.r, fontSize: 12, color: theme.textDim, marginTop: 2 },
  unreadPill: { minWidth: 20, height: 20, borderRadius: 10, backgroundColor: theme.magenta, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 5 },
  unreadText: { fontFamily: F.b, fontSize: 10, color: theme.white },
  timeSmall: { fontFamily: F.r, fontSize: 10, color: theme.textMute },
  bubble: { maxWidth: '84%', borderRadius: 16, paddingHorizontal: 12, paddingVertical: 8, marginBottom: 8, borderWidth: 1, borderColor: 'rgba(240,57,156,0.3)', backgroundColor: theme.isDark ? 'rgba(36,22,49,0.92)' : 'rgba(243,231,239,0.95)' },
  mine: { alignSelf: 'flex-end', backgroundColor: theme.primary, borderColor: 'rgba(255,177,142,0.5)', borderBottomRightRadius: 5 },
  theirs: { alignSelf: 'flex-start', borderBottomLeftRadius: 5 },
  deletedBubble: { backgroundColor: 'rgba(36,22,49,0.55)', borderStyle: 'dashed' },
  name: { fontFamily: F.s, fontSize: 11.5, color: theme.coral, marginBottom: 3 },
  msg: { fontFamily: F.r, fontSize: 14, color: theme.white, lineHeight: 20 },
  deletedMsg: { fontStyle: 'italic', color: theme.textDim },
  time: { fontFamily: F.r, fontSize: 10, color: 'rgba(226,238,255,0.65)', marginTop: 4, textAlign: 'right' },
  inputRow: { flexDirection: 'row', alignItems: 'flex-end', paddingHorizontal: 12, paddingTop: 8 },
  input: { flex: 1, minHeight: 46, maxHeight: 110, borderRadius: 16, borderWidth: 1, borderColor: 'rgba(232,85,109,0.4)', backgroundColor: theme.isDark ? 'rgba(27,16,34,0.95)' : 'rgba(255,255,255,0.95)', color: theme.white, fontFamily: F.r, fontSize: 14, paddingHorizontal: 14, paddingTop: 11, paddingBottom: 11 },
  sendBtn: { width: 46, height: 46, borderRadius: 23, marginLeft: 8, alignItems: 'center', justifyContent: 'center', backgroundColor: theme.primary, borderWidth: 1.4, borderColor: 'rgba(255,177,142,0.65)' },
  sendOff: { opacity: 0.45 },
  themeRow: { flexDirection: 'row', paddingHorizontal: 14, gap: 8, marginBottom: 6, flexWrap: 'wrap' },
  themeChip: { paddingHorizontal: 10, paddingVertical: 5, borderRadius: 999, backgroundColor: theme.isDark ? 'rgba(36,22,49,0.7)' : 'rgba(243,231,239,0.9)', borderWidth: 1, borderColor: 'rgba(232,85,109,0.22)' },
  themeChipOn: { borderColor: theme.coral, backgroundColor: theme.bgElevated },
  themeChipText: { fontFamily: F.m, fontSize: 11, color: theme.white },
  });
}
