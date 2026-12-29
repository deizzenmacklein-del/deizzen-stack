import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from './GlowCard';
import { C, F } from '../theme';

type Tile = { icon: string; label: string };

function TileCard({ icon, label, height }: Tile & { height: number }) {
  return (
    <Pressable style={styles.tile} accessibilityRole="button" accessibilityLabel={label}>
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
  { icon: 'console', label: 'SSH' },
  { icon: 'shield-check', label: 'Trojan' },
  { icon: 'lightning-bolt', label: 'VLESS' },
  { icon: 'lan-connect', label: 'VMess' },
];

const QUICK_ACTIONS: Tile[] = [
  { icon: 'plus-circle', label: 'Create Account' },
  { icon: 'speedometer', label: 'Speed Test' },
  { icon: 'account-group', label: 'Live Users' },
  { icon: 'cog', label: 'Settings' },
];

export function Protocols() {
  return (
    <View style={styles.section}>
      <View style={styles.header}>
        <Text style={styles.title}>Protocols</Text>
        <Pressable style={styles.seeAll} accessibilityRole="button" accessibilityLabel="See all protocols">
          <Text style={styles.seeAllText}>See All</Text>
          <MaterialCommunityIcons name="chevron-right" size={16} color={C.cyan} />
        </Pressable>
      </View>
      <View style={styles.row}>
        {PROTOCOLS.map((p) => (
          <TileCard key={p.label} {...p} height={76} />
        ))}
      </View>
    </View>
  );
}

export function QuickActions() {
  return (
    <View style={styles.section}>
      <View style={styles.header}>
        <Text style={styles.title}>Quick Actions</Text>
      </View>
      <View style={styles.row}>
        {QUICK_ACTIONS.map((a) => (
          <TileCard key={a.label} {...a} height={86} />
        ))}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  section: { marginBottom: 14 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: 9,
    paddingHorizontal: 2,
  },
  title: { fontFamily: F.s, fontSize: 17, color: C.white },
  seeAll: { flexDirection: 'row', alignItems: 'center' },
  seeAllText: { fontFamily: F.m, fontSize: 13.5, color: C.cyan },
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
    color: C.white,
    textAlign: 'center',
    marginTop: 5,
    maxWidth: 72,
  },
});
