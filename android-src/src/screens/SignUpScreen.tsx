import React, { useCallback, useRef, useState } from 'react';
import { TextInput } from 'react-native';
import { appSignup } from '../api';
import { describeAuthError } from '../auth/errors';
import { AuthCard } from '../components/AuthCard';
import { ErrorText, Field, PrimaryButton, TextLink } from '../components/Form';

export function SignUpScreen({
  onBack,
  onDone,
  onLogIn,
}: {
  onBack: () => void;
  onDone: (token: string) => Promise<void>;
  onLogIn: () => void;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const userRef = useRef<React.ComponentRef<typeof TextInput>>(null);
  const passRef = useRef<React.ComponentRef<typeof TextInput>>(null);
  const confirmRef = useRef<React.ComponentRef<typeof TextInput>>(null);

  const submit = useCallback(async () => {
    if (busy) return;
    setError(null);
    const u = username.trim();
    if (!u) {
      setError('Enter a username.');
      return;
    }
    if (password.length < 8) {
      setError('Use a stronger password: at least 8 characters, with letters and numbers.');
      return;
    }
    if (password !== confirm) {
      setError('The two passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const res = await appSignup(u, password);
      try {
        await onDone(res.token);
      } catch {
        setError('Could not save your sign-in on this phone. Try again.');
      }
    } catch (err) {
      setError(describeAuthError(err));
    } finally {
      setBusy(false);
    }
  }, [busy, username, password, confirm, onDone]);

  return (
    <AuthCard
      title="Make it yours"
      subtitle="Create one secure account for your stack. You can use it on any phone."
      onBack={onBack}
    >
      <Field ref={userRef} label="Username" value={username} onChangeText={setUsername} placeholder="e.g. deizzen_1" editable={!busy} autoCapitalize="none" autoComplete="username" textContentType="username" returnKeyType="next" onSubmitEditing={() => passRef.current?.focus()} />
      <Field ref={passRef} label="Password" value={password} onChangeText={setPassword} placeholder="At least 8 characters" secure editable={!busy} autoComplete="password" textContentType="newPassword" returnKeyType="next" onSubmitEditing={() => confirmRef.current?.focus()} />
      <Field ref={confirmRef} label="Confirm password" value={confirm} onChangeText={setConfirm} placeholder="Type the password again" secure editable={!busy} autoComplete="password" textContentType="newPassword" returnKeyType="done" onSubmitEditing={submit} />
      <ErrorText message={error} />
      <PrimaryButton label="Create account" onPress={submit} busy={busy} accessibilityLabel="Create account" />
      <TextLink label="I already have an account. Log in" onPress={onLogIn} accessibilityLabel="Log in instead" />
    </AuthCard>
  );
}
