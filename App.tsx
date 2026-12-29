import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import * as SplashScreen from 'expo-splash-screen';
import { useFonts } from 'expo-font';
import { Poppins_400Regular } from '@expo-google-fonts/poppins/400Regular';
import { Poppins_500Medium } from '@expo-google-fonts/poppins/500Medium';
import { Poppins_600SemiBold } from '@expo-google-fonts/poppins/600SemiBold';
import { Poppins_700Bold } from '@expo-google-fonts/poppins/700Bold';
import { SafeAreaProvider, useSafeAreaInsets } from 'react-native-safe-area-context';
import { Background } from './src/components/Background';
import { BottomBar, TabKey } from './src/components/BottomBar';
import { HomeScreen } from './src/screens/HomeScreen';
import { ProfileScreen } from './src/screens/ProfileScreen';
import { ComingSoonScreen } from './src/screens/ComingSoonScreen';
import { C } from './src/theme';

SplashScreen.preventAutoHideAsync().catch(() => {});

function Root() {
  const insets = useSafeAreaInsets();
  const [tab, setTab] = useState<TabKey>('home');
  const topInset = Math.max(insets.top, 4);

  let screen: React.ReactNode;
  if (tab === 'home') {
    screen = <HomeScreen topInset={topInset} />;
  } else if (tab === 'profile') {
    screen = <ProfileScreen topInset={topInset} />;
  } else if (tab === 'users') {
    screen = <ComingSoonScreen title="Users" icon="account-group" topInset={topInset} />;
  } else if (tab === 'servers') {
    screen = <ComingSoonScreen title="Servers" icon="server" topInset={topInset} />;
  } else {
    screen = <ComingSoonScreen title="Quick Actions" icon="plus-circle" topInset={topInset} />;
  }

  return (
    <View style={styles.root}>
      <Background />
      <View style={styles.screen}>{screen}</View>
      <BottomBar active={tab} onChange={setTab} />
    </View>
  );
}

export default function App() {
  const [fontsLoaded, fontError] = useFonts({
    Poppins_400Regular,
    Poppins_500Medium,
    Poppins_600SemiBold,
    Poppins_700Bold,
  });

  useEffect(() => {
    if (fontsLoaded || fontError) {
      SplashScreen.hideAsync().catch(() => {});
    }
  }, [fontsLoaded, fontError]);

  if (!fontsLoaded && !fontError) {
    return <View style={styles.root} />;
  }

  return (
    <SafeAreaProvider>
      <StatusBar hidden />
      <Root />
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: C.bgDeep },
  screen: { flex: 1 },
});
