import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { CloudStackLogo } from './Logo';
import { C, F } from '../theme';

export function Header() {
  return (
    <View style={styles.row}>
      <View style={styles.brand}>
        <CloudStackLogo width={70} height={47} />
        <View style={styles.titleWrap}>
          <Text style={styles.deizzen}>DEIZZEN</Text>
          <Text style={styles.stack}>STACK</Text>
        </View>
      </View>
      <View style={styles.bellWrap}>
        <MaterialCommunityIcons name="bell-outline" size={29} color="#7FB6FF" />
        <View style={styles.badge}>
          <Text style={styles.badgeText}>3</Text>
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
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
    color: C.white,
  },
  stack: {
    fontFamily: F.b,
    fontSize: 26,
    lineHeight: 29,
    letterSpacing: 1.2,
    color: C.cyan,
  },
  bellWrap: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center' },
  badge: {
    position: 'absolute',
    top: -1,
    right: -1,
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    backgroundColor: C.red,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 4,
  },
  badgeText: { fontFamily: F.b, fontSize: 11, lineHeight: 14, color: C.white },
});
