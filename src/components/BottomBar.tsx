import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { C, F } from '../theme';

export type TabKey = 'home' | 'users' | 'servers' | 'plus' | 'profile';

type Tab = { key: TabKey; label: string; icon: string };

const LEFT: Tab[] = [
  { key: 'home', label: 'Home', icon: 'home' },
  { key: 'users', label: 'Users', icon: 'account-group' },
];

const RIGHT: Tab[] = [
  { key: 'servers', label: 'Servers', icon: 'server' },
  { key: 'profile', label: 'Profile', icon: 'account' },
];

type Props = { active: TabKey; onChange: (key: TabKey) => void };

function TabButton({ tab, active, onPress }: { tab: Tab; active: boolean; onPress: () => void }) {
  const color = active ? '#3FB6FF' : '#9FB4D8';
  return (
    <Pressable style={styles.tab} onPress={onPress} accessibilityRole="tab" accessibilityState={{ selected: active }}>
      <MaterialCommunityIcons name={tab.icon as any} size={25} color={color} />
      <Text style={[styles.tabLabel, { color: active ? C.white : '#B7C6E4' }]}>{tab.label}</Text>
      {active && <View style={styles.activeDot} />}
    </Pressable>
  );
}

export function BottomBar({ active, onChange }: Props) {
  const insets = useSafeAreaInsets();
  const bottom = Math.max(insets.bottom, 8);

  return (
    <View style={styles.wrap} pointerEvents="box-none">
      <View style={[styles.bar, { paddingBottom: bottom }]}>
        <View style={styles.side}>
          {LEFT.map((t) => (
            <TabButton key={t.key} tab={t} active={active === t.key} onPress={() => onChange(t.key)} />
          ))}
        </View>

        <View style={styles.plusSlot}>
          <Pressable
            onPress={() => onChange('plus')}
            accessibilityRole="button"
            accessibilityLabel="Quick add"
            style={styles.plusPress}
          >
            <View style={styles.plusGlow} />
            <LinearGradient
              colors={['#4FB4FF', '#1F6BFF', '#0F3FD8']}
              start={{ x: 0.1, y: 0 }}
              end={{ x: 0.9, y: 1 }}
              style={styles.plusBtn}
            >
              <MaterialCommunityIcons name="plus" size={32} color={C.white} />
            </LinearGradient>
          </Pressable>
        </View>

        <View style={styles.side}>
          {RIGHT.map((t) => (
            <TabButton key={t.key} tab={t} active={active === t.key} onPress={() => onChange(t.key)} />
          ))}
        </View>
      </View>
    </View>
  );
}

const BAR_HEIGHT = 64;

const styles = StyleSheet.create({
  wrap: { position: 'absolute', left: 0, right: 0, bottom: 0 },
  bar: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    backgroundColor: 'rgba(4,11,30,0.94)',
    borderTopLeftRadius: 26,
    borderTopRightRadius: 26,
    borderTopWidth: 1,
    borderColor: 'rgba(74,150,255,0.35)',
    paddingTop: 9,
  },
  side: { flex: 1, flexDirection: 'row' },
  tab: { flex: 1, alignItems: 'center', justifyContent: 'center', paddingTop: 2 },
  tabLabel: { fontFamily: F.m, fontSize: 11.5, lineHeight: 16, marginTop: 2 },
  activeDot: {
    position: 'absolute',
    bottom: -7,
    width: 18,
    height: 2.5,
    borderRadius: 2,
    backgroundColor: '#3FB6FF',
  },
  plusSlot: { width: 76, alignItems: 'center', height: BAR_HEIGHT },
  plusPress: {
    position: 'absolute',
    top: -20,
    width: 74,
    height: 74,
    alignItems: 'center',
    justifyContent: 'center',
  },
  plusGlow: {
    position: 'absolute',
    width: 74,
    height: 74,
    borderRadius: 37,
    backgroundColor: 'rgba(47,130,255,0.28)',
    borderWidth: 1,
    borderColor: 'rgba(110,190,255,0.35)',
  },
  plusBtn: {
    width: 58,
    height: 58,
    borderRadius: 29,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1.6,
    borderColor: '#A9E1FF',
  },
});
