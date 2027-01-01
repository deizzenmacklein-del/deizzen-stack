import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import Svg, { Circle, Defs, RadialGradient, Stop } from 'react-native-svg';
import { GlowCard } from './GlowCard';
import { Avatar } from './Avatar';
import { useTheme, F } from '../theme';
import type { MeData } from '../auth/types';

const NA = 'Not available';

function CardEarth() {
  const theme = useTheme();
  const styles = makeStyles(theme);
  return (
    <View style={styles.earth} pointerEvents="none">
      <Svg width="100%" height="100%" viewBox="0 0 358 124" preserveAspectRatio="xMaxYMin slice">
        <Defs>
          <RadialGradient id="cardEarthFill" cx="410" cy="-160" r="235" gradientUnits="userSpaceOnUse">
            <Stop offset="0" stopColor="#120A18" />
            <Stop offset="0.6" stopColor="#2A1230" />
            <Stop offset="0.86" stopColor="#7C2A18" />
            <Stop offset="0.96" stopColor="#FF765F" />
            <Stop offset="1" stopColor="#FFE0B8" />
          </RadialGradient>
        </Defs>
        <Circle cx="410" cy="-160" r="235" fill="url(#cardEarthFill)" opacity={0.82} />
        <Circle cx="410" cy="-160" r="235" stroke="#FF765F" strokeOpacity={0.28} strokeWidth={14} fill="none" />
        <Circle cx="410" cy="-160" r="235" stroke="#FFE0B8" strokeOpacity={0.8} strokeWidth={1.6} fill="none" />
      </Svg>
    </View>
  );
}

type Props = {
  me: MeData | null;
  photoUri: string | null;
  onPickPhoto: () => void;
  onOpenProfile: () => void;
};

export function ProfileCard({ me, photoUri, onPickPhoto, onOpenProfile }: Props) {
  const theme = useTheme();
  const styles = makeStyles(theme);

  const premium = me ? me.tier === 'premium' || me.tier === 'owner' : false;
  const name = me ? me.first_name || me.username || NA : NA;
  const tierText = me ? (premium ? 'Premium' : 'Free') : NA;
  const days = me ? String(me.days_left) : NA;

  return (
    <Pressable onPress={onOpenProfile} accessibilityRole="button" accessibilityLabel="Open profile">
      <GlowCard radius={22} style={styles.card} contentStyle={styles.content}>
        <CardEarth />
        <View style={styles.avatarOuter}>
          <View style={styles.avatarInner}>
            <Avatar size={72} uri={photoUri} />
          </View>
          <Pressable
            onPress={onPickPhoto}
            hitSlop={6}
            style={styles.camBadge}
            accessibilityRole="button"
            accessibilityLabel="Choose profile photo"
          >
            <MaterialCommunityIcons name="camera" size={14} color={theme.white} />
          </Pressable>
        </View>

        <View style={styles.info}>
          <View style={styles.nameRow}>
            <Text style={styles.name} numberOfLines={1}>
              {name}
            </Text>
            <MaterialCommunityIcons name="check-decagram" size={17} color={theme.coral} style={styles.verified} />
          </View>

          <LinearGradient
            colors={[theme.primary, theme.electric]}
            start={{ x: 0, y: 0 }}
            end={{ x: 1, y: 1 }}
            style={styles.premium}
          >
            <MaterialCommunityIcons name="crown" size={13} color={theme.gold} />
            <Text style={styles.premiumText}>{tierText}</Text>
          </LinearGradient>

          <View style={styles.daysRow}>
            <MaterialCommunityIcons name="calendar-month-outline" size={16} color={theme.amber} />
            <Text style={styles.days}>
              Days Left: <Text style={styles.daysBold}>{days}</Text>
            </Text>
          </View>

          {me && !me.linked && me.status === 'pending' ? (
            <Text style={styles.pending}>Waiting for approval</Text>
          ) : null}
        </View>

        <MaterialCommunityIcons name="chevron-right" size={28} color={theme.textDim} />
      </GlowCard>
    </Pressable>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  card: { marginBottom: 12 },
  content: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 14,
    paddingLeft: 14,
    paddingRight: 10,
  },
  earth: { position: 'absolute', top: 0, right: 0, width: '100%', height: 124 },
  avatarOuter: {
    width: 88,
    height: 88,
    borderRadius: 44,
    borderWidth: 2,
    borderColor: theme.coral,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(255,118,95,0.28)',
    shadowColor: theme.primary,
    shadowOpacity: 0.8,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 0 },
    elevation: 8,
  },
  avatarInner: {
    width: 78,
    height: 78,
    borderRadius: 39,
    borderWidth: 1.5,
    borderColor: theme.primary,
    alignItems: 'center',
    justifyContent: 'center',
    overflow: 'hidden',
  },
  camBadge: {
    position: 'absolute',
    right: -2,
    bottom: -2,
    width: 28,
    height: 28,
    borderRadius: 14,
    backgroundColor: theme.bgElevated,
    borderWidth: 1.6,
    borderColor: theme.coral,
    alignItems: 'center',
    justifyContent: 'center',
  },
  info: { flex: 1, marginLeft: 12 },
  nameRow: { flexDirection: 'row', alignItems: 'center' },
  name: { fontFamily: F.s, fontSize: 20, lineHeight: 27, color: theme.white, flexShrink: 1 },
  verified: { marginLeft: 5 },
  premium: {
    alignSelf: 'flex-start',
    flexDirection: 'row',
    alignItems: 'center',
    borderRadius: 11,
    paddingLeft: 9,
    paddingRight: 11,
    height: 23,
    marginTop: 3,
  },
  premiumText: { fontFamily: F.s, fontSize: 12, color: theme.white, marginLeft: 5 },
  daysRow: { flexDirection: 'row', alignItems: 'center', marginTop: 8 },
  days: { fontFamily: F.r, fontSize: 14, color: theme.text, marginLeft: 7 },
  daysBold: { fontFamily: F.s, color: theme.white },
  pending: { fontFamily: F.m, fontSize: 11.5, color: theme.gold, marginTop: 3 },
  });
}
