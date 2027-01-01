import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useTheme, F } from '../theme';

export type TabKey =
  | 'home' | 'accounts' | 'create' | 'community' | 'profile' | 'me'
  // legacy keys accepted so older in-app deep links and screens keep working
  | 'discover' | 'pulse' | 'messages' | 'mystack' | 'plus' | 'admin' | 'servers' | 'users' | 'chat';

type Tab = { key: TabKey; label: string; icon: string };

// Five primary destinations: Home, Accounts, Create, Community, Me.
// Admin opens from Me. Pulse sits at the top of Community.
const TABS: Tab[] = [
  { key: 'home', label: 'Home', icon: 'home-variant' },
  { key: 'accounts', label: 'Accounts', icon: 'server-network' },
  { key: 'create', label: 'Create', icon: 'plus-circle' },
  { key: 'community', label: 'Community', icon: 'account-group' },
  { key: 'me', label: 'Me', icon: 'account-circle' },
];

type Props = { active: TabKey; onChange: (key: TabKey) => void; chatUnread?: number };

function TabButton({ tab, active, onPress, badge, theme }: { tab: Tab; active: boolean; onPress: () => void; badge?: number; theme: ReturnType<typeof useTheme> }) {
  const color = active ? theme.white : theme.textMute;
  return (
    <Pressable
      style={({ pressed }) => [styles.tab, pressed && { opacity: 0.75 }]}
      onPress={onPress}
      accessibilityRole="tab"
      accessibilityState={{ selected: active }}
      accessibilityLabel={badge ? `${tab.label}, ${badge} unread` : tab.label}
    >
      <View>
        <MaterialCommunityIcons name={tab.icon as any} size={active ? 25 : 23} color={color} />
        {badge ? (
          <View style={styles.badge}>
            <Text style={styles.badgeText}>{badge > 99 ? '99+' : String(badge)}</Text>
          </View>
        ) : null}
      </View>
      <Text style={[styles.tabLabel, { color }]} numberOfLines={1}>{tab.label}</Text>
      {active ? <View style={[styles.activeDot, { backgroundColor: theme.primary }]} /> : null}
    </Pressable>
  );
}

export function BottomBar({ active, onChange, chatUnread = 0 }: Props) {
  const insets = useSafeAreaInsets();
  const bottom = Math.max(insets.bottom, 8);
  const theme = useTheme();
  const norm = (k: TabKey): TabKey => {
    if (k === 'chat' || k === 'messages') return 'community';
    if (k === 'mystack' || k === 'users' || k === 'servers') return 'accounts';
    if (k === 'plus') return 'create';
    if (k === 'discover' || k === 'pulse') return 'community';
    if (k === 'admin') return 'me';
    if (k === 'profile') return 'me';
    return k;
  };
  const activeNorm = norm(active);
  const showFab = activeNorm !== 'create';

  return (
    <View style={styles.wrap} pointerEvents="box-none">
      <View style={[styles.bar, { paddingBottom: bottom, backgroundColor: theme.isDark ? 'rgba(9,8,13,0.97)' : 'rgba(255,255,255,0.97)', borderTopColor: theme.isDark ? 'rgba(255,255,255,0.08)' : 'rgba(50,40,35,0.1)' }]}>
        {TABS.map((t) => (
          <TabButton
            key={t.key}
            tab={t}
            active={activeNorm === t.key}
            onPress={() => onChange(t.key)}
            badge={t.key === 'community' ? chatUnread : 0}
            theme={theme}
          />
        ))}
      </View>
      {showFab ? (
        <Pressable
          style={[styles.createFab, { bottom: bottom + 72 }]}
          onPress={() => onChange('create')}
          accessibilityRole="button"
          accessibilityLabel="Create"
        >
          <LinearGradient colors={[theme.primary, theme.electric]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={styles.createFabInner}>
            <MaterialCommunityIcons name="plus" size={24} color="#fff" />
          </LinearGradient>
        </Pressable>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { position: 'absolute', left: 0, right: 0, bottom: 0 },
  bar: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    borderTopLeftRadius: 30,
    borderTopRightRadius: 30,
    borderTopWidth: 1,
    paddingTop: 14,
  },
  tab: { flex: 1, alignItems: 'center', justifyContent: 'center', paddingTop: 2, minHeight: 56 },
  tabLabel: { fontFamily: F.m, fontSize: 10.5, lineHeight: 15, marginTop: 4 },
  badge: { position: 'absolute', top: -4, right: -10, minWidth: 16, height: 16, borderRadius: 8, paddingHorizontal: 3, backgroundColor: '#FF765F', alignItems: 'center', justifyContent: 'center' },
  badgeText: { fontFamily: F.b, fontSize: 9, color: '#fff', lineHeight: 12 },
  activeDot: { position: 'absolute', bottom: -7, width: 16, height: 2.5, borderRadius: 2 },
  createFab: { position: 'absolute', right: 20, width: 56, height: 56, borderRadius: 28 },
  createFabInner: { width: 56, height: 56, borderRadius: 28, alignItems: 'center', justifyContent: 'center', borderWidth: 1, borderColor: 'rgba(255,224,184,0.7)' },
});
