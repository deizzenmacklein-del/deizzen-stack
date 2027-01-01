import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator, Image, KeyboardAvoidingView, Platform, Pressable, ScrollView,
  StyleSheet, Text, TextInput, View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import * as ImagePicker from 'expo-image-picker';
import { useTheme, F, SP } from '../theme';
import { API_BASE, PulsePost, describeApiError, fetchPulseFeed, createCommunityComment, fetchCommunityComments, createCommunityPost, deleteCommunityPost, reportCommunityPost, toggleCommunityLike, uploadPulseMedia } from '../api';

type Comment = { id: number; author_name: string; text: string; created_at: string };

// Pulse: the community feed with photos. Posts carry text and optionally one
// image; likes, comments, delete-own and report are live against the server.
export function PulseScreen({ topInset, token, onBack }: { topInset: number; token: string; onBack?: () => void }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const [posts, setPosts] = useState<PulsePost[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState('');
  const [image, setImage] = useState<{ uri: string; mime: string; name: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [openComments, setOpenComments] = useState<number | null>(null);
  const [comments, setComments] = useState<Record<number, Comment[]>>({});
  const [commentText, setCommentText] = useState('');
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);
  const [reporting, setReporting] = useState<number | null>(null);
  const [reportReason, setReportReason] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchPulseFeed(token);
      setPosts(res.posts || []);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { load(); }, [load]);

  const loadMore = async () => {
    if (loadingMore || posts.length === 0) return;
    setLoadingMore(true);
    try {
      const last = posts[posts.length - 1].id;
      const res = await fetchPulseFeed(token, last);
      const fresh = (res.posts || []).filter((p) => !posts.some((q) => q.id === p.id));
      setPosts((prev) => [...prev, ...fresh]);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoadingMore(false);
    }
  };

  const pickImage = async () => {
    const perm = await ImagePicker.requestMediaLibraryPermissionsAsync();
    if (!perm.granted) {
      setError('Photo permission is needed to attach a photo.');
      return;
    }
    const res = await ImagePicker.launchImageLibraryAsync({
      mediaTypes: ['images'],
      quality: 0.7,
    });
    if (res.canceled || !res.assets[0]?.uri) return;
    const asset = res.assets[0];
    const mime = asset.mimeType || 'image/jpeg';
    const name = asset.fileName || `pulse-${Date.now()}.jpg`;
    if (!mime.startsWith('image/')) {
      setError('Only photos can be attached.');
      return;
    }
    if ((asset.fileSize || 0) > 5 * 1024 * 1024) {
      setError('That photo is over 5 MB. Pick a smaller one.');
      return;
    }
    setImage({ uri: asset.uri, mime, name });
  };

  const submit = async () => {
    if (busy || (!text.trim() && !image)) return;
    setBusy(true);
    setError(null);
    try {
      let mediaId = 0;
      if (image) {
        const up = await uploadPulseMedia(token, image.uri, image.mime, image.name);
        mediaId = up.media_id;
      }
      await createCommunityPost(token, text.trim() || '', mediaId ? { media_id: mediaId } : undefined);
      setText('');
      setImage(null);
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

  const doDelete = async (postId: number) => {
    setConfirmDelete(null);
    try {
      await deleteCommunityPost(token, postId);
      setPosts((prev) => prev.filter((p) => p.id !== postId));
    } catch (err) {
      setError(describeApiError(err));
    }
  };

  const doReport = async (postId: number) => {
    if (!reportReason.trim()) return;
    setReporting(null);
    try {
      await reportCommunityPost(token, postId, reportReason.trim());
      setReportReason('');
      show('Report sent. Thank you.');
    } catch (err) {
      setError(describeApiError(err));
    }
  };

  const show = (msg: string) => setFlash(msg);
  const [flash, setFlash] = useState<string | null>(null);
  useEffect(() => {
    if (!flash) return;
    const t = setTimeout(() => setFlash(null), 2400);
    return () => clearTimeout(t);
  }, [flash]);

  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <View style={[styles.head, { paddingTop: topInset + 6 }]}>
        {onBack ? (
          <Pressable onPress={onBack} hitSlop={8} style={styles.back} accessibilityRole="button" accessibilityLabel="Back">
            <MaterialCommunityIcons name="arrow-left" size={22} color={theme.textDim} />
          </Pressable>
        ) : null}
        <Text style={styles.title}>Pulse</Text>
        <Text style={styles.sub}>What the community is sharing.</Text>
      </View>
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
        <ScrollView
          style={styles.scroll}
          contentContainerStyle={styles.content}
          showsVerticalScrollIndicator={false}
          keyboardShouldPersistTaps="handled"
          onScroll={(e) => {
            const { layoutMeasurement, contentOffset, contentSize } = e.nativeEvent;
            if (layoutMeasurement.height + contentOffset.y >= contentSize.height - 200) loadMore();
          }}
          scrollEventThrottle={200}
        >
          <View style={styles.composer}>
            <TextInput
              value={text}
              onChangeText={setText}
              placeholder="Share a moment with the community..."
              placeholderTextColor={theme.textMute}
              style={styles.input}
              multiline
              maxLength={2000}
            />
            {image ? (
              <View style={styles.previewRow}>
                <Image source={{ uri: image.uri }} style={styles.preview} />
                <Pressable onPress={() => setImage(null)} style={styles.removeImg} accessibilityRole="button" accessibilityLabel="Remove photo">
                  <MaterialCommunityIcons name="close" size={16} color={theme.white} />
                </Pressable>
              </View>
            ) : null}
            <View style={styles.composerRow}>
              <Pressable onPress={pickImage} style={styles.iconBtn} accessibilityRole="button" accessibilityLabel="Attach photo">
                <MaterialCommunityIcons name="image-plus" size={22} color={theme.coral} />
              </Pressable>
              <Pressable onPress={submit} disabled={busy || (!text.trim() && !image)} style={[styles.btn, (busy || (!text.trim() && !image)) && styles.btnOff]}>
                <Text style={styles.btnText}>{busy ? 'Posting…' : 'Post'}</Text>
              </Pressable>
            </View>
          </View>

          {flash ? <Text style={styles.flash}>{flash}</Text> : null}
          {error ? <Text style={styles.error}>{error}</Text> : null}
          {loading ? <ActivityIndicator color={theme.electric} style={{ marginTop: 24 }} /> : null}
          {!loading && posts.length === 0 ? <Text style={styles.empty}>No posts yet. Share the first one.</Text> : null}

          {posts.map((p) => (
            <View key={p.id} style={styles.card}>
              <View style={styles.cardHead}>
                <View style={styles.avatar}><Text style={styles.avatarText}>{(p.author_name || 'M').slice(0, 1).toUpperCase()}</Text></View>
                <View style={{ flex: 1 }}>
                  <Text style={styles.author}>{p.author_name}</Text>
                  <Text style={styles.time}>{p.created_at}</Text>
                </View>
                {p.mine ? (
                  confirmDelete === p.id ? (
                    <View style={styles.confirmRow}>
                      <Pressable onPress={() => doDelete(p.id)} style={styles.confirmBtn}><Text style={styles.confirmText}>Delete</Text></Pressable>
                      <Pressable onPress={() => setConfirmDelete(null)} style={styles.confirmBtnGhost}><Text style={styles.confirmGhostText}>Cancel</Text></Pressable>
                    </View>
                  ) : (
                    <Pressable onPress={() => setConfirmDelete(p.id)} hitSlop={8} accessibilityRole="button" accessibilityLabel="Delete post">
                      <MaterialCommunityIcons name="trash-can-outline" size={20} color={theme.textMute} />
                    </Pressable>
                  )
                ) : (
                  reporting === p.id ? (
                    <View style={styles.reportBox}>
                      <TextInput
                        value={reportReason}
                        onChangeText={setReportReason}
                        placeholder="Why are you reporting this?"
                        placeholderTextColor={theme.textMute}
                        style={styles.reportInput}
                        maxLength={300}
                      />
                      <View style={styles.confirmRow}>
                        <Pressable onPress={() => doReport(p.id)} style={styles.confirmBtn}><Text style={styles.confirmText}>Send report</Text></Pressable>
                        <Pressable onPress={() => { setReporting(null); setReportReason(''); }} style={styles.confirmBtnGhost}><Text style={styles.confirmGhostText}>Cancel</Text></Pressable>
                      </View>
                    </View>
                  ) : (
                    <Pressable onPress={() => setReporting(p.id)} hitSlop={8} accessibilityRole="button" accessibilityLabel="Report post">
                      <MaterialCommunityIcons name="flag-outline" size={20} color={theme.textMute} />
                    </Pressable>
                  )
                )}
              </View>
              {p.text ? <Text style={styles.body}>{p.text}</Text> : null}
              {p.media ? (
                <Image
                  source={{ uri: `${API_BASE}/app/media/${p.media.id}` }}
                  style={styles.photo}
                  resizeMode="cover"
                  accessibilityLabel="Post photo"
                />
              ) : null}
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
          {loadingMore ? <ActivityIndicator color={theme.electric} style={{ marginVertical: 16 }} /> : null}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  safe: { flex: 1, backgroundColor: 'transparent' },
  head: { paddingHorizontal: SP.lg, paddingBottom: SP.sm },
  back: { position: 'absolute', left: SP.lg, top: 0, padding: 4 },
  title: { fontFamily: F.b, fontSize: 22, color: theme.white, marginTop: 6 },
  sub: { fontFamily: F.r, fontSize: 12, color: theme.textDim, marginTop: 2 },
  scroll: { flex: 1 },
  content: { padding: SP.lg, paddingBottom: 120 },
  composer: { backgroundColor: theme.bgSurface, borderRadius: 16, padding: SP.md, marginBottom: SP.lg, borderWidth: 1, borderColor: theme.cardBorder[1] },
  input: { color: theme.white, fontFamily: F.r, fontSize: 14, minHeight: 60, textAlignVertical: 'top' },
  previewRow: { flexDirection: 'row', marginTop: 8 },
  preview: { width: 84, height: 84, borderRadius: 12 },
  removeImg: { position: 'absolute', left: 72, top: -6, width: 24, height: 24, borderRadius: 12, backgroundColor: theme.red, alignItems: 'center', justifyContent: 'center' },
  composerRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 10 },
  iconBtn: { width: 42, height: 42, borderRadius: 12, alignItems: 'center', justifyContent: 'center', backgroundColor: theme.isDark ? 'rgba(255,118,95,0.12)' : 'rgba(255,118,95,0.08)' },
  btn: { paddingHorizontal: 18, paddingVertical: 9, borderRadius: 12, backgroundColor: theme.primary },
  btnOff: { opacity: 0.5 },
  btnText: { color: theme.white, fontFamily: F.s, fontSize: 13 },
  flash: { color: theme.green, fontFamily: F.r, fontSize: 13, marginBottom: 12 },
  error: { color: theme.red, fontFamily: F.r, fontSize: 13, marginBottom: 12 },
  empty: { color: theme.textDim, fontFamily: F.r, fontSize: 14, textAlign: 'center', marginTop: 24 },
  card: { backgroundColor: theme.bgSurface, borderRadius: 16, padding: 14, marginBottom: 12, borderWidth: 1, borderColor: theme.cardBorder[1] },
  cardHead: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  avatar: { width: 40, height: 40, borderRadius: 20, backgroundColor: theme.bgElevated, alignItems: 'center', justifyContent: 'center', borderWidth: 1.5, borderColor: theme.coral },
  avatarText: { fontFamily: F.b, fontSize: 16, color: theme.white },
  author: { fontFamily: F.s, fontSize: 14, color: theme.white },
  time: { fontFamily: F.r, fontSize: 11, color: theme.textMute, marginTop: 1 },
  body: { fontFamily: F.r, fontSize: 14, color: theme.textDim, marginTop: 10, lineHeight: 20 },
  photo: { width: '100%', height: 210, borderRadius: 12, marginTop: 10, backgroundColor: theme.bgElevated },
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
  confirmRow: { flexDirection: 'row', gap: 8 },
  confirmBtn: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 10, backgroundColor: theme.red },
  confirmText: { fontFamily: F.s, fontSize: 12, color: theme.white },
  confirmBtnGhost: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 10, borderWidth: 1, borderColor: theme.cardBorder[1] },
  confirmGhostText: { fontFamily: F.m, fontSize: 12, color: theme.textDim },
  reportBox: { alignItems: 'flex-end' },
  reportInput: { color: theme.white, fontFamily: F.r, fontSize: 12.5, backgroundColor: theme.bgElevated, borderRadius: 10, paddingHorizontal: 10, paddingVertical: 6, width: 200, marginTop: 4 },
  });
}
