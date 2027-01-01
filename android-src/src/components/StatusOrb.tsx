import React, { useEffect, useRef } from 'react';
import { Animated, Easing, StyleSheet, Text, View } from 'react-native';import { LinearGradient } from 'expo-linear-gradient';
import { AURORA, F, useTheme } from '../theme';

const AF = { position: 'absolute', left: 0, top: 0, right: 0, bottom: 0 } as const;

// The signature living status orb. It breathes slowly and its rim slowly
// orbits through the five brand hues. The fill colour reflects server state:
// green = healthy, amber = degraded, red = down, grey = unknown/offline.
export function StatusOrb({
  size = 84,
  state = 'healthy',
  label,
  value,
  onPress,
}: {
  size?: number;
  state?: 'healthy' | 'degraded' | 'down' | 'unknown';
  label?: string;
  value?: string;
  onPress?: () => void;
}) {
  const theme = useTheme();
  const breath = useRef(new Animated.Value(0)).current;
  const spin = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    const b = Animated.loop(
      Animated.sequence([
        Animated.timing(breath, { toValue: 1, duration: 2600, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
        Animated.timing(breath, { toValue: 0, duration: 2600, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
      ]),
    );
    const s = Animated.loop(Animated.timing(spin, { toValue: 1, duration: 9000, easing: Easing.linear, useNativeDriver: true }));
    b.start();
    s.start();
    return () => { b.stop(); s.stop(); };
  }, [breath, spin]);

  const scale = breath.interpolate({ inputRange: [0, 1], outputRange: [0.965, 1.035] });
  const halo = breath.interpolate({ inputRange: [0, 1], outputRange: [0.35, 0.6] });
  const rotate = spin.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '360deg'] });

  const core =
    state === 'healthy' ? ['#3DDC7B', '#116B3D'] as const
    : state === 'degraded' ? [theme.amber, '#8A4D12'] as const
    : state === 'down' ? [theme.red, '#7A1420'] as const
    : ['#5C4460', '#2A1A32'] as const;

  const orb = (
    <View style={{ width: size, height: size, alignItems: 'center', justifyContent: 'center' }}>
      {/* halo */}
      <Animated.View
        pointerEvents="none"
        style={[AF, { borderRadius: size / 2, opacity: halo, backgroundColor: core[0] }]}
      />
      {/* orbiting aurora rim */}
      <Animated.View
        pointerEvents="none"
        style={[AF, { borderRadius: size / 2, overflow: 'hidden', transform: [{ rotate }] }]}
      >
        <LinearGradient colors={[...AURORA] as any} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={StyleSheet.absoluteFill} />
      </Animated.View>
      {/* core */}
      <Animated.View style={{ transform: [{ scale }] }}>
        <LinearGradient
          colors={[core[0], core[1]] as any}
          start={{ x: 0.3, y: 0.2 }}
          end={{ x: 0.75, y: 0.85 }}
          style={{ width: size * 0.72, height: size * 0.72, borderRadius: (size * 0.72) / 2, alignItems: 'center', justifyContent: 'center' }}
        >
          {value ? <Text style={[styles.value, { fontSize: Math.max(13, size * 0.2) }]}>{value}</Text> : null}
        </LinearGradient>
      </Animated.View>
    </View>
  );

  if (!label) return orb;
  return (
    <View style={{ alignItems: 'center' }}>
      {orb}
      <Text style={[styles.label, { color: theme.textDim }]} accessibilityLiveRegion="polite">{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  value: { fontFamily: F.b, color: '#FFFFFF', textShadowColor: 'rgba(0,0,0,0.35)', textShadowRadius: 4, textShadowOffset: { width: 0, height: 1 } },
  label: { fontFamily: F.m, fontSize: 11, marginTop: 6, textAlign: 'center' },
});
