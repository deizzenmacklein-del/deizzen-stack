import React, { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Animated,
  Easing,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { LinearGradient } from 'expo-linear-gradient';
import { AURORA, useTheme, F } from '../theme';
import { useAuthScroll } from './AuthCard';

const GLOW = [...AURORA, AURORA[0]] as string[];

function FocusGlow({ active, radius, children }: { active: boolean; radius: number; children: React.ReactNode }) {
  const spin = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    if (!active) {
      spin.stopAnimation();
      spin.setValue(0);
      return;
    }
    const loop = Animated.loop(
      Animated.timing(spin, { toValue: 1, duration: 1500, easing: Easing.linear, useNativeDriver: true }),
    );
    loop.start();
    return () => loop.stop();
  }, [active, spin]);
  const rotate = spin.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '360deg'] });
  return (
    <View style={[glowStyles.wrap, { borderRadius: radius }, active && glowStyles.wrapActive]}>
      {active ? (
        <Animated.View style={[glowStyles.spin, { transform: [{ rotate }] }]}>
          <LinearGradient colors={GLOW as any} start={{ x: 0, y: 0 }} end={{ x: 1, y: 1 }} style={glowStyles.gradient} />
        </Animated.View>
      ) : null}
      <View style={[glowStyles.inner, { borderRadius: radius - 2, borderColor: active ? 'transparent' : 'rgba(232,85,109,0.4)', backgroundColor: active ? 'rgba(30,12,38,0.9)' : 'rgba(22,10,30,0.82)' }]}>
        {children}
      </View>
    </View>
  );
}

const glowStyles = StyleSheet.create({
  wrap: { padding: 2, overflow: 'hidden' },
  wrapActive: { shadowColor: '#F0399C', shadowOpacity: 0.5, shadowRadius: 10, shadowOffset: { width: 0, height: 0 }, elevation: 8 },
  spin: { position: 'absolute', top: -60, left: -60, right: -60, bottom: -60 },
  gradient: { flex: 1 },
  inner: { borderWidth: 1.4, overflow: 'hidden' },
});

export type FieldProps = {
  label: string;
  value: string;
  onChangeText: (text: string) => void;
  placeholder?: string;
  secure?: boolean;
  editable?: boolean;
  returnKeyType?: 'done' | 'next' | 'go' | 'send';
  onSubmitEditing?: () => void;
  blurOnSubmit?: boolean;
  autoComplete?: 'username' | 'password' | 'name' | 'off';
  textContentType?: 'username' | 'password' | 'newPassword' | 'name' | 'none';
  autoCapitalize?: 'none' | 'sentences' | 'words' | 'characters';
};

export const Field = forwardRef<React.ComponentRef<typeof TextInput>, FieldProps>(function Field(
  {
    label,
    value,
    onChangeText,
    placeholder,
    secure = false,
    editable = true,
    returnKeyType,
    onSubmitEditing,
    blurOnSubmit,
    autoComplete = 'off',
    textContentType = 'none',
    autoCapitalize = 'none',
  },
  ref,
) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const innerRef = useRef<React.ComponentRef<typeof TextInput>>(null);
  useImperativeHandle(ref, () => innerRef.current as React.ComponentRef<typeof TextInput>);
  const [focused, setFocused] = useState(false);
  const [show, setShow] = useState(false);
  const isPassword = secure;
  const authScroll = useAuthScroll();
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <FocusGlow active={focused} radius={12}>
        <View style={styles.inputRow}>
          <TextInput
            ref={innerRef}
            value={value}
            onChangeText={onChangeText}
            placeholder={placeholder}
            placeholderTextColor={theme.textMute}
            secureTextEntry={isPassword && !show}
            autoCapitalize={autoCapitalize}
            autoCorrect={false}
            autoComplete={autoComplete}
            textContentType={textContentType}
            editable={editable}
            selectionColor="#F0399C"
            style={[styles.input, isPassword && styles.inputWithEye]}
            accessibilityLabel={label}
            returnKeyType={returnKeyType}
            onSubmitEditing={onSubmitEditing}
            blurOnSubmit={blurOnSubmit ?? (returnKeyType !== 'next')}
            onFocus={() => {
              setFocused(true);
              setTimeout(() => authScroll?.scrollRef.current?.scrollToEnd({ animated: true }), 80);
            }}
            onBlur={() => setFocused(false)}
          />
          {isPassword ? (
            <Pressable
              onPress={() => setShow((v) => !v)}
              accessibilityRole="button"
              accessibilityLabel={show ? `Hide ${label}` : `Show ${label}`}
              hitSlop={8}
              style={styles.eye}
            >
              <MaterialCommunityIcons name={show ? 'eye-off-outline' : 'eye-outline'} size={20} color={theme.textDim} />
            </Pressable>
          ) : null}
        </View>
      </FocusGlow>
    </View>
  );
});

export function PrimaryButton({
  label,
  onPress,
  busy = false,
  disabled = false,
  accessibilityLabel,
}: {
  label: string;
  onPress: () => void;
  busy?: boolean;
  disabled?: boolean;
  accessibilityLabel?: string;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const off = busy || disabled;
  return (
    <Pressable
      onPress={onPress}
      disabled={off}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? label}
      accessibilityState={{ disabled: off, busy }}
      style={({ pressed }) => [styles.primaryPress, off && styles.off, pressed && !off && styles.pressed]}
    >
      <LinearGradient
        colors={[theme.magenta, theme.primary, '#8B2FB8']}
        start={{ x: 0.1, y: 0 }}
        end={{ x: 0.9, y: 1 }}
        style={styles.primary}
      >
        {busy ? <ActivityIndicator color={theme.white} size="small" /> : null}
        <Text style={[styles.primaryText, busy && styles.primaryTextBusy]}>{busy ? 'Please wait…' : label}</Text>
      </LinearGradient>
    </Pressable>
  );
}

export function SecondaryButton({
  label,
  onPress,
  disabled = false,
  accessibilityLabel,
}: {
  label: string;
  onPress: () => void;
  disabled?: boolean;
  accessibilityLabel?: string;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? label}
      style={({ pressed }) => [styles.secondary, disabled && styles.off, pressed && !disabled && styles.pressedSoft]}
    >
      <Text style={styles.secondaryText}>{label}</Text>
    </Pressable>
  );
}

export function TextLink({
  label,
  onPress,
  accessibilityLabel,
}: {
  label: string;
  onPress: () => void;
  accessibilityLabel?: string;
}) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={accessibilityLabel ?? label} hitSlop={8}>
      <Text style={styles.link}>{label}</Text>
    </Pressable>
  );
}

export function ErrorText({ message }: { message: string | null }) {
  if (!message) return null;
  const theme = useTheme();
  const styles = makeStyles(theme);
  return (
    <Text style={styles.error} accessibilityLiveRegion="polite">
      {message}
    </Text>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  field: { alignSelf: 'stretch', marginTop: 14 },
  label: { fontFamily: F.m, fontSize: 12.5, color: theme.textDim, marginBottom: 6 },
  inputRow: { flexDirection: 'row', alignItems: 'center', minHeight: 46 },
  input: {
    flex: 1,
    minHeight: 46,
    paddingHorizontal: 14,
    fontFamily: F.r,
    fontSize: 14.5,
    color: theme.white,
    paddingVertical: Platform.OS === 'ios' ? 12 : 8,
  },
  inputWithEye: { paddingRight: 8 },
  eye: { width: 42, height: 46, alignItems: 'center', justifyContent: 'center' },
  primaryPress: { alignSelf: 'stretch', marginTop: 18, borderRadius: 14 },
  primary: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    height: 48,
    borderRadius: 14,
    borderWidth: 1.4,
    borderColor: 'rgba(255,214,224,0.85)',
  },
  primaryText: { fontFamily: F.s, fontSize: 14.5, color: theme.white },
  primaryTextBusy: { marginLeft: 8 },
  secondary: {
    alignSelf: 'stretch',
    height: 46,
    borderRadius: 14,
    marginTop: 10,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1.2,
    borderColor: 'rgba(232,85,109,0.45)',
    backgroundColor: 'rgba(240,57,156,0.12)',
  },
  secondaryText: { fontFamily: F.s, fontSize: 14, color: theme.white },
  link: { fontFamily: F.m, fontSize: 13.5, color: theme.electric, textAlign: 'center', marginTop: 16 },
  error: { fontFamily: F.r, fontSize: 13, lineHeight: 19, color: '#FFB454', marginTop: 12, alignSelf: 'stretch' },
  off: { opacity: 0.45 },
  pressed: { transform: [{ scale: 0.985 }], opacity: 0.96 },
  pressedSoft: { opacity: 0.82 },
  });
}
