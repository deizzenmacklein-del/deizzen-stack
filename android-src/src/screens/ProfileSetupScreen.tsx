import React, { useCallback, useRef, useState } from 'react';
import { TextInput } from 'react-native';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { describeAuthError } from '../auth/errors';
import { AuthCard } from '../components/AuthCard';
import { Avatar } from '../components/Avatar';
import { ErrorText, Field, PrimaryButton, SecondaryButton } from '../components/Form';
import { F } from '../theme';

export function ProfileSetupScreen({
  photoUri,
  onPickPhoto,
  onSaveName,
  onSkip,
}: {
  photoUri: string | null;
  onPickPhoto: () => Promise<string | null>;
  onSaveName: (name: string) => Promise<void>;
  onSkip: () => void;
}) {
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nameRef = useRef<React.ComponentRef<typeof TextInput>>(null);

  const pick = useCallback(async () => {
    setError(null);
    const err = await onPickPhoto();
    if (err) setError(err);
  }, [onPickPhoto]);

  const submit = useCallback(async () => {
    if (busy) return;
    setError(null);
    const clean = name.trim();
    if (!clean) {
      setError('Enter your profile name, or tap Skip.');
      return;
    }
    setBusy(true);
    try {
      await onSaveName(clean);
    } catch (err) {
      setError(describeAuthError(err));
    } finally {
      setBusy(false);
    }
  }, [busy, name, onSaveName]);

  return (
    <AuthCard title="Set up your profile" subtitle="Add a name and a photo. You can change them later.">
      <View style={styles.avatarWrap}>
        <View style={styles.avatarRing}>
          <Avatar size={88} uri={photoUri} />
        </View>
        <Pressable onPress={pick} style={styles.photoBtn} accessibilityRole="button" accessibilityLabel="Choose photo">
          <MaterialCommunityIcons name="camera" size={16} color="#BFE9FF" />
          <Text style={styles.photoText}>Choose photo</Text>
        </Pressable>
      </View>
      <Field ref={nameRef} label="Profile name" value={name} onChangeText={setName} placeholder="Your name" editable={!busy} autoCapitalize="words" autoComplete="name" textContentType="name" returnKeyType="done" onSubmitEditing={submit} />
      <ErrorText message={error} />
      <PrimaryButton label="Continue" onPress={submit} busy={busy} accessibilityLabel="Continue" />
      <SecondaryButton label="Skip" onPress={onSkip} disabled={busy} accessibilityLabel="Skip" />
    </AuthCard>
  );
}

const styles = StyleSheet.create({
  avatarWrap: { alignItems: 'center', marginTop: 12 },
  avatarRing: {
    width: 98,
    height: 98,
    borderRadius: 49,
    borderWidth: 2,
    borderColor: '#5CBCFF',
    alignItems: 'center',
    justifyContent: 'center',
  },
  photoBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: 10,
    paddingVertical: 8,
    paddingHorizontal: 14,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: 'rgba(110,190,255,0.5)',
    backgroundColor: 'rgba(31,107,255,0.18)',
  },
  photoText: { fontFamily: F.m, fontSize: 13, color: '#BFE9FF', marginLeft: 6 },
});
