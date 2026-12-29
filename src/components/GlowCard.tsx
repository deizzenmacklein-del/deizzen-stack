import React, { ReactNode } from 'react';
import { StyleProp, StyleSheet, ViewStyle } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { C } from '../theme';

type Props = {
  children: ReactNode;
  style?: StyleProp<ViewStyle>;
  contentStyle?: StyleProp<ViewStyle>;
  radius?: number;
  fill?: readonly [string, string, string];
  border?: readonly [string, string, string];
};

/** Glass panel with a bright gradient rim and a deep blue gradient fill. */
export function GlowCard({
  children,
  style,
  contentStyle,
  radius = 20,
  fill = C.cardFill,
  border = C.cardBorder,
}: Props) {
  return (
    <LinearGradient
      colors={border}
      locations={[0, 0.55, 1]}
      start={{ x: 0.1, y: 0 }}
      end={{ x: 0.9, y: 1 }}
      style={[{ borderRadius: radius, padding: 1.2 }, style]}
    >
      <LinearGradient
        colors={fill}
        locations={[0, 0.45, 1]}
        start={{ x: 0.15, y: 0 }}
        end={{ x: 0.85, y: 1 }}
        style={[{ borderRadius: radius - 1.2, flex: 1, overflow: 'hidden' }, contentStyle]}
      >
        {children}
      </LinearGradient>
    </LinearGradient>
  );
}

export const cardShadow = StyleSheet.create({
  glowBlue: {
    shadowColor: '#2A7BFF',
    shadowOpacity: 0.55,
    shadowRadius: 14,
    shadowOffset: { width: 0, height: 6 },
    elevation: 10,
  },
}).glowBlue;
