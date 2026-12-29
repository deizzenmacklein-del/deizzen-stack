import React, { ReactNode } from 'react';
import { StyleProp, ViewStyle } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { C } from '../theme';

type Props = {
  children: ReactNode;
  style?: StyleProp<ViewStyle>;
  contentStyle?: StyleProp<ViewStyle>;
  radius?: number;
};

/** Glass panel with a bright gradient rim and a deep blue gradient fill. */
export function GlowCard({ children, style, contentStyle, radius = 20 }: Props) {
  return (
    <LinearGradient
      colors={C.cardBorder}
      locations={[0, 0.55, 1]}
      start={{ x: 0.1, y: 0 }}
      end={{ x: 0.9, y: 1 }}
      style={[{ borderRadius: radius, padding: 1.2 }, style]}
    >
      <LinearGradient
        colors={C.cardFill}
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
