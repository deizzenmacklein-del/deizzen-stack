import React, { createContext, useContext, useRef } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from './GlowCard';
import { useTheme, F } from '../theme';

type ScrollInstance = React.ComponentRef<typeof ScrollView>;
type ScrollContextValue = { scrollRef: React.RefObject<ScrollInstance | null> };
const AuthScrollContext = createContext<ScrollContextValue | null>(null);

export function useAuthScroll() {
  return useContext(AuthScrollContext);
}

/** Same glass card style as the rest of the app, for sign-up, log-in and setup. */
export function AuthCard({
  title,
  subtitle,
  onBack,
  children,
}: {
  title: string;
  subtitle?: string;
  onBack?: () => void;
  children: React.ReactNode;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const scrollRef = useRef<ScrollInstance>(null);
  return (
    <AuthScrollContext.Provider value={{ scrollRef }}>
      <KeyboardAvoidingView style={styles.kav} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={Platform.OS === 'ios' ? 8 : 0}>
        <ScrollView
          ref={scrollRef}
          style={styles.scroll}
          contentContainerStyle={styles.wrap}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
          automaticallyAdjustKeyboardInsets
        >
          <GlowCard radius={26} style={styles.card} contentStyle={styles.cardContent}>
            {onBack ? (
              <Pressable onPress={onBack} style={styles.back} hitSlop={8} accessibilityRole="button" accessibilityLabel="Back">
                <MaterialCommunityIcons name="arrow-left" size={20} color={theme.textDim} />
                <Text style={styles.backText}>Back</Text>
              </Pressable>
            ) : null}
            <Text style={styles.title}>{title}</Text>
            {subtitle ? <Text style={styles.sub}>{subtitle}</Text> : null}
            <View style={styles.body}>{children}</View>
          </GlowCard>
        </ScrollView>
      </KeyboardAvoidingView>
    </AuthScrollContext.Provider>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  kav: { flex: 1 },
  scroll: { flex: 1 },
  wrap: { flexGrow: 1, justifyContent: 'center', paddingHorizontal: 20, paddingTop: 32, paddingBottom: 140 },
  card: { width: '100%' },
  cardContent: { alignItems: 'center', paddingHorizontal: 24, paddingTop: 30, paddingBottom: 28 },
  back: { position: 'absolute', top: 18, left: 18, flexDirection: 'row', alignItems: 'center', zIndex: 2, padding: 6 },
  backText: { fontFamily: F.m, fontSize: 13, color: theme.textDim, marginLeft: 5 },
  title: { fontFamily: F.b, fontSize: 30, lineHeight: 36, letterSpacing: -0.7, color: theme.white, textAlign: 'left', alignSelf: 'stretch', marginTop: 18 },
  sub: { fontFamily: F.r, fontSize: 14, lineHeight: 22, color: theme.textDim, textAlign: 'left', alignSelf: 'stretch', marginTop: 8 },
  body: { alignSelf: 'stretch', marginTop: 18 }
  });
}
