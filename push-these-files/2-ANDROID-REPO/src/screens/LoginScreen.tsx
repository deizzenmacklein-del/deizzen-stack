import React, { useCallback, useRef, useState } from 'react';
import { TextInput } from 'react-native';
import { appLogin } from '../api';
import { describeAuthError } from '../auth/errors';
import { AuthCard } from '../components/AuthCard';
import { ErrorText, Field, PrimaryButton, TextLink } from '../components/Form';

export function LoginScreen({
  onBack,
  onDone,
  onSignUp,
}: {
  onBack: () => void;
  onDone: (token: string) => Promise<void>;
  onSignUp: () => void;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const userRef = useRef<React.ComponentRef<typeof TextInput>>(null);
  const passRef = useRef<React.ComponentRef<typeof TextInput>>(null);

  const submit = useCallback(async () => {
    if (busy) return;
    setError(null);
    if (!username.trim() || !password) {
      setError('Enter your username and password.');
      return;
    }
    setBusy(true);
    try {
      const res = await appLogin(username.trim(), password);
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
  }, [busy, username, password, onDone]);

  return (
    <AuthCard title="Welcome back" subtitle="Sign in to manage your secure access and stay connected to your stack." onBack={onBack}>
      <Field ref={userRef} label="Username" value={username} onChangeText={setUsername} placeholder="Your username" editable={!busy} autoCapitalize="none" autoComplete="username" textContentType="username" returnKeyType="next" onSubmitEditing={() => passRef.current?.focus()} />
      <Field ref={passRef} label="Password" value={password} onChangeText={setPassword} placeholder="Your password" secure editable={!busy} autoComplete="password" textContentType="password" returnKeyType="done" onSubmitEditing={submit} />
      <ErrorText message={error} />
      <PrimaryButton label="Log in" onPress={submit} busy={busy} accessibilityLabel="Log in" />
      <TextLink label="New here? Sign up" onPress={onSignUp} accessibilityLabel="Sign up instead" />
    </AuthCard>
  );
}
