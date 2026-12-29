import React from 'react';
import { View } from 'react-native';
import Svg, { Circle, ClipPath, Defs, Ellipse, G, LinearGradient, Path, Rect, Stop } from 'react-native-svg';

/** Brand mark: a cloud outline with a three-bay server stack inside. */
export function CloudStackLogo({ width = 68, height = 46 }: { width?: number; height?: number }) {
  return (
    <Svg width={width} height={height} viewBox="0 0 72 48">
      <Defs>
        <LinearGradient id="cloudStroke" x1="0" y1="0" x2="1" y2="1">
          <Stop offset="0" stopColor="#8FE9FF" />
          <Stop offset="0.5" stopColor="#33B5FF" />
          <Stop offset="1" stopColor="#1B63F0" />
        </LinearGradient>
        <LinearGradient id="serverFill" x1="0" y1="0" x2="1" y2="0">
          <Stop offset="0" stopColor="#7FE6FF" />
          <Stop offset="1" stopColor="#2A8CFF" />
        </LinearGradient>
      </Defs>
      <Path
        d="M21 43 H53 A11.5 11.5 0 0 0 55.6 20.3 A15.5 15.5 0 0 0 26.4 14.4 A12.6 12.6 0 0 0 21 43 Z"
        fill="rgba(20,70,170,0.35)"
        stroke="url(#cloudStroke)"
        strokeWidth={3}
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      <Rect x={27} y={22} width={18} height={5} rx={2.2} fill="url(#serverFill)" />
      <Rect x={27} y={29} width={18} height={5} rx={2.2} fill="url(#serverFill)" />
      <Rect x={27} y={36} width={18} height={5} rx={2.2} fill="url(#serverFill)" />
      <Circle cx={42} cy={24.5} r={0.9} fill="#062250" />
      <Circle cx={42} cy={31.5} r={0.9} fill="#062250" />
      <Circle cx={42} cy={38.5} r={0.9} fill="#062250" />
    </Svg>
  );
}

/** Sample avatar portrait drawn in vector so the APK stays small. */
export function AvatarPortrait({ size = 84 }: { size?: number }) {
  return (
    <View style={{ width: size, height: size, borderRadius: size / 2, overflow: 'hidden', backgroundColor: '#071634' }}>
      <Svg width={size} height={size} viewBox="0 0 100 100">
        <Defs>
          <LinearGradient id="avBg" x1="0" y1="0" x2="1" y2="1">
            <Stop offset="0" stopColor="#123A80" />
            <Stop offset="0.55" stopColor="#0A2150" />
            <Stop offset="1" stopColor="#050E24" />
          </LinearGradient>
          <LinearGradient id="avHood" x1="0" y1="0" x2="1" y2="1">
            <Stop offset="0" stopColor="#1B2942" />
            <Stop offset="1" stopColor="#0A1222" />
          </LinearGradient>
          <LinearGradient id="avSkin" x1="0.2" y1="0" x2="0.9" y2="1">
            <Stop offset="0" stopColor="#9A6644" />
            <Stop offset="0.55" stopColor="#7A4E33" />
            <Stop offset="1" stopColor="#4E2E1D" />
          </LinearGradient>
          <LinearGradient id="avLens" x1="0" y1="0" x2="0" y2="1">
            <Stop offset="0" stopColor="#1A1F2C" />
            <Stop offset="1" stopColor="#05070C" />
          </LinearGradient>
          <ClipPath id="avClip">
            <Circle cx="50" cy="50" r="50" />
          </ClipPath>
        </Defs>
        <G clipPath="url(#avClip)">
          <Rect x="0" y="0" width="100" height="100" fill="url(#avBg)" />
          {/* shoulders / hoodie */}
          <Path d="M10 104 C12 80 30 70 50 70 C70 70 88 80 90 104 Z" fill="url(#avHood)" />
          <Path d="M32 76 C38 84 44 86 50 86 C56 86 62 84 68 76" stroke="#2B3D5E" strokeWidth={1.6} fill="none" />
          {/* neck */}
          <Path d="M41 60 H59 V72 C59 77 54 80 50 80 C46 80 41 77 41 72 Z" fill="#4E2E1D" />
          {/* ears */}
          <Ellipse cx="32.5" cy="49" rx="3" ry="5" fill="#6B432C" />
          <Ellipse cx="67.5" cy="49" rx="3" ry="5" fill="#6B432C" />
          {/* head */}
          <Path d="M33 44 C33 29 40 22 50 22 C60 22 67 29 67 44 C67 58 60 68 50 68 C40 68 33 58 33 44 Z" fill="url(#avSkin)" />
          {/* rim light */}
          <Path d="M35 42 C35 31 41 25 49 24" stroke="#BFE4FF" strokeOpacity={0.35} strokeWidth={2} fill="none" />
          {/* hair */}
          <Path d="M32.5 43 C31 27 40 19 50 19 C60 19 69 27 67.5 43 C65 35 59 30 50 30 C41 30 35 35 32.5 43 Z" fill="#0B0B12" />
          {/* sunglasses */}
          <Rect x="35.5" y="42.5" width="13" height="9.5" rx="3.2" fill="url(#avLens)" />
          <Rect x="51.5" y="42.5" width="13" height="9.5" rx="3.2" fill="url(#avLens)" />
          <Path d="M48.5 45.5 H51.5" stroke="#05070C" strokeWidth={2.4} strokeLinecap="round" />
          <Path d="M35.5 45 H33 M64.5 45 H67" stroke="#05070C" strokeWidth={2} strokeLinecap="round" />
          <Path d="M37.5 44.5 L43 44.5" stroke="#8FB6E6" strokeOpacity={0.45} strokeWidth={1} strokeLinecap="round" />
          <Path d="M53.5 44.5 L59 44.5" stroke="#8FB6E6" strokeOpacity={0.45} strokeWidth={1} strokeLinecap="round" />
          {/* nose + mouth */}
          <Path d="M50 53 C51.4 56 51.6 58 50 59.2" stroke="#3F2416" strokeWidth={1.3} fill="none" strokeLinecap="round" />
          <Path d="M45 62.5 C47.5 64.2 52.5 64.2 55 62.5" stroke="#3A2014" strokeWidth={1.6} fill="none" strokeLinecap="round" />
        </G>
      </Svg>
    </View>
  );
}
