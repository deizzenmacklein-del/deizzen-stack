import React from 'react';
import Svg, { Circle, Defs, LinearGradient, Path, Rect, Stop } from 'react-native-svg';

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
