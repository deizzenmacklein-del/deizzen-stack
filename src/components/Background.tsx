import React, { useMemo } from 'react';
import { StyleSheet, View, useWindowDimensions } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import Svg, {
  Circle,
  Defs,
  LinearGradient as SvgLinearGradient,
  RadialGradient,
  Stop,
} from 'react-native-svg';

const STARS: [number, number, number][] = [
  [0.05, 0.09, 1.3],
  [0.13, 0.2, 0.9],
  [0.04, 0.31, 1.1],
  [0.1, 0.44, 0.8],
  [0.03, 0.55, 1.2],
  [0.08, 0.66, 0.9],
  [0.17, 0.72, 1.0],
  [0.05, 0.8, 0.8],
  [0.93, 0.36, 1.1],
  [0.97, 0.47, 0.9],
  [0.9, 0.56, 1.2],
  [0.96, 0.66, 0.8],
  [0.86, 0.74, 0.9],
  [0.24, 0.06, 0.8],
  [0.42, 0.035, 1.0],
];

/**
 * Full-screen space background: deep navy gradient, top-right planet with a
 * glowing limb, bottom horizon glow and a few stars. Pure vector, no bitmaps.
 */
export function Background() {
  const { width: W, height: H } = useWindowDimensions();

  const g = useMemo(() => {
    const pCx = W * 1.44;
    const pCy = -W * 0.085;
    const pR = W * 0.89;

    const bCx = W * 0.5;
    const bR = W * 0.95;
    const bCy = H + bR - 66;

    const gCx = W * 0.02;
    const gCy = H * 0.62;
    const gR = W * 0.95;

    return { pCx, pCy, pR, bCx, bR, bCy, gCx, gCy, gR };
  }, [W, H]);

  return (
    <View style={StyleSheet.absoluteFill} pointerEvents="none">
      <LinearGradient
        colors={['#02060F', '#030C20', '#05173C', '#03102B']}
        locations={[0, 0.3, 0.72, 1]}
        style={StyleSheet.absoluteFill}
      />
      <Svg width={W} height={H} style={StyleSheet.absoluteFill}>
        <Defs>
          <RadialGradient
            id="planetFill"
            cx={g.pCx}
            cy={g.pCy}
            r={g.pR}
            gradientUnits="userSpaceOnUse"
          >
            <Stop offset="0" stopColor="#030A1C" />
            <Stop offset="0.55" stopColor="#061533" />
            <Stop offset="0.82" stopColor="#0B2560" />
            <Stop offset="0.935" stopColor="#1848AC" />
            <Stop offset="0.98" stopColor="#3A8BFF" />
            <Stop offset="1" stopColor="#9BE2FF" />
          </RadialGradient>
          <RadialGradient
            id="planetHalo"
            cx={g.pCx}
            cy={g.pCy}
            r={g.pR * 1.22}
            gradientUnits="userSpaceOnUse"
          >
            <Stop offset="0.78" stopColor="#1F6BFF" stopOpacity="0" />
            <Stop offset="0.86" stopColor="#2F8BFF" stopOpacity="0.2" />
            <Stop offset="1" stopColor="#1F6BFF" stopOpacity="0" />
          </RadialGradient>
          <RadialGradient
            id="leftGlow"
            cx={g.gCx}
            cy={g.gCy}
            r={g.gR}
            gradientUnits="userSpaceOnUse"
          >
            <Stop offset="0" stopColor="#2A7BFF" stopOpacity="0.38" />
            <Stop offset="0.55" stopColor="#1445B8" stopOpacity="0.14" />
            <Stop offset="1" stopColor="#0A1E52" stopOpacity="0" />
          </RadialGradient>
          <SvgLinearGradient
            id="horizonFill"
            x1="0"
            y1={g.bCy - g.bR}
            x2="0"
            y2={H}
            gradientUnits="userSpaceOnUse"
          >
            <Stop offset="0" stopColor="#3E9BFF" stopOpacity="0.95" />
            <Stop offset="0.18" stopColor="#1B5AD8" stopOpacity="0.9" />
            <Stop offset="0.6" stopColor="#0B2A6C" stopOpacity="0.95" />
            <Stop offset="1" stopColor="#061536" />
          </SvgLinearGradient>
          <SvgLinearGradient
            id="horizonRim"
            x1={W * 0.05}
            y1={H - 80}
            x2={W * 0.95}
            y2={H - 80}
            gradientUnits="userSpaceOnUse"
          >
            <Stop offset="0" stopColor="#2C7BFF" stopOpacity="0.35" />
            <Stop offset="0.5" stopColor="#B4EBFF" stopOpacity="1" />
            <Stop offset="1" stopColor="#2C7BFF" stopOpacity="0.35" />
          </SvgLinearGradient>
        </Defs>

        {/* soft blue light on the left */}
        <Circle cx={g.gCx} cy={g.gCy} r={g.gR} fill="url(#leftGlow)" />

        {/* top-right planet halo, fill and glowing limb */}
        <Circle cx={g.pCx} cy={g.pCy} r={g.pR * 1.22} fill="url(#planetHalo)" />
        <Circle cx={g.pCx} cy={g.pCy} r={g.pR + 14} stroke="#3E97FF" strokeOpacity={0.1} strokeWidth={28} fill="none" />
        <Circle cx={g.pCx} cy={g.pCy} r={g.pR} fill="url(#planetFill)" />
        <Circle cx={g.pCx} cy={g.pCy} r={g.pR} stroke="#4FA8FF" strokeOpacity={0.35} strokeWidth={10} fill="none" />
        <Circle cx={g.pCx} cy={g.pCy} r={g.pR} stroke="#BDEBFF" strokeOpacity={0.9} strokeWidth={2.4} fill="none" />

        {/* bottom horizon */}
        <Circle cx={g.bCx} cy={g.bCy} r={g.bR + 34} stroke="#2A7BFF" strokeOpacity={0.12} strokeWidth={70} fill="none" />
        <Circle cx={g.bCx} cy={g.bCy} r={g.bR} fill="url(#horizonFill)" />
        <Circle cx={g.bCx} cy={g.bCy} r={g.bR} stroke="url(#horizonRim)" strokeWidth={2.6} fill="none" />
        <Circle cx={g.bCx} cy={g.bCy} r={g.bR + 7} stroke="#4FA8FF" strokeOpacity={0.22} strokeWidth={14} fill="none" />

        {/* stars */}
        {STARS.map(([fx, fy, r], i) => (
          <Circle
            key={i}
            cx={fx * W}
            cy={fy * H}
            r={r}
            fill="#CFE6FF"
            opacity={0.45 + ((i * 37) % 40) / 100}
          />
        ))}
      </Svg>
    </View>
  );
}
