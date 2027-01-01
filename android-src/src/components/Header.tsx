import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { CloudStackLogo } from './Logo';
import { useTheme, F } from '../theme';

export function Header({ unread, onBell }: { unread: number | null; onBell?: () => void }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const showBadge = typeof unread === 'number' && unread > 0;
  return (
    <View style={styles.row}>
      <View style={styles.brand}>
        <CloudStackLogo width={70} height={47} />
        <View style={styles.titleWrap}>
          <Text style={styles.deizzen}>DEIZZEN</Text>
          <Text style={styles.stack}>STACK</Text>
        </View>
      </View>
      <Pressable
        onPress={onBell}
        style={styles.bellWrap}
        accessibilityRole="button"
        accessibilityLabel="Notifications"
      >
        <MaterialCommunityIcons name="bell-outline" size={29} color="#7FB6FF" />
        {showBadge ? (
          <View style={styles.badge}>
            <Text style={styles.badgeText}>{unread > 99 ? '99+' : unread}</Text>
          </View>
        ) : null}
      </Pressable>
    </View>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingTop: 6,
    paddingBottom: 12,
  },
  brand: { flexDirection: 'row', alignItems: 'center' },
  titleWrap: { marginLeft: 7 },
  deizzen: {
    fontFamily: F.b,
    fontSize: 26,
    lineHeight: 29,
    letterSpacing: 0.4,
    color: theme.white,
  },
  stack: {
    fontFamily: F.b,
    fontSize: 26,
    lineHeight: 29,
    letterSpacing: 1.2,
    color: theme.cyan,
  },
  bellWrap: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center' },
  badge: {
    position: 'absolute',
    top: -1,
    right: -1,
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    backgroundColor: theme.red,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 4,
  },
  badgeText: { fontFamily: F.b, fontSize: 11, lineHeight: 14, color: theme.white },
  });
}
