import React, { useCallback, useState } from 'react';
import { importAppId } from '../api';
import { describeAuthError } from '../auth/errors';
import type { MeData } from '../auth/types';
import { AuthCard } from '../components/AuthCard';
import { ErrorText, Field, PrimaryButton, SecondaryButton } from '../components/Form';
import { useTheme, F } from '../theme';
import { StyleSheet, Text } from 'react-native';

export function ImportScreen({
  token,
  mode,
  onDone,
  onSkip,
  onBack,
}: {
  token: string;
  mode: 'onboarding' | 'profile';
  onDone: (me: MeData) => void;
  onSkip: () => void;
  onBack?: () => void;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const [appId, setAppId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = useCallback(async () => {
    if (busy) return;
    setError(null);
    const id = appId.trim();
    if (!id) {
      setError('Paste your App ID from the bot.');
      return;
    }
    setBusy(true);
    try {
      const res = await importAppId(token, id);
      onDone(res.me);
    } catch (err) {
      setError(describeAuthError(err));
    } finally {
      setBusy(false);
    }
  }, [busy, appId, token, onDone]);

  const isOnboarding = mode === 'onboarding';
  return (
    <AuthCard
      title="Already use our Telegram bot?"
      subtitle="Open the bot and tap Get App ID. It shows a long ID. Copy it and paste it here. Your days, plan and accounts come in by themselves."
      onBack={isOnboarding ? undefined : onBack}
    >
      <Field label="App ID" value={appId} onChangeText={setAppId} placeholder="Paste your App ID" editable={!busy} />
      <ErrorText message={error} />
      <PrimaryButton label="Connect" onPress={submit} busy={busy} accessibilityLabel="Connect" />
      <SecondaryButton
        label={isOnboarding ? 'Set up later' : 'Not now'}
        onPress={onSkip}
        disabled={busy}
        accessibilityLabel={isOnboarding ? 'Set up later' : 'Not now'}
      />
      <Text style={styles.hint}>
        {isOnboarding
          ? 'You can do this later under Profile. A new app account starts on the free 2-day trial with no approval step.'
          : 'A new app account starts on the free 2-day trial with no approval step.'}
      </Text>
    </AuthCard>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  hint: { fontFamily: F.r, fontSize: 12.5, lineHeight: 18, color: theme.textMute, marginTop: 12, textAlign: 'center' },
  });
}
