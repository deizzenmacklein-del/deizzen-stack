import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import MaterialCommunityIcons from '@expo/vector-icons/MaterialCommunityIcons';
import { useTheme, F } from '../theme';

type ToastApi = { show: (message: string) => void };

const ToastContext = createContext<ToastApi>({ show: () => {} });

export function useToast(): ToastApi {
  return useContext(ToastContext);
}

/** Small message above the bottom bar. It disappears by itself. */
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const theme = useTheme();
  const styles = makeStyles(theme);
  const [message, setMessage] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const show = useCallback((text: string) => {
    if (timer.current) clearTimeout(timer.current);
    setMessage(text);
    timer.current = setTimeout(() => setMessage(null), 2400);
  }, []);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const api = useMemo(() => ({ show }), [show]);

  return (
    <ToastContext.Provider value={api}>
      {children}
      {message ? (
        <View pointerEvents="none" style={styles.wrap}>
          <View style={styles.toast} accessibilityLiveRegion="polite">
            <MaterialCommunityIcons name="clock-outline" size={16} color={theme.isDark ? '#BFE9FF' : theme.primary} />
            <Text style={styles.text}>{message}</Text>
          </View>
        </View>
      ) : null}
    </ToastContext.Provider>
  );
}

function makeStyles(theme: ReturnType<typeof useTheme>) {
  return StyleSheet.create({
  wrap: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 96,
    alignItems: 'center',
    paddingHorizontal: 24,
  },
  toast: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingVertical: 10,
    paddingHorizontal: 18,
    borderRadius: 22,
    backgroundColor: theme.isDark ? 'rgba(6,18,46,0.96)' : 'rgba(255,255,255,0.96)',
    borderWidth: 1.2,
    borderColor: theme.isDark ? 'rgba(110,190,255,0.6)' : 'rgba(37,99,235,0.4)',
    shadowColor: '#3EA8FF',
    shadowOpacity: 0.5,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 2 },
    elevation: 8,
  },
  text: { fontFamily: F.m, fontSize: 13.5, color: theme.white, marginLeft: 7 },
  });
}
