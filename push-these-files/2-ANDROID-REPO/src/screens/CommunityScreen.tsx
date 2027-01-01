import React, { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { LinearGradient } from 'expo-linear-gradient';
import { useTheme, F, SP } from '../theme';
import {
  CommunityPost,
  createCommunityComment,
  createCommunityPost,
  fetchCommunityComments,
  fetchCommunityFeed,
  toggleCommunityLike,
  describeApiError,
} from '../api';

// Community: Pulse feed at the top, then the room feed. Chat (DMs + room)
// opens from the header.
export function CommunityScreen({ topInset, token, onOpenChat, onOpenPulse }: { topInset: number; token: string; onOpenChat?: () => void; onOpenPulse?: () => void }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const [posts, setPosts] = useState<CommunityPost[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [openComments, setOpenComments] = useState<number | null>(null);
  const [comments, setComments] = useState<Record<number, { id: number; author_name: string; text: string; created_at: string }[]>>({});
  const [commentText, setCommentText] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchCommunityFeed(token);
      setPosts(res.posts || []);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    if (busy || !text.trim()) return;
    setBusy(true);
    try {
      await createCommunityPost(token, text.trim());
      setText('');
      await load();
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setBusy(false);
    }
  };

  const like = async (postId: number) => {
    try {
      const res = await toggleCommunityLike(token, postId);
      setPosts((prev) => prev.map((p) => (p.id === postId ? { ...p, liked: res.liked, like_count: res.like_count } : p)));
    } catch (err) {
      setError(describeApiError(err));
    }
  };

  const toggleComments = async (postId: number) => {
    if (openComments === postId) {
      setOpenComments(null);
      return;
    }
    setOpenComments(postId);
    if (!comments[postId]) {
      try {
        const res = await fetchCommunityComments(token, postId);
        setComments((prev) => ({ ...prev, [postId]: res.comments || [] }));
      } catch (err) {
        setError(describeApiError(err));
      }
    }
  };

  const sendComment = async (postId: number) => {
    if (!commentText.trim()) return;
    try {
      await createCommunityComment(token, postId, commentText.trim());
      setCommentText('');
      const res = await fetchCommunityComments(token, postId);
      setComments((prev) => ({ ...prev, [postId]: res.comments || [] }));
      setPosts((prev) => prev.map((p) => (p.id === postId ? { ...p, comment_count: (p.comment_count || 0) + 1 } : p)));
    } catch (err) {
      setError(describeApiError(err));
    }
  };

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <View style={[styles.head, { paddingTop: topInset + 6 }]}>
        <Text style={styles.title}>Community</Text>
        <Text style={styles.sub}>Posts, people, and the members room.</Text>
        {onOpenChat ? (
          <Pressable onPress={onOpenChat} accessibilityRole="button" accessibilityLabel="Open messages" style={({ pressed }) => pressed && { opacity: 0.85 }}>
            <LinearGradient colors={[theme.primary, theme.electric]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={styles.chatBtn}>
              <MaterialCommunityIcons name="message-text" size={17} color="#fff" />
              <Text style={styles.chatBtnText}>Messages</Text>
            </LinearGradient>
          </Pressable>
        ) : null}
      </View>
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
      <ScrollView style={styles.scroll} contentContainerStyle={styles.content} showsVerticalScrollIndicator={false} keyboardShouldPersistTaps="handled">
        {/* Pulse — top of Community. Opens the photo feed. */}
        <Pressable onPress={onOpenPulse} style={({ pressed }) => [styles.pulseCard, pressed && { opacity: 0.85 }]} accessibilityRole="button" accessibilityLabel="Open Pulse feed">
          <View style={styles.pulseRow}>
            <MaterialCommunityIcons name="pulse" size={26} color={theme.amber} />
            <View style={{ flex: 1 }}>
              <Text style={styles.pulseTitle}>Pulse</Text>
              <Text style={styles.pulseBody}>Photos and moments from the community. Tap to open.</Text>
            </View>
            <MaterialCommunityIcons name="chevron-right" size={22} color={theme.textMute} />
          </View>
        </Pressable>

        <View style={styles.composer}>
          <TextInput
            value={text}
            onChangeText={setText}
            placeholder="Share something with the community..."
            placeholderTextColor={theme.textMute}
            style={styles.input}
            multiline
            maxLength={2000}
          />
          <Pressable onPress={submit} disabled={busy || !text.trim()} style={[styles.btn, (busy || !text.trim()) && styles.btnOff]}>
            <Text style={styles.btnText}>{busy ? 'Posting…' : 'Post'}</Text>
          </Pressable>
        </View>
        {error ? <Text style={styles.error}>{error}</Text> : null}
        {loading ? <ActivityIndicator color={theme.electric} style={{ marginTop: 24 }} /> : null}
        {!loading && posts.length === 0 ? <Text style={styles.empty}>No posts yet. Be the first.</Text> : null}
        {posts.map((p) => (
          <View key={p.id} style={styles.card}>
            <Text style={styles.author}>{p.author_name}</Text>
            <Text style={styles.time}>{p.created_at}</Text>
            <Text style={styles.body}>{p.text}</Text>
            <View style={styles.actions}>
              <Pressable onPress={() => like(p.id)} style={styles.action} accessibilityRole="button" accessibilityLabel={p.liked ? 'Unlike' : 'Like'}>
                <Text style={[styles.actionText, p.liked && styles.liked]}>{p.liked ? '♥' : '♡'} {p.like_count}</Text>
              </Pressable>
              <Pressable onPress={() => toggleComments(p.id)} style={styles.action} accessibilityRole="button" accessibilityLabel="Comments">
                <Text style={styles.actionText}>{p.comment_count} replies</Text>
              </Pressable>
            </View>
            {openComments === p.id ? (
              <View style={styles.comments}>
                {(comments[p.id] || []).map((c) => (
                  <View key={c.id} style={styles.comment}>
                    <Text style={styles.commentAuthor}>{c.author_name}</Text>
                    <Text style={styles.commentText}>{c.text}</Text>
                  </View>
                ))}
                <View style={styles.commentRow}>
                  <TextInput
                    value={commentText}
                    onChangeText={setCommentText}
                    placeholder="Write a reply..."
                    placeholderTextColor={theme.textMute}
                    style={styles.commentInput}
                    maxLength={1000}
                  />
                  <Pressable onPress={() => sendComment(p.id)} style={styles.commentBtn} accessibilityRole="button" accessibilityLabel="Send reply">
                    <Text style={styles.btnText}>Send</Text>
                  </Pressable>
                </View>
              </View>
            ) : null}
          </View>
        ))}
      </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  safe: { flex: 1, backgroundColor: 'transparent' },
  head: { paddingHorizontal: SP.lg, paddingBottom: SP.sm },
  title: { fontFamily: F.b, fontSize: 22, color: theme.white },
  sub: { fontFamily: F.r, fontSize: 12, color: theme.textDim, marginTop: 2 },
  chatBtn: { flexDirection: 'row', alignItems: 'center', alignSelf: 'flex-start', gap: 6, marginTop: 10, paddingHorizontal: 14, paddingVertical: 8, borderRadius: 999 },
  chatBtnText: { color: '#fff', fontFamily: F.s, fontSize: 12.5 },
  scroll: { flex: 1 },
  content: { padding: SP.lg, paddingBottom: 120 },
  pulseCard: { borderRadius: 16, padding: SP.md, marginBottom: SP.lg, borderWidth: 1, borderColor: 'rgba(255,118,95,0.35)', backgroundColor: theme.isDark ? 'rgba(255,118,95,0.08)' : 'rgba(255,118,95,0.12)' },
  pulseRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  pulseTitle: { fontFamily: F.s, fontSize: 14, color: theme.white },
  pulseBody: { fontFamily: F.r, fontSize: 12, lineHeight: 17, color: theme.textDim, marginTop: 2 },
  composer: { backgroundColor: theme.bgSurface, borderRadius: 16, padding: SP.md, marginBottom: SP.lg, borderWidth: 1, borderColor: theme.cardBorder[1] },
  input: { color: theme.white, fontFamily: F.r, fontSize: 14, minHeight: 60, textAlignVertical: 'top' },
  btn: { alignSelf: 'flex-end', marginTop: 8, paddingHorizontal: 16, paddingVertical: 8, borderRadius: 10, backgroundColor: theme.primary },
  btnOff: { opacity: 0.5 },
  btnText: { color: theme.white, fontFamily: F.s, fontSize: 13 },
  error: { color: theme.red, fontFamily: F.r, fontSize: 13, marginBottom: 12 },
  empty: { color: theme.textDim, fontFamily: F.r, fontSize: 14, textAlign: 'center', marginTop: 24 },
  card: { backgroundColor: theme.bgSurface, borderRadius: 16, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: theme.cardBorder[1] },
  author: { fontFamily: F.s, fontSize: 14, color: theme.white },
  time: { fontFamily: F.r, fontSize: 11, color: theme.textMute, marginTop: 2 },
  body: { fontFamily: F.r, fontSize: 14, color: theme.textDim, marginTop: 8, lineHeight: 20 },
  actions: { flexDirection: 'row', marginTop: 10, gap: 16 },
  action: { paddingVertical: 4 },
  actionText: { fontFamily: F.m, fontSize: 13, color: theme.textDim },
  liked: { color: theme.red },
  comments: { marginTop: 10, borderTopWidth: 1, borderTopColor: theme.cardBorder[1], paddingTop: 10 },
  comment: { marginBottom: 8 },
  commentAuthor: { fontFamily: F.s, fontSize: 12, color: theme.white },
  commentText: { fontFamily: F.r, fontSize: 13, color: theme.textDim, marginTop: 2 },
  commentRow: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 8 },
  commentInput: { flex: 1, color: theme.white, fontFamily: F.r, fontSize: 13, backgroundColor: theme.bgElevated, borderRadius: 10, paddingHorizontal: 10, paddingVertical: 8 },
  commentBtn: { paddingHorizontal: 12, paddingVertical: 8, borderRadius: 10, backgroundColor: theme.primary },
  });
}
