import React, { useEffect, useMemo, useRef } from 'react';
import { Animated, Easing, StyleSheet, View, useWindowDimensions } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { useTheme } from '../theme';

// The DEIZZEN "Ember" background: deep plum-black with five slow-drifting
// light fields (coral, magenta, violet, amber, lime). Pure transforms, no
// bitmaps, negligible battery: five animated layers at most.
type Blob = { hue: readonly [string, string]; size: number; fx: number; fy: number; drift: { x: number; y: number }; dur: number };

const BLOBS: Blob[] = [
  { hue: ['#FF6B5E', '#B22D4A'], size: 1.15, fx: 0.16, fy: 0.12, drift: { x: 0.10, y: 0.06 }, dur: 17000 },
  { hue: ['#F0399C', '#7C1D6E'], size: 0.95, fx: 0.86, fy: 0.22, drift: { x: -0.09, y: 0.07 }, dur: 21000 },
  { hue: ['#8B5CF6', '#3B1D74'], size: 1.2, fx: 0.78, fy: 0.78, drift: { x: -0.08, y: -0.08 }, dur: 19000 },
  { hue: ['#FFB13D', '#8A4D12'], size: 0.7, fx: 0.24, fy: 0.7, drift: { x: 0.07, y: -0.09 }, dur: 15000 },
  { hue: ['#9BE83A', '#3F6E14'], size: 0.55, fx: 0.5, fy: 0.45, drift: { x: 0.06, y: 0.08 }, dur: 23000 },
];

function DriftLight({ blob, W, H }: { blob: Blob; W: number; H: number }) {
  const t = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(t, { toValue: 1, duration: blob.dur, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
      Animated.timing(t, { toValue: 0, duration: blob.dur, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
    ]));
    loop.start();
    return () => loop.stop();
  }, [t, blob.dur]);

  const base = blob.size * Math.max(W, H);
  const tx = t.interpolate({ inputRange: [0, 1], outputRange: [0, blob.drift.x * W] });
  const ty = t.interpolate({ inputRange: [0, 1], outputRange: [0, blob.drift.y * H] });
  const cx = blob.fx * W + base / 2;
  const cy = blob.fy * H + base / 2;

  return (
    <Animated.View
      pointerEvents="none"
      style={{
        position: 'absolute',
        left: cx - base / 2,
        top: cy - base / 2,
        width: base,
        height: base,
        borderRadius: base / 2,
        transform: [{ translateX: tx }, { translateY: ty }],
        opacity: 0.55,
      }}
    >
      <LinearGradient
        colors={[blob.hue[0], blob.hue[1], 'transparent'] as any}
        locations={[0, 0.55, 1]}
        start={{ x: 0.4, y: 0.35 }}
        end={{ x: 0.7, y: 0.75 }}
        style={{ flex: 1, borderRadius: base / 2, opacity: 0.34 }}
      />
    </Animated.View>
  );
}

export function Background() {
  const theme = useTheme();
  const { width: W, height: H } = useWindowDimensions();
  const blobs = useMemo(() => BLOBS, []);

  if (!theme.isDark) {
    return (
      <View style={StyleSheet.absoluteFill} pointerEvents="none">
        <LinearGradient colors={['#FBF3F6', '#F6E3EE', '#EFD9E8']} locations={[0, 0.55, 1]} style={StyleSheet.absoluteFill} />
        {blobs.map((b, i) => (
          <DriftLight key={i} blob={b} W={W} H={H} />
        ))}
      </View>
    );
  }

  return (
    <View style={StyleSheet.absoluteFill} pointerEvents="none">
      <LinearGradient
        colors={['#0C0511', '#150A1C', '#1B0D24', '#0E0614']}
        locations={[0, 0.38, 0.74, 1]}
        style={StyleSheet.absoluteFill}
      />
      {blobs.map((b, i) => (
        <DriftLight key={i} blob={b} W={W} H={H} />
      ))}
      {/* vignette keeps text readable over the lights */}
      <LinearGradient
        colors={['rgba(8,3,12,0.25)', 'rgba(8,3,12,0.0)', 'rgba(8,3,12,0.55)']}
        locations={[0, 0.4, 1]}
        style={StyleSheet.absoluteFill}
      />
    </View>
  );
}
