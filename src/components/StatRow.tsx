import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from './GlowCard';
import { C, F } from '../theme';

type Item = { icon: string; value: string; label: string };

const ITEMS: Item[] = [
  { icon: 'server', value: '1', label: 'Server' },
  { icon: 'account-group', value: '248', label: 'Online Users' },
];

export function StatRow() {
  return (
    <View style={styles.row}>
      {ITEMS.map((item) => (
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

const styles = StyleSheet.create({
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
  value: { fontFamily: F.b, fontSize: 25, lineHeight: 30, color: C.white },
  label: { fontFamily: F.r, fontSize: 13, lineHeight: 18, color: C.textDim },
});
