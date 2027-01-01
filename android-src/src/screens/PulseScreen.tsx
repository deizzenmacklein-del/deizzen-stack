import React from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useTheme, F, SP } from '../theme';

// Pulse is a planned flagship vertical-video experience. The backend does not
// yet provide a video feed, so this screen is intentionally honest about that.
export function PulseScreen({ topInset }: { topInset: number }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  return (
    <SafeAreaView style={styles.safe} edges={['top']}>
      <View style={[styles.head, { paddingTop: topInset + 6 }]}>
        <Text style={styles.title}>Pulse</Text>
        <Text style={styles.sub}>Immersive vertical video is coming soon.</Text>
      </View>
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.card}>
          <Text style={styles.cardTitle}>Not available yet</Text>
          <Text style={styles.cardBody}>
            Pulse will show full-screen vertical videos with swipe navigation, likes, comments, and creator profiles. The video feed backend and media pipeline are not implemented yet, so this screen does not pretend to play videos.
          </Text>
        </View>
        <View style={styles.card}>
          <Text style={styles.cardTitle}>What is ready</Text>
          <Text style={styles.cardBody}>
            Community posts, likes, comments, user discovery, and direct messages are available from Discover and Messages.
          </Text>
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  safe: { flex: 1, backgroundColor: theme.bgDeep },
  head: { paddingHorizontal: SP.lg, paddingBottom: SP.sm },
  title: { fontFamily: F.b, fontSize: 22, color: theme.white },
  sub: { fontFamily: F.r, fontSize: 12, color: theme.textDim, marginTop: 4 },
  content: { padding: SP.lg, paddingBottom: 120 },
  card: { backgroundColor: theme.bgSurface, borderRadius: 16, padding: SP.lg, marginBottom: SP.md, borderWidth: 1, borderColor: theme.cardBorder[1] },
  cardTitle: { fontFamily: F.s, fontSize: 15, color: theme.white, marginBottom: SP.sm },
  cardBody: { fontFamily: F.r, fontSize: 13, color: theme.textDim, lineHeight: 20 },
  });
}
