import React from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import Svg, { Circle, Defs, LinearGradient, Path, Stop } from 'react-native-svg';
import { GlowCard } from './GlowCard';
import { useTheme, F } from '../theme';
import type { HealthData } from '../auth/types';

const NA = 'Not available';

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

function HealthRing({ percent, size = 98 }: { percent: number | null; size?: number }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const pct = typeof percent === 'number' ? Math.max(0, Math.min(100, percent)) : 0;
  const sw = 8.5;
  const r = (size - sw) / 2;
  const c = 2 * Math.PI * r;
  const dash = (pct / 100) * c;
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
      <Text style={styles.ringText}>{typeof percent === 'number' ? `${Math.round(pct)}%` : '—'}</Text>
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
          <Stop offset="0" stopColor="#F0399C" stopOpacity="0.45" />
          <Stop offset="1" stopColor="#FF6B5E" stopOpacity="0" />
        </LinearGradient>
      </Defs>
      {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => (
        <Path key={`v${i}`} d={`M${10 + i * 32} 6 V${CHART_H}`} stroke="#F0399C" strokeOpacity={0.12} strokeWidth={1} />
      ))}
      {[0, 1, 2, 3].map((i) => (
        <Path key={`h${i}`} d={`M0 ${14 + i * 28} H${CHART_W}`} stroke="#F0399C" strokeOpacity={0.12} strokeWidth={1} />
      ))}
      <Path d={area} fill="url(#areaGrad)" />
      <Path d={line} stroke="#FF6B5E" strokeOpacity={0.3} strokeWidth={7} fill="none" strokeLinejoin="round" strokeLinecap="round" />
      <Path d={line} stroke="#F0399C" strokeWidth={2.4} fill="none" strokeLinejoin="round" strokeLinecap="round" />
      {POINTS.map(([x, y], i) => (
        <Circle key={i} cx={x} cy={y} r={2.6} fill="#FFB4A6" />
      ))}
    </Svg>
  );
}

export function ServerHealthCard({ health }: { health: HealthData | null }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const up = health ? health.server_up : null;
  const metrics = [
    { icon: 'cpu-64-bit', label: 'CPU', value: NA },
    { icon: 'memory', label: 'RAM', value: NA },
    {
      icon: 'speedometer',
      label: 'Speed',
      value: health && health.speed_mbps !== null && health.speed_mbps !== undefined ? `${health.speed_mbps} Mbps` : NA,
    },
  ];
  return (
    <GlowCard radius={22} style={styles.card} contentStyle={styles.content}>
      <View style={styles.header}>
        <Text style={styles.title}>Server Health</Text>
        <View style={styles.online}>
          <View style={[styles.onlineDot, up === false && styles.offDot]} />
          <Text style={[styles.onlineText, up === false && styles.offText]}>
            {up === null ? 'Unknown' : up ? 'Online' : 'Offline'}
          </Text>
        </View>
      </View>

      <View style={styles.middle}>
        <HealthRing percent={health ? health.score_percent : null} size={98} />
        <View style={styles.chartWrap}>
          <Chart />
        </View>
      </View>

      <View style={styles.metrics}>
        {metrics.map((m, i) => (
          <React.Fragment key={m.label}>
            {i > 0 && <View style={styles.divider} />}
            <View style={styles.metric}>
              <MaterialCommunityIcons name={m.icon as any} size={25} color={theme.coral} />
              <View style={styles.metricText}>
                <Text style={styles.metricLabel}>{m.label}</Text>
                <Text style={styles.metricValue} numberOfLines={1}>
                  {m.value}
                </Text>
              </View>
            </View>
          </React.Fragment>
        ))}
      </View>
    </GlowCard>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  card: { marginBottom: 14 },
  content: { paddingHorizontal: 14, paddingTop: 13, paddingBottom: 13 },
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  title: { fontFamily: F.s, fontSize: 17, color: theme.white },
  online: { flexDirection: 'row', alignItems: 'center' },
  onlineDot: {
    width: 9,
    height: 9,
    borderRadius: 5,
    backgroundColor: theme.green,
    marginRight: 6,
    shadowColor: theme.green,
    shadowOpacity: 0.9,
    shadowRadius: 5,
    shadowOffset: { width: 0, height: 0 },
    elevation: 4,
  },
  offDot: { backgroundColor: theme.red, shadowColor: theme.red },
  onlineText: { fontFamily: F.m, fontSize: 13, color: theme.green },
  offText: { color: theme.red },
  middle: { flexDirection: 'row', alignItems: 'center', marginTop: 8 },
  chartWrap: { flex: 1, marginLeft: 10 },
  ringText: { fontFamily: F.b, fontSize: 23, color: theme.white },
  metrics: { flexDirection: 'row', alignItems: 'center', marginTop: 10 },
  metric: { flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center' },
  metricText: { marginLeft: 6, flexShrink: 1 },
  metricLabel: { fontFamily: F.r, fontSize: 11.5, lineHeight: 15, color: theme.textMute },
  metricValue: { fontFamily: F.s, fontSize: 14.5, lineHeight: 20, color: theme.white },
  divider: { width: 1, height: 32, backgroundColor: 'rgba(232,85,109,0.28)' },
  });
}
