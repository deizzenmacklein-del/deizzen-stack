import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from './GlowCard';
import { useTheme, F } from '../theme';

type Tile = { key: string; icon: string; label: string };

function TileCard({ icon, label, height, onPress }: Tile & { height: number; onPress: () => void }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  return (
    <Pressable
      style={styles.tile}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={label}
    >
      {({ pressed }) => (
        <GlowCard radius={16} style={[styles.tileCard, pressed && styles.pressed]} contentStyle={[styles.tileContent, { height }]}>
          <MaterialCommunityIcons name={icon as any} size={28} color="#3FBFFF" />
          <Text style={styles.tileLabel} numberOfLines={2}>
            {label}
          </Text>
        </GlowCard>
      )}
    </Pressable>
  );
}

const PROTOCOLS: Tile[] = [
  { key: 'ssh', icon: 'console', label: 'SSH' },
  { key: 'trojan', icon: 'shield-check', label: 'Trojan' },
  { key: 'vless', icon: 'lightning-bolt', label: 'VLESS' },
  { key: 'vmess', icon: 'lan-connect', label: 'VMess' },
];

export function Protocols({ onPick }: { onPick: (protocol: string) => void }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  return (
    <View style={styles.section}>
      <View style={styles.header}>
        <Text style={styles.title}>Protocols</Text>
        <Pressable
          style={styles.seeAll}
          onPress={() => onPick('')}
          accessibilityRole="button"
          accessibilityLabel="See all protocols"
        >
          <Text style={styles.seeAllText}>Create</Text>
          <MaterialCommunityIcons name="chevron-right" size={16} color={theme.cyan} />
        </Pressable>
      </View>
      <View style={styles.row}>
        {PROTOCOLS.map((p) => (
          <TileCard key={p.key} icon={p.icon} label={p.label} height={76} onPress={() => onPick(p.key)} />
        ))}
      </View>
    </View>
  );
}

export function QuickActions({
  onAction,
  isAdmin,
}: {
  onAction: (key: string) => void;
  isAdmin: boolean;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const actions: Tile[] = [
    { key: 'create', icon: 'plus-circle', label: 'Create Account' },
    { key: 'accounts', icon: 'account-group', label: 'My Accounts' },
    { key: 'chat', icon: 'chat-processing', label: 'Chat' },
    { key: 'servers', icon: 'speedometer', label: 'Servers' },
    isAdmin
      ? { key: 'admin', icon: 'shield-crown', label: 'Admin Panel' }
      : { key: 'profile', icon: 'cog', label: 'Profile' },
  ];
  return (
    <View style={styles.section}>
      <View style={styles.header}>
        <Text style={styles.title}>Quick Actions</Text>
      </View>
      <View style={styles.row}>
        {actions.map((a) => (
          <TileCard key={a.key} icon={a.icon} label={a.label} height={86} onPress={() => onAction(a.key)} />
        ))}
      </View>
    </View>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  section: { marginBottom: 14 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 9,
    paddingHorizontal: 2,
  },
  title: { fontFamily: F.s, fontSize: 17, color: theme.white },
  seeAll: { flexDirection: 'row', alignItems: 'center' },
  seeAllText: { fontFamily: F.m, fontSize: 13.5, color: theme.cyan },
  row: { flexDirection: 'row', gap: 9 },
  tile: { flex: 1 },
  tileCard: { flex: 1 },
  pressed: { opacity: 0.8 },
  tileContent: {
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 4,
  },
  tileLabel: {
    fontFamily: F.m,
    fontSize: 12.5,
    lineHeight: 16,
    color: theme.white,
    textAlign: 'center',
    marginTop: 5,
    maxWidth: 72,
  },
  });
}
