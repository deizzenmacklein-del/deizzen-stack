import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from '../components/GlowCard';
import { C, F } from '../theme';

type Props = {
  title: string;
  icon: string;
  topInset: number;
};

export function ComingSoonScreen({ title, icon, topInset }: Props) {
  return (
    <View style={[styles.screen, { paddingTop: topInset + 6 }]}>
      <Text style={styles.title}>{title}</Text>
      <View style={styles.center}>
        <GlowCard radius={26} style={styles.card} contentStyle={styles.cardContent}>
          <View style={styles.iconRing}>
            <MaterialCommunityIcons name={icon as any} size={38} color="#4FC0FF" />
          </View>
          <Text style={styles.comingSoon}>Coming soon</Text>
          <Text style={styles.sub}>
            {title} will arrive in a later stage. This screen uses sample data only.
          </Text>
        </GlowCard>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, paddingHorizontal: 16, paddingBottom: 100 },
  title: { fontFamily: F.s, fontSize: 22, color: C.white, marginTop: 8 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  card: { width: '100%' },
  cardContent: { alignItems: 'center', paddingVertical: 30, paddingHorizontal: 22 },
  iconRing: {
    width: 80,
    height: 80,
    borderRadius: 40,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(31,107,255,0.22)',
    borderWidth: 1.4,
    borderColor: 'rgba(110,190,255,0.55)',
    marginBottom: 16,
  },
  comingSoon: { fontFamily: F.s, fontSize: 20, color: C.white },
  sub: {
    fontFamily: F.r,
    fontSize: 13.5,
    lineHeight: 20,
    color: C.textDim,
    textAlign: 'center',
    marginTop: 6,
  },
});
