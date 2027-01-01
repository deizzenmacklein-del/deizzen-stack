import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from './GlowCard';
import { useTheme, F } from '../theme';

const NA = 'Not available';

function show(n: number | null): string {
  return typeof n === 'number' && Number.isFinite(n) ? String(n) : NA;
}

export function StatRow({ serverCount, onlineUsers }: { serverCount: number | null; onlineUsers: number | null }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const items = [
    { icon: 'server', value: show(serverCount), label: 'Server' },
    { icon: 'account-group', value: show(onlineUsers), label: 'Online Users' },
  ];
  return (
    <View style={styles.row}>
      {items.map((item) => (
        <GlowCard key={item.label} radius={18} style={styles.card} contentStyle={styles.content}>
          <View style={styles.iconWrap}>
            <MaterialCommunityIcons name={item.icon as any} size={38} color="#3FB6FF" />
          </View>
          <View style={styles.textWrap}>
            <Text style={styles.value}>{item.value}</Text>
            <Text style={styles.label}>{item.label}</Text>
          </View>
        </GlowCard>
      ))}
    </View>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  row: { flexDirection: 'row', gap: 10, marginBottom: 12 },
  card: { flex: 1 },
  content: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 13,
    paddingHorizontal: 12,
  },
  iconWrap: { width: 42, alignItems: 'center' },
  textWrap: { marginLeft: 8, flex: 1 },
  value: { fontFamily: F.b, fontSize: 27, lineHeight: 32, color: theme.white },
  label: { fontFamily: F.r, fontSize: 13, lineHeight: 18, color: theme.textDim },
  });
}
