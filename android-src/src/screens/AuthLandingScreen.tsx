import React from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from '../components/GlowCard';
import { CloudStackLogo } from '../components/Logo';
import { PrimaryButton, SecondaryButton, TextLink } from '../components/Form';
import { APP_VERSION, BUILD_NUMBER, UPDATE_LABEL } from '../updates';
import { outcomeText, useUpdateCheck } from '../updateCheck';
import { useTheme, F } from '../theme';

const TONE_COLOR = { ok: '#2BE38A', warn: '#FFB454', info: '#94A3B8' } as const;

export function AuthLandingScreen({
  onSignUp,
  onLogIn,
}: {
  onSignUp: () => void;
  onLogIn: () => void;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const { status, busy, onCheck } = useUpdateCheck();
  const outcome = status.state === 'done' ? status.outcome : null;
  const text = outcome ? outcomeText(outcome) : null;

  return (
    <ScrollView
      style={styles.scroll}
      contentContainerStyle={styles.screen}
      showsVerticalScrollIndicator={false}
    >
      <GlowCard radius={26} style={styles.card} contentStyle={styles.cardContent}>
        <CloudStackLogo width={96} height={64} />
        <Text style={styles.title}>Deizzen Stack</Text>
        <Text style={styles.sub}>
          Fast, simple VPN accounts. Create an account on this phone, or log in with your username and password.
        </Text>
        <View style={styles.buttons}>
          <PrimaryButton label="Sign up" onPress={onSignUp} accessibilityLabel="Sign up" />
          <SecondaryButton label="Log in" onPress={onLogIn} accessibilityLabel="Log in" />
        </View>
        <Text style={styles.hint}>Log in on any phone with the same username and password.</Text>
        <TextLink
          label="Already use our Telegram bot? Log in, then connect it in Profile."
          onPress={onLogIn}
          accessibilityLabel="Open log in"
        />
        <View style={styles.versionBox}>
          <Text style={styles.version}>
            Version {APP_VERSION} · Build {BUILD_NUMBER}
          </Text>
          <Text style={styles.version}>Update ID {UPDATE_LABEL}</Text>
        </View>
        <Pressable
          onPress={onCheck}
          disabled={busy}
          accessibilityRole="button"
          accessibilityLabel="Check for updates"
          style={[styles.updateBtn, busy && styles.off]}
        >
          {busy ? (
            <ActivityIndicator color={theme.cyan} size="small" />
          ) : (
            <MaterialCommunityIcons name="cloud-refresh" size={16} color={theme.cyan} />
          )}
          <Text style={styles.updateText}>
            {status.state === 'checking'
              ? 'Checking for updates…'
              : status.state === 'downloading'
                ? 'Downloading update…'
                : 'Check for updates'}
          </Text>
        </Pressable>
        {text ? (
          <Text style={[styles.status, { color: TONE_COLOR[text.tone] }]}>{text.text}</Text>
        ) : (
          <Text style={styles.hint}>Checks for a newer version and restarts the app. No need to log in.</Text>
        )}
      </GlowCard>
    </ScrollView>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  scroll: { flex: 1 },
  screen: { flexGrow: 1, justifyContent: 'center', paddingHorizontal: 16, paddingVertical: 12 },
  card: { width: '100%' },
  cardContent: { alignItems: 'center', padding: 24 },
  title: { fontFamily: F.s, fontSize: 23, color: theme.white, marginTop: 10 },
  sub: { fontFamily: F.r, fontSize: 13.5, lineHeight: 20, color: theme.textDim, textAlign: 'center', marginTop: 8 },
  buttons: { alignSelf: 'stretch', marginTop: 6 },
  hint: { fontFamily: F.r, fontSize: 12.5, color: theme.textMute, textAlign: 'center', marginTop: 14 },
  versionBox: { alignItems: 'center', marginTop: 16 },
  version: { fontFamily: F.r, fontSize: 11.5, color: theme.textMute },
  updateBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    alignSelf: 'stretch',
    height: 40,
    borderRadius: 12,
    marginTop: 12,
    borderWidth: 1,
    borderColor: 'rgba(80,170,255,0.6)',
    backgroundColor: 'rgba(31,107,255,0.18)',
  },
  updateText: { fontFamily: F.m, fontSize: 13, color: theme.cyan, marginLeft: 6 },
  status: { fontFamily: F.r, fontSize: 12, lineHeight: 17, textAlign: 'center', marginTop: 10 },
  off: { opacity: 0.65 },
  });
}
