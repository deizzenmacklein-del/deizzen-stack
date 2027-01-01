import React, { useEffect, useRef } from 'react';
import { Animated, Easing, StyleSheet, View, useWindowDimensions } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { useTheme } from '../theme';

type Glow = { color: string; size: number; left: number; top: number; driftX: number; driftY: number; duration: number };

const GLOWS: Glow[] = [
  { color: '#FF765F', size: 0.78, left: -0.3, top: -0.15, driftX: 0.08, driftY: 0.04, duration: 18000 },
  { color: '#FFB36F', size: 0.5, left: 0.78, top: 0.46, driftX: -0.06, driftY: 0.08, duration: 22000 },
];

function AmbientGlow({ glow, width, height }: { glow: Glow; width: number; height: number }) {
  const progress = useRef(new Animated.Value(0)).current;
  const size = glow.size * Math.max(width, height);
  useEffect(() => {
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(progress, { toValue: 1, duration: glow.duration, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
      Animated.timing(progress, { toValue: 0, duration: glow.duration, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
    ]));
    loop.start();
    return () => loop.stop();
  }, [glow.duration, progress]);

  return (
    <Animated.View
      pointerEvents="none"
      style={{
        position: 'absolute',
        left: glow.left * width,
        top: glow.top * height,
        width: size,
        height: size,
        borderRadius: size / 2,
        opacity: 0.22,
        transform: [
          { translateX: progress.interpolate({ inputRange: [0, 1], outputRange: [0, glow.driftX * width] }) },
          { translateY: progress.interpolate({ inputRange: [0, 1], outputRange: [0, glow.driftY * height] }) },
        ],
      }}
    >
      <LinearGradient
        colors={[glow.color, 'rgba(255,118,95,0)']}
        start={{ x: 0.35, y: 0.25 }}
        end={{ x: 0.8, y: 0.78 }}
        style={styles.glow}
      />
    </Animated.View>
  );
}

export function Background() {
  const theme = useTheme();
  const { width, height } = useWindowDimensions();
  return (
    <View style={StyleSheet.absoluteFill} pointerEvents="none">
      <LinearGradient
        colors={theme.isDark ? ['#08070B', '#0D0B11', '#110E14', '#09080D'] : ['#F7F4F1', '#F1ECE8', '#FAF8F6']}
        locations={[0, 0.38, 0.72, 1]}
        style={StyleSheet.absoluteFill}
      />
      {theme.isDark ? GLOWS.map((glow, index) => <AmbientGlow key={index} glow={glow} width={width} height={height} />) : null}
      <LinearGradient
        colors={theme.isDark ? ['rgba(8,7,11,0.18)', 'rgba(8,7,11,0)', 'rgba(8,7,11,0.52)'] : ['rgba(255,255,255,0.18)', 'rgba(255,255,255,0)', 'rgba(255,255,255,0.18)']}
        locations={[0, 0.48, 1]}
        style={StyleSheet.absoluteFill}
      />
    </View>
  );
}

const styles = StyleSheet.create({ glow: { flex: 1, borderRadius: 999 } });
