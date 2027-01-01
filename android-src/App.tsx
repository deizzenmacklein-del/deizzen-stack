import React, { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, KeyboardAvoidingView, Platform, Pressable, StyleSheet, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import * as SplashScreen from 'expo-splash-screen';
import { useFonts } from 'expo-font';
import { Poppins_400Regular } from '@expo-google-fonts/poppins/400Regular';
import { Poppins_500Medium } from '@expo-google-fonts/poppins/500Medium';
import { Poppins_600SemiBold } from '@expo-google-fonts/poppins/600SemiBold';
import { Poppins_700Bold } from '@expo-google-fonts/poppins/700Bold';
import { SafeAreaProvider, useSafeAreaInsets } from 'react-native-safe-area-context';
import { Background } from './src/components/Background';
import { GlowCard } from './src/components/GlowCard';
import { BottomBar, TabKey } from './src/components/BottomBar';
import { HomeScreen } from './src/screens/HomeScreen';
import { ChatScreen } from './src/screens/ChatScreen';
import { CommunityScreen } from './src/screens/CommunityScreen';
import { PulseScreen } from './src/screens/PulseScreen';
import { autoApplyUpdate } from './src/updates';
import { ProfileScreen } from './src/screens/ProfileScreen';
import { AccountsScreen, AccountDetailScreen } from './src/screens/AccountsScreen';
import { CreateScreen } from './src/screens/CreateScreen';
import { ServersScreen } from './src/screens/ServersScreen';
import { AdminScreen } from './src/screens/AdminScreen';
import { InfoScreen, InfoTopic, NotificationsScreen } from './src/screens/MoreScreens';
import { AuthLandingScreen } from './src/screens/AuthLandingScreen';
import { SignUpScreen } from './src/screens/SignUpScreen';
import { LoginScreen } from './src/screens/LoginScreen';
import { ProfileSetupScreen } from './src/screens/ProfileSetupScreen';
import { ImportScreen } from './src/screens/ImportScreen';
import { ToastProvider, useToast } from './src/components/Toast';
import { useAuth, useProfilePhoto } from './src/auth';
import type { MeData } from './src/auth/types';
import { updateProfileName } from './src/api';
import { useHomeData } from './src/data';
import * as Notifications from 'expo-notifications';
import { configurePush, disablePush, enablePush, type PushStatus } from './src/push';
import { C, F } from './src/theme';

SplashScreen.preventAutoHideAsync().catch(() => {});

// Never wait on fonts longer than this: the app shows with the system font.
const FONT_TIMEOUT_MS = 3500;

type AuthStep = 'landing' | 'signup' | 'login';
type Onboarding = null | 'profile' | 'import';
type Overlay =
  | null
  | { kind: 'account'; id: number; backTo?: 'admin' }
  | { kind: 'admin' }
  | { kind: 'notifications' }
  | { kind: 'chat' }
  | { kind: 'pulse' }
  | { kind: 'servers' }
  | { kind: 'info'; topic: InfoTopic };

function importMessage(me: MeData): string {
  if (!me.linked) return 'Telegram account connected.';
  const plan = me.plan || 'Free';
  return me.days_left > 0 ? `Imported: ${plan}, ${me.days_left} days left.` : `Imported: ${plan}.`;
}

function Root() {
  const insets = useSafeAreaInsets();
  const [tab, setTab] = useState<TabKey>('home');
  const topInset = Math.max(insets.top, 4);
  const { state, signIn, signOut, retryRead } = useAuth();
  const { photoUri, pickPhoto, clearPhoto } = useProfilePhoto();
  const { show } = useToast();
  const [authStep, setAuthStep] = useState<AuthStep>('landing');
  const [onboarding, setOnboarding] = useState<Onboarding>(null);
  const [profileImport, setProfileImport] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [accountsKey, setAccountsKey] = useState(0);
  const [overlay, setOverlay] = useState<Overlay>(null);
  const [pushInfo, setPushInfo] = useState<{ status: PushStatus; message: string }>({ status: 'idle', message: '' });
  const [createProtocol, setCreateProtocol] = useState('');
  const data = useHomeData(state.token, refreshKey);
  const refresh = useCallback(() => setRefreshKey((k) => k + 1), []);
  const refreshAccounts = useCallback(() => {
    setRefreshKey((k) => k + 1);
    setAccountsKey((k) => k + 1);
  }, []);

  // Phone push alerts: set up channels once, then register this device when signed in.
  // Also apply a ready over-the-air update at start, so JS changes arrive without a new APK.
  useEffect(() => {
    configurePush();
    autoApplyUpdate().catch(() => {});
  }, []);

  useEffect(() => {
    const tok = state.token;
    if (!tok) {
      setPushInfo({ status: 'idle', message: '' });
      return;
    }
    let alive = true;
    enablePush(tok).then((res) => {
      if (alive) setPushInfo(res);
    });
    return () => {
      alive = false;
    };
  }, [state.token]);

  useEffect(() => {
    const tok = state.token;
    if (!tok) return;
    const sub = Notifications.addNotificationResponseReceivedListener(() => {
      setOverlay({ kind: 'notifications' });
      refresh();
    });
    return () => sub.remove();
  }, [state.token, refresh]);

  const onPickPhoto = useCallback(() => {
    pickPhoto().then((err) => {
      if (err) show(err);
    });
  }, [pickPhoto, show]);

  const onSignedUp = useCallback(
    async (token: string) => {
      await signIn(token);
      setOnboarding('profile');
      setTab('home');
      setOverlay(null);
    },
    [signIn],
  );

  const onLoggedIn = useCallback(
    async (token: string) => {
      await signIn(token);
      setOnboarding(null);
      setProfileImport(false);
      setTab('home');
      setOverlay(null);
      setAuthStep('landing');
      refresh();
    },
    [signIn, refresh],
  );

  const onSignOut = useCallback(async () => {
    const tok = state.token;
    if (tok) await disablePush(tok);
    await clearPhoto();
    await signOut();
    setOnboarding(null);
    setProfileImport(false);
    setTab('home');
    setOverlay(null);
    setAuthStep('landing');
  }, [clearPhoto, signOut, state.token]);

  const onEnablePush = useCallback(async () => {
    const tok = state.token;
    if (!tok) return;
    setPushInfo({ status: 'checking', message: '' });
    const res = await enablePush(tok);
    setPushInfo(res);
    if (res.message) show(res.message);
    refresh();
  }, [state.token, show, refresh]);

  const changeTab = useCallback((key: TabKey) => {
    setOverlay(null);
    if (key === 'plus') setCreateProtocol('');
    setTab(key);
  }, []);

  const openCreate = useCallback((protocol?: string) => {
    setOverlay(null);
    setCreateProtocol(protocol || '');
    setTab('plus');
  }, []);

  if (state.loading) {
    return (
      <View style={styles.root}>
        <Background />
        <View style={styles.loading}>
          <ActivityIndicator color={C.white} />
        </View>
      </View>
    );
  }

  if (state.readError) {
    return (
      <ErrorScreen
        title="Saved sign-in not readable"
        text="The app could not read the sign-in saved on this phone. Tap Retry."
        onRetry={retryRead}
      />
    );
  }

  if (!state.token) {
    return (
      <View style={styles.root}>
        <Background />
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
          <View style={[styles.screen, { paddingTop: topInset, paddingBottom: Math.max(insets.bottom, 12) }]}>
          {authStep === 'signup' ? (
            <SignUpScreen
              onBack={() => setAuthStep('landing')}
              onDone={onSignedUp}
              onLogIn={() => setAuthStep('login')}
            />
          ) : authStep === 'login' ? (
            <LoginScreen
              onBack={() => setAuthStep('landing')}
              onDone={onLoggedIn}
              onSignUp={() => setAuthStep('signup')}
            />
          ) : (
            <AuthLandingScreen onSignUp={() => setAuthStep('signup')} onLogIn={() => setAuthStep('login')} />
          )}
        </View>
        </KeyboardAvoidingView>
      </View>
    );
  }

  if (onboarding === 'profile') {
    return (
      <View style={styles.root}>
        <Background />
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
          <View style={[styles.screen, { paddingTop: topInset, paddingBottom: Math.max(insets.bottom, 12) }]}>
          <ProfileSetupScreen
            photoUri={photoUri}
            onPickPhoto={pickPhoto}
            onSaveName={async (name) => {
              await updateProfileName(state.token as string, name);
              refresh();
              setOnboarding('import');
            }}
            onSkip={() => setOnboarding('import')}
          />
        </View>
        </KeyboardAvoidingView>
      </View>
    );
  }

  if (onboarding === 'import') {
    return (
      <View style={styles.root}>
        <Background />
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
          <View style={[styles.screen, { paddingTop: topInset, paddingBottom: Math.max(insets.bottom, 12) }]}>
          <ImportScreen
            token={state.token}
            mode="onboarding"
            onDone={(me) => {
              refresh();
              setOnboarding(null);
              setTab('home');
              show(importMessage(me));
            }}
            onSkip={() => {
              setOnboarding(null);
              setTab('home');
            }}
          />
        </View>
        </KeyboardAvoidingView>
      </View>
    );
  }

  if (profileImport) {
    return (
      <View style={styles.root}>
        <Background />
        <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
          <View style={[styles.screen, { paddingTop: topInset, paddingBottom: Math.max(insets.bottom, 12) }]}>
          <ImportScreen
            token={state.token}
            mode="profile"
            onDone={(me) => {
              setProfileImport(false);
              refresh();
              setTab('home');
              show(importMessage(me));
            }}
            onSkip={() => setProfileImport(false)}
            onBack={() => setProfileImport(false)}
          />
        </View>
        </KeyboardAvoidingView>
      </View>
    );
  }

  const token = state.token;
  const isAdmin = !!(data.data?.me as any)?.is_admin;
  let screen: React.ReactNode;
  if (overlay?.kind === 'account') {
    screen = (
      <AccountDetailScreen
        topInset={topInset}
        token={token}
        accountId={overlay.id}
        isAdmin={isAdmin}
        onBack={() => setOverlay(overlay.backTo === 'admin' ? { kind: 'admin' } : null)}
        onChanged={refreshAccounts}
      />
    );
  } else if (overlay?.kind === 'admin') {
    screen = (
      <AdminScreen
        topInset={topInset}
        token={token}
        onBack={() => setOverlay(null)}
        onOpenAccount={(id) => setOverlay({ kind: 'account', id, backTo: 'admin' })}
      />
    );
  } else if (overlay?.kind === 'notifications') {
    screen = <NotificationsScreen topInset={topInset} token={token} onBack={() => { setOverlay(null); refresh(); }} />;
  } else if (overlay?.kind === 'chat') {
    screen = <ChatScreen topInset={topInset} token={token} onReadChange={refresh} onBack={() => { setOverlay(null); refresh(); }} />;
  } else if (overlay?.kind === 'pulse') {
    screen = <PulseScreen topInset={topInset} token={token} onBack={() => { setOverlay(null); refresh(); }} />;
  } else if (overlay?.kind === 'servers') {
    screen = <ServersScreen topInset={topInset} token={token} onBack={() => setOverlay(null)} />;
  } else if (overlay?.kind === 'info') {
    screen = <InfoScreen topInset={topInset} topic={overlay.topic} onBack={() => setOverlay(null)} />;
  } else if (tab === 'home') {
    screen = (
      <HomeScreen
        topInset={topInset}
        token={token}
        data={data}
        photoUri={photoUri}
        onPickPhoto={onPickPhoto}
        onRefresh={refresh}
        onOpenProfile={() => setTab('profile')}
        onOpenAccounts={() => setTab('mystack')}
        onOpenServers={() => setTab('servers')}
        onOpenNotifications={() => setOverlay({ kind: 'notifications' })}
        onOpenAdmin={() => setOverlay({ kind: 'admin' })}
        onOpenChat={() => setTab('messages')}
        onCreate={openCreate}
      />
    );
  } else if (tab === 'users' || tab === 'accounts' || tab === 'mystack') {
    screen = (
      <AccountsScreen
        topInset={topInset}
        token={token}
        isAdmin={isAdmin}
        reloadKey={accountsKey}
        onOpen={(id) => setOverlay({ kind: 'account', id })}
      />
    );
  } else if (tab === 'community' || tab === 'discover') {
    screen = <CommunityScreen topInset={topInset} token={token} onOpenChat={() => setOverlay({ kind: 'chat' })} onOpenPulse={() => setOverlay({ kind: 'pulse' })} />;
  } else if (tab === 'chat' || tab === 'messages') {
    screen = <ChatScreen topInset={topInset} token={token} onReadChange={refresh} />;
  } else if (tab === 'pulse') {
    screen = <PulseScreen topInset={topInset} token={token} />;
  } else if (tab === 'create' || tab === 'plus') {
    screen = (
      <CreateScreen
        topInset={topInset}
        token={token}
        planState={data.data?.me?.plan_state || null}
        initialProtocol={createProtocol}
        onCreated={refreshAccounts}
        onOpenProfile={() => setTab('profile')}
      />
    );
  } else if (tab === 'servers') {
    screen = <ServersScreen topInset={topInset} token={token} />;
  } else {
    screen = (
      <ProfileScreen
        topInset={topInset}
        token={token}
        data={data.data}
        photoUri={photoUri}
        onPickPhoto={onPickPhoto}
        onSignOut={onSignOut}
        onConnectTelegram={() => setProfileImport(true)}
        onOpenAdmin={() => setOverlay({ kind: 'admin' })}
        onOpenNotifications={() => setOverlay({ kind: 'notifications' })}
        onOpenInfo={(topic) => setOverlay({ kind: 'info', topic })}
        onReload={refresh}
        pushStatus={pushInfo.status}
        pushMessage={pushInfo.message}
        onEnablePush={onEnablePush}
      />
    );
  }

  return (
    <View style={styles.root}>
      <Background />
      <View style={styles.screen}>{screen}</View>
      {overlay === null ? (
        <BottomBar active={tab} onChange={changeTab} chatUnread={data.data?.chat_unread ?? 0} />
      ) : null}
    </View>
  );
}

function ErrorScreen({
  onRetry,
  title = 'Something went wrong',
  text = 'The app could not start. Tap Retry.',
}: {
  onRetry: () => void;
  title?: string;
  text?: string;
}) {
  return (
    <View style={styles.root}>
      <Background />
      <View style={styles.errorWrap}>
        <GlowCard radius={26} style={styles.errorCard} contentStyle={styles.errorCardContent}>
          <Text style={styles.errorTitle}>{title}</Text>
          <Text style={styles.errorText}>{text}</Text>
          <Pressable
            onPress={onRetry}
            style={styles.retryBtn}
            accessibilityRole="button"
            accessibilityLabel="Retry"
          >
            <Text style={styles.retryText}>Retry</Text>
          </Pressable>
        </GlowCard>
      </View>
    </View>
  );
}

type BoundaryState = { failed: boolean; key: number };

class ErrorBoundary extends React.Component<{ children: React.ReactNode }, BoundaryState> {
  state: BoundaryState = { failed: false, key: 0 };

  static getDerivedStateFromError(): Partial<BoundaryState> {
    return { failed: true };
  }

  componentDidCatch() {
    // Error is already shown in ErrorScreen; nothing else to do.
  }

  retry = () => {
    this.setState((prev) => ({ failed: false, key: prev.key + 1 }));
  };

  render() {
    if (this.state.failed) {
      return <ErrorScreen onRetry={this.retry} />;
    }
    return <React.Fragment key={this.state.key}>{this.props.children}</React.Fragment>;
  }
}

export default function App() {
  const [fontsLoaded, fontError] = useFonts({
    Poppins_400Regular,
    Poppins_500Medium,
    Poppins_600SemiBold,
    Poppins_700Bold,
  });
  const [fontTimedOut, setFontTimedOut] = useState(false);

  useEffect(() => {
    if (fontsLoaded || fontError) return;
    const timer = setTimeout(() => setFontTimedOut(true), FONT_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [fontsLoaded, fontError]);

  const ready = fontsLoaded || !!fontError || fontTimedOut;

  useEffect(() => {
    if (ready) {
      SplashScreen.hideAsync().catch(() => {});
    }
  }, [ready]);

  if (!ready) {
    return (
      <View style={styles.root}>
        <Background />
      </View>
    );
  }

  return (
    <SafeAreaProvider>
      <StatusBar hidden />
      <ErrorBoundary>
        <ToastProvider>
          <Root />
        </ToastProvider>
      </ErrorBoundary>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  screen: { flex: 1 },
  loading: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  errorWrap: { flex: 1, justifyContent: 'center', paddingHorizontal: 16 },
  errorCard: { width: '100%' },
  errorCardContent: { alignItems: 'center', padding: 24 },
  errorTitle: { fontFamily: F.s, fontSize: 20, color: C.white, textAlign: 'center' },
  errorText: { fontFamily: F.r, fontSize: 13.5, lineHeight: 20, color: C.textDim, textAlign: 'center', marginTop: 8 },
  retryBtn: {
    height: 48,
    borderRadius: 14,
    marginTop: 18,
    alignSelf: 'stretch',
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1.4,
    borderColor: 'rgba(255,177,142,0.7)',
    backgroundColor: '#E8556D',
  },
  retryText: { fontFamily: F.s, fontSize: 14.5, color: C.white },
});
