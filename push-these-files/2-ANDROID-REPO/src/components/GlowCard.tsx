import React, { ReactNode } from 'react';
import { StyleProp, ViewStyle } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { useTheme } from '../theme';

type Props = {
  children: ReactNode;
  style?: StyleProp<ViewStyle>;
  contentStyle?: StyleProp<ViewStyle>;
  radius?: number;
};

export function GlowCard({ children, style, contentStyle, radius = 24 }: Props) {
  const theme = useTheme();
  return (
    <LinearGradient
      colors={theme.cardBorder}
      locations={[0, 0.5, 1]}
      start={{ x: 0, y: 0 }}
      end={{ x: 1, y: 1 }}
      style={[{ borderRadius: radius, padding: 1 }, style]}
    >
      <LinearGradient
        colors={theme.cardFill}
        locations={[0, 0.48, 1]}
        start={{ x: 0.12, y: 0 }}
        end={{ x: 0.88, y: 1 }}
        style={[{ borderRadius: radius - 1, flexGrow: 1, overflow: 'hidden' }, contentStyle]}
      >
        {children}
      </LinearGradient>
    </LinearGradient>
  );
}
