import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import Svg, { Circle, Defs, LinearGradient, Path, Stop } from 'react-native-svg';
import { GlowCard } from './GlowCard';
import { C, F } from '../theme';

const CHART_W = 240;
const CHART_H = 112;
const POINTS: [number, number][] = [
  [8, 96],
  [30, 74],
  [52, 86],
  [74, 62],
  [96, 76],
  [120, 48],
  [145, 64],
  [168, 78],
  [192, 50],
  [214, 44],
  [232, 22],
];

function HealthRing({ percent = 98, size = 98 }: { percent?: number; size?: number }) {
  const sw = 8.5;
  const r = (size - sw) / 2;
  const c = 2 * Math.PI * r;
  const dash = (percent / 100) * c;
  return (
    <View style={{ width: size, height: size, alignItems: 'center', justifyContent: 'center' }}>
      <Svg width={size} height={size} style={StyleSheet.absoluteFill}>
        <Defs>
          <LinearGradient id="ringGrad" x1="0" y1="0" x2="1" y2="1">
            <Stop offset="0" stopColor="#5BF0B4" />
            <Stop offset="0.55" stopColor="#2BE38A" />
            <Stop offset="1" stopColor="#16C98B" />
          </LinearGradient>
        </Defs>
        <Circle cx={size / 2} cy={size / 2} r={r} stroke="#1E4570" strokeOpacity={0.55} strokeWidth={sw} fill="none" />
        <Circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          stroke="#2BE38A"
          strokeOpacity={0.22}
          strokeWidth={sw + 7}
          strokeDasharray={`${dash} ${c}`}
          strokeLinecap="round"
          fill="none"
          rotation={-90}
          origin={`${size / 2}, ${size / 2}`}
        />
        <Circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          stroke="url(#ringGrad)"
          strokeWidth={sw}
          strokeDasharray={`${dash} ${c}`}
          strokeLinecap="round"
          fill="none"
          rotation={-90}
          origin={`${size / 2}, ${size / 2}`}
        />
      </Svg>
      <Text style={styles.ringText}>{percent}%</Text>
    </View>
  );
}

function Chart() {
  const line = POINTS.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x} ${y}`).join(' ');
  const area = `${line} L${POINTS[POINTS.length - 1][0]} ${CHART_H} L${POINTS[0][0]} ${CHART_H} Z`;
  return (
    <Svg width="100%" height={CHART_H} viewBox={`0 0 ${CHART_W} ${CHART_H}`} preserveAspectRatio="none">
      <Defs>
        <LinearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
          <Stop offset="0" stopColor="#3F9BFF" stopOpacity="0.45" />
          <Stop offset="1" stopColor="#1F6BFF" stopOpacity="0" />
        </LinearGradient>
      </Defs>
      {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
        <Path
          key={`v${i}`}
          d={`M${10 + i * 32} 6 V${CHART_H}`}
          stroke="#6EA8FF"
          strokeOpacity={0.12}
          strokeWidth={1}
        />
      ))}
      {[0, 1, 2, 3].map((i) => (
        <Path
          key={`h${i}`}
          d={`M0 ${14 + i * 28} H${CHART_W}`}
          stroke="#6EA8FF"
          strokeOpacity={0.12}
          strokeWidth={1}
        />
      ))}
      <Path d={area} fill="url(#areaGrad)" />
      <Path d={line} stroke="#3FA8FF" strokeOpacity={0.3} strokeWidth={7} fill="none" strokeLinejoin="round" strokeLinecap="round" />
      <Path d={line} stroke="#5CC0FF" strokeWidth={2.4} fill="none" strokeLinejoin="round" strokeLinecap="round" />
      {POINTS.map(([x, y], i) => (
        <Circle key={i} cx={x} cy={y} r={2.6} fill="#A9E6FF" />
      ))}
    </Svg>
  );
}

type Metric = { icon: string; label: string; value: string };

const METRICS: Metric[] = [
  { icon: 'cpu-64-bit', label: 'CPU', value: '32%' },
  { icon: 'memory', label: 'RAM', value: '48%' },
  { icon: 'speedometer', label: 'Speed', value: '145 Mbps' },
];

export function ServerHealthCard() {
  return (
    <GlowCard radius={22} style={styles.card} contentStyle={styles.content}>
      <View style={styles.header}>
        <Text style={styles.title}>Server Health</Text>
        <View style={styles.online}>
          <View style={styles.onlineDot} />
          <Text style={styles.onlineText}>Online</Text>
        </View>
      </View>

      <View style={styles.middle}>
        <HealthRing percent={98} size={98} />
        <View style={styles.chartWrap}>
          <Chart />
        </View>
      </View>

      <View style={styles.metrics}>
        {METRICS.map((m, i) => (
          <React.Fragment key={m.label}>
            {i > 0 && <View style={styles.divider} />}
            <View style={styles.metric}>
              <MaterialCommunityIcons name={m.icon as any} size={25} color="#3FB0FF" />
              <View style={styles.metricText}>
                <Text style={styles.metricLabel}>{m.label}</Text>
                <Text style={styles.metricValue}>{m.value}</Text>
              </View>
            </View>
          </React.Fragment>
        ))}
      </View>
    </GlowCard>
  );
}

const styles = StyleSheet.create({
  card: { marginBottom: 14 },
  content: { paddingHorizontal: 14, paddingTop: 13, paddingBottom: 13 },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  title: { fontFamily: F.s, fontSize: 17, color: C.white },
  online: { flexDirection: 'row', alignItems: 'center' },
  onlineDot: {
    width: 9,
    height: 9,
    borderRadius: 5,
    backgroundColor: C.green,
    marginRight: 6,
    shadowColor: C.green,
    shadowOpacity: 0.9,
    shadowRadius: 5,
    shadowOffset: { width: 0, height: 0 },
    elevation: 4,
  },
  onlineText: { fontFamily: F.m, fontSize: 13, color: C.green },
  middle: { flexDirection: 'row', alignItems: 'center', marginTop: 8 },
  chartWrap: { flex: 1, marginLeft: 10 },
  ringText: { fontFamily: F.b, fontSize: 23, color: C.white },
  metrics: { flexDirection: 'row', alignItems: 'center', marginTop: 10 },
  metric: { flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center' },
  metricText: { marginLeft: 6 },
  metricLabel: { fontFamily: F.r, fontSize: 11.5, lineHeight: 15, color: C.textMute },
  metricValue: { fontFamily: F.s, fontSize: 14.5, lineHeight: 20, color: C.white },
  divider: { width: 1, height: 32, backgroundColor: 'rgba(120,170,255,0.28)' },
});
