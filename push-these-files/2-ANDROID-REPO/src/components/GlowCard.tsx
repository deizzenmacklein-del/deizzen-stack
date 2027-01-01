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

/** Glass panel with a bright gradient rim and a deep blue gradient fill. */
export function GlowCard({ children, style, contentStyle, radius = 20 }: Props) {
  const theme = useTheme();
  return (
    <LinearGradient
      colors={theme.cardBorder}
      locations={[0, 0.55, 1]}
      start={{ x: 0.1, y: 0 }}
      end={{ x: 0.9, y: 1 }}
      style={[{ borderRadius: radius, padding: 1.2 }, style]}
    >
      <LinearGradient
        colors={theme.cardFill}
        locations={[0, 0.45, 1]}
        start={{ x: 0.15, y: 0 }}
        end={{ x: 0.85, y: 1 }}
        style={[{ borderRadius: radius - 1.2, flexGrow: 1, overflow: 'hidden' }, contentStyle]}
      >
        {children}
      </LinearGradient>
    </LinearGradient>
  );
}
