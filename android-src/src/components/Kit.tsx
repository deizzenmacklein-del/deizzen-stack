import React from 'react';
import { Animated, Easing } from 'react-native';
import {
  ActivityIndicator,
  Alert,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { GlowCard } from './GlowCard';
import { LinearGradient } from 'expo-linear-gradient';
import { AURORA, useTheme, F } from '../theme';

export function Card({ children, style, contentStyle }: { children: React.ReactNode; style?: any; contentStyle?: any }) {
  const theme = useTheme();
  const k = makeK(theme);
  return (
    <GlowCard radius={20} style={[{ marginBottom: 12 }, style]} contentStyle={[{ padding: 14 }, contentStyle]}>
      {children}
    </GlowCard>
  );
}

export function Title({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  const theme = useTheme();
  const k = makeK(theme);
  return (
    <View style={k.titleRow}>
      <Text style={k.title}>{children}</Text>
      {right}
    </View>
  );
}

export function Screen({
  children,
  topInset,
  title,
  onBack,
  right,
}: {
  children: React.ReactNode;
  topInset: number;
  title?: string;
  onBack?: () => void;
  right?: React.ReactNode;
}) {
  const theme = useTheme();
  const k = makeK(theme);
  return (
    <View style={k.screen}>
      {title ? (
        <View style={[k.head, { paddingTop: topInset + 6 }]}>
          {onBack ? (
            <Pressable onPress={onBack} hitSlop={10} accessibilityRole="button" accessibilityLabel="Back" style={k.back}>
              <MaterialCommunityIcons name="chevron-left" size={28} color={theme.white} />
            </Pressable>
          ) : null}
          <Text style={k.headTitle} numberOfLines={1}>
            {title}
          </Text>
          <View style={k.headRight}>{right}</View>
        </View>
      ) : null}
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={Platform.OS === 'ios' ? topInset + 6 : 0}>
        <ScrollView
          style={k.scroll}
          contentContainerStyle={[k.content, { paddingTop: title ? 6 : topInset + 6, paddingBottom: 32 }]}
          showsVerticalScrollIndicator={false}
          keyboardShouldPersistTaps="handled"
          automaticallyAdjustKeyboardInsets
        >
          {children}
        </ScrollView>
      </KeyboardAvoidingView>
    </View>
  );
}

export function Row({
  label,
  value,
  mono,
  onPress,
  icon,
}: {
  label: string;
  value?: string;
  mono?: boolean;
  onPress?: () => void;
  icon?: string;
}) {
  const theme = useTheme();
  const k = makeK(theme);
  const inner = (
    <View style={k.row}>
      {icon ? <MaterialCommunityIcons name={icon as any} size={17} color="#5CB6FF" style={{ marginRight: 8 }} /> : null}
      <Text style={k.rowLabel}>{label}</Text>
      {value !== undefined ? (
        <Text style={[k.rowValue, mono && k.mono]} numberOfLines={onPress ? 1 : 4} selectable>
          {value}
        </Text>
      ) : null}
      {onPress ? <MaterialCommunityIcons name="chevron-right" size={18} color={theme.textMute} /> : null}
    </View>
  );
  return onPress ? (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={label}>
      {inner}
    </Pressable>
  ) : (
    inner
  );
}

export function Btn({
  label,
  onPress,
  kind = 'primary',
  busy = false,
  disabled = false,
  icon,
  style,
}: {
  label: string;
  onPress: () => void;
  kind?: 'primary' | 'ghost' | 'danger' | 'small';
  busy?: boolean;
  disabled?: boolean;
  icon?: string;
  style?: any;
}) {
  const theme = useTheme();
  const k = makeK(theme);
  const off = busy || disabled;
  const colors: Record<string, string> = {
    primary: '#D63D57',
    ghost: 'rgba(232,85,109,0.16)',
    danger: 'rgba(255,77,94,0.16)',
    small: 'rgba(232,85,109,0.22)',
  };
  const borders: Record<string, string> = {
    primary: 'rgba(255,214,224,0.85)',
    ghost: 'rgba(232,85,109,0.5)',
    danger: 'rgba(255,77,94,0.6)',
    small: 'rgba(240,57,156,0.5)',
  };
  const textColor = kind === 'danger' ? theme.red : theme.white;
  return (
    <Pressable
      onPress={onPress}
      disabled={off}
      accessibilityRole="button"
      accessibilityLabel={label}
      style={[
        k.btn,
        { backgroundColor: colors[kind], borderColor: borders[kind] },
        kind === 'small' && k.btnSmall,
        off && { opacity: 0.5 },
        style,
      ]}
    >
      {busy ? (
        <ActivityIndicator size="small" color={theme.white} />
      ) : icon ? (
        <MaterialCommunityIcons name={icon as any} size={kind === 'small' ? 15 : 18} color={textColor} style={{ marginRight: 6 }} />
      ) : null}
      <Text style={[k.btnText, kind === 'small' && { fontSize: 12.5 }, { color: textColor }]}>{label}</Text>
    </Pressable>
  );
}

export function BtnRow({ children }: { children: React.ReactNode }) {
  const theme = useTheme();
  const k = makeK(theme);
  return <View style={k.btnRow}>{children}</View>;
}

function KFocusGlow({ active, radius, children }: { active: boolean; radius: number; children: React.ReactNode }) {
  const spin = React.useRef(new Animated.Value(0)).current;
  React.useEffect(() => {
    if (!active) { spin.stopAnimation(); spin.setValue(0); return; }
    const loop = Animated.loop(Animated.timing(spin, { toValue: 1, duration: 1500, easing: Easing.linear, useNativeDriver: true }));
    loop.start();
    return () => loop.stop();
  }, [active, spin]);
  const rotate = spin.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '360deg'] });
  return (
    <View style={{ borderRadius: radius, padding: 2, overflow: 'hidden', ...(active ? { shadowColor: '#F0399C', shadowOpacity: 0.5, shadowRadius: 10, shadowOffset: { width: 0, height: 0 }, elevation: 8 } : {}) }}>
      {active ? (
        <Animated.View style={{ position: 'absolute', top: -60, left: -60, right: -60, bottom: -60, transform: [{ rotate }] }}>
          <LinearGradient colors={[...AURORA, AURORA[0]] as any} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={{ flex: 1 }} />
        </Animated.View>
      ) : null}
      <View style={{ borderRadius: radius - 1, borderWidth: 1.4, borderColor: active ? 'transparent' : 'rgba(232,85,109,0.4)', backgroundColor: active ? 'rgba(30,12,38,0.9)' : 'rgba(22,10,30,0.82)', overflow: 'hidden' }}>
        {children}
      </View>
    </View>
  );
}

export function Input({
  label,
  value,
  onChangeText,
  placeholder,
  keyboardType,
  secure,
  multiline,
  returnKeyType,
  onSubmitEditing,
  blurOnSubmit,
  autoCapitalize,
}: {
  label: string;
  value: string;
  onChangeText: (t: string) => void;
  placeholder?: string;
  keyboardType?: 'default' | 'numeric' | 'decimal-pad' | 'email-address';
  secure?: boolean;
  multiline?: boolean;
  returnKeyType?: 'done' | 'next' | 'go' | 'send';
  onSubmitEditing?: () => void;
  blurOnSubmit?: boolean;
  autoCapitalize?: 'none' | 'sentences' | 'words' | 'characters';
}) {
  const theme = useTheme();
  const k = makeK(theme);
  const [focused, setFocused] = React.useState(false);
  const [show, setShow] = React.useState(false);
  const isPassword = !!secure;
  const borderColor = focused ? theme.magenta : 'rgba(232,85,109,0.35)';
  return (
    <View style={{ marginBottom: 10 }}>
      <Text style={k.inputLabel}>{label}</Text>
      <KFocusGlow active={focused} radius={12}>
        <View style={k.inputRowInner}>
        <TextInput
          value={value}
          onChangeText={onChangeText}
          placeholder={placeholder}
          placeholderTextColor={theme.textMute}
          keyboardType={keyboardType || 'default'}
          secureTextEntry={isPassword && !show}
          multiline={multiline}
          autoCapitalize={autoCapitalize ?? 'none'}
          autoCorrect={false}
          style={[k.input, multiline && { minHeight: 76, textAlignVertical: 'top', paddingTop: 10 }, isPassword && { paddingRight: 8 }]}
          accessibilityLabel={label}
          returnKeyType={returnKeyType ?? (multiline ? 'done' : 'next')}
          onSubmitEditing={onSubmitEditing}
          blurOnSubmit={blurOnSubmit ?? (returnKeyType ? returnKeyType !== 'next' : !multiline)}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
        />
        {isPassword ? (
          <Pressable
            onPress={() => setShow((v) => !v)}
            accessibilityRole="button"
            accessibilityLabel={show ? `Hide ${label}` : `Show ${label}`}
            hitSlop={8}
            style={k.eye}
          >
            <MaterialCommunityIcons name={show ? 'eye-off-outline' : 'eye-outline'} size={20} color={theme.textDim} />
          </Pressable>
        ) : null}
        </View>
      </KFocusGlow>
    </View>
  );
}

export function Chips({ options, value, onChange }: { options: { key: string; label: string }[]; value: string; onChange: (k: string) => void }) {
  const theme = useTheme();
  const k = makeK(theme);
  return (
    <View style={k.chips}>
      {options.map((o) => (
        <Pressable
          key={o.key}
          onPress={() => onChange(o.key)}
          style={[k.chip, value === o.key && k.chipOn]}
          accessibilityRole="button"
          accessibilityLabel={o.label}
          accessibilityState={{ selected: value === o.key }}
        >
          <Text style={[k.chipText, value === o.key && { color: theme.white }]}>{o.label}</Text>
        </Pressable>
      ))}
    </View>
  );
}

export function ErrorLine({ message }: { message: string | null }) {
  if (!message) return null;
  const theme = useTheme();
  const k = makeK(theme);
  return <Text style={k.error}>{message}</Text>;
}

export function Notice({ message, tone = 'info' }: { message: string | null; tone?: 'info' | 'ok' | 'warn' }) {
  if (!message) return null;
  const theme = useTheme();
  const k = makeK(theme);
  const color = tone === 'ok' ? theme.green : tone === 'warn' ? '#FFB454' : theme.cyan;
  return <Text style={[k.notice, { color }]}>{message}</Text>;
}

export function Busy() {
  const theme = useTheme();
  return (
    <View style={{ paddingVertical: 24, alignItems: 'center' }}>
      <ActivityIndicator color={theme.cyan} />
    </View>
  );
}

export function Empty({ text }: { text: string }) {
  const theme = useTheme();
  const k = makeK(theme);
  return <Text style={k.empty}>{text}</Text>;
}

export function confirm(title: string, message: string, onYes: () => void) {
  Alert.alert(title, message, [
    { text: 'Cancel', style: 'cancel' },
    { text: 'Yes, continue', style: 'destructive', onPress: onYes },
  ]);
}

export function makeK(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  screen: { flex: 1 },
  scroll: { flex: 1 },
  content: { paddingHorizontal: 16, paddingBottom: 130 },
  head: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 8, paddingBottom: 6 },
  back: { width: 34, height: 34, alignItems: 'center', justifyContent: 'center' },
  headTitle: { fontFamily: F.s, fontSize: 20, color: theme.white, flex: 1, marginLeft: 2 },
  headRight: { marginRight: 8 },
  titleRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8, marginTop: 4 },
  title: { fontFamily: F.s, fontSize: 17, color: theme.white },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 9,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: 'rgba(232,85,109,0.22)',
  },
  rowLabel: { fontFamily: F.r, fontSize: 13.5, color: theme.textDim, flexShrink: 0, marginRight: 8 },
  rowValue: { fontFamily: F.s, fontSize: 13.5, color: theme.white, flex: 1, textAlign: 'right' },
  mono: { fontFamily: F.r, fontSize: 12, color: '#FFD8E2' },
  btn: {
    minHeight: 46,
    borderRadius: 13,
    borderWidth: 1.2,
    paddingHorizontal: 14,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: 8,
  },
  btnSmall: { minHeight: 34, paddingHorizontal: 10, borderRadius: 10, marginTop: 0 },
  btnText: { fontFamily: F.s, fontSize: 14 },
  btnRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 4 },
  inputLabel: { fontFamily: F.m, fontSize: 12.5, color: theme.textDim, marginBottom: 5 },
  inputRowInner: { flexDirection: 'row', alignItems: 'center', minHeight: 44, paddingHorizontal: 12 },
  eye: { width: 42, height: 44, alignItems: 'center', justifyContent: 'center' },
  input: {
    minHeight: 44,
    borderRadius: 12,
    borderWidth: 1.2,
    borderColor: 'rgba(110,190,255,0.4)',
    backgroundColor: 'rgba(22,10,30,0.65)',
    paddingHorizontal: 12,
    fontFamily: F.r,
    fontSize: 14,
    color: theme.white,
  },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 7, marginBottom: 10 },
  chip: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: 18,
    borderWidth: 1,
    borderColor: 'rgba(232,85,109,0.4)',
    backgroundColor: 'rgba(26,12,36,0.6)',
  },
  chipOn: { backgroundColor: theme.primary, borderColor: 'rgba(255,214,224,0.85)' },
  chipText: { fontFamily: F.m, fontSize: 12.5, color: theme.textDim },
  error: { fontFamily: F.r, fontSize: 13, lineHeight: 19, color: '#FFB454', marginTop: 8, marginBottom: 4 },
  notice: { fontFamily: F.r, fontSize: 12.5, lineHeight: 18, marginTop: 8, marginBottom: 4 },
  empty: { fontFamily: F.r, fontSize: 13.5, color: theme.textMute, textAlign: 'center', paddingVertical: 18 },
  bar: { height: 8, borderRadius: 4, backgroundColor: 'rgba(232,85,109,0.2)', overflow: 'hidden', marginTop: 5 },
  barFill: { height: 8, borderRadius: 4, backgroundColor: theme.electric },
  });
}
