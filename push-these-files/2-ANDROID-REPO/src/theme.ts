import { useColorScheme } from 'react-native';

// DEIZZEN "Ember" design tokens. Dark is the signature experience: deep
// plum-black lit by coral, magenta, violet, amber and lime. Light is a
// complete intentional design, not an afterthought.
export const SP = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 };
export const R = { xs: 6, sm: 10, md: 14, lg: 18, xl: 24, pill: 999 };
export const SH = {
  sm: { shadowColor: '#000', shadowOffset: { width: 0, height: 2 }, shadowOpacity: 0.18, shadowRadius: 6, elevation: 3 },
  md: { shadowColor: '#000', shadowOffset: { width: 0, height: 6 }, shadowOpacity: 0.28, shadowRadius: 14, elevation: 6 },
  lg: { shadowColor: '#000', shadowOffset: { width: 0, height: 12 }, shadowOpacity: 0.36, shadowRadius: 24, elevation: 10 },
};

export const F = {
  r: 'Poppins_400Regular',
  m: 'Poppins_500Medium',
  s: 'Poppins_600SemiBold',
  b: 'Poppins_700Bold',
};

// The five signature light hues, used for focus borders, the orb, and accents.
export const AURORA = ['#FF6B5E', '#F0399C', '#8B5CF6', '#FFB13D', '#9BE83A'] as const;

export type Palette = {
  bgDeep: string; bgSurface: string; bgElevated: string;
  primary: string; electric: string; cyan: string;
  white: string; text: string; textDim: string; textMute: string;
  green: string; gold: string; red: string; blue: string;
  coral: string; magenta: string; violet: string; amber: string; lime: string;
  cardFill: readonly [string, string, string];
  cardBorder: readonly [string, string, string];
  isDark: boolean;
};

export const PaletteDark: Palette = {
  bgDeep: '#120A18',
  bgSurface: '#1B1022',
  bgElevated: '#241631',
  primary: '#E8556D',
  electric: '#F0399C',
  cyan: '#FF6B5E',
  white: '#FDF6F9',
  text: '#EEDCE8',
  textDim: '#B99DB0',
  textMute: '#8A6E86',
  green: '#9BE83A',
  gold: '#FFB13D',
  red: '#FF4D5E',
  blue: '#8B5CF6',
  coral: '#FF6B5E',
  magenta: '#F0399C',
  violet: '#8B5CF6',
  amber: '#FFB13D',
  lime: '#9BE83A',
  cardFill: ['#241631', '#1B1022', '#120A18'] as const,
  cardBorder: ['#E8556D', '#4A2A5E', '#1B1022'] as const,
  isDark: true,
};

export const PaletteLight: Palette = {
  bgDeep: '#FBF3F6',
  bgSurface: '#FFFFFF',
  bgElevated: '#F3E7EF',
  primary: '#D63D57',
  electric: '#E0278B',
  cyan: '#E0453A',
  white: '#2A0F22',
  text: '#33142A',
  textDim: '#6E4A63',
  textMute: '#9C7B93',
  green: '#4C9A1F',
  gold: '#C07A10',
  red: '#D42B3D',
  blue: '#6B3FE0',
  coral: '#E0453A',
  magenta: '#D4227F',
  violet: '#6B3FE0',
  amber: '#C07A10',
  lime: '#5C9A10',
  cardFill: ['#FFFFFF', '#FBF3F6', '#F3E7EF'] as const,
  cardBorder: ['#E8556D', '#EBCBD9', '#F3E7EF'] as const,
  isDark: false,
};

// Backward-compatible default (dark) — existing screens keep using C.
export const C = {
  bgDeep: PaletteDark.bgDeep,
  bgSurface: PaletteDark.bgSurface,
  bgElevated: PaletteDark.bgElevated,
  primary: PaletteDark.primary,
  electric: PaletteDark.electric,
  white: PaletteDark.white,
  textDim: PaletteDark.textDim,
  textMute: PaletteDark.textMute,
  cyan: PaletteDark.cyan,
  green: PaletteDark.green,
  gold: PaletteDark.gold,
  red: PaletteDark.red,
  cardFill: PaletteDark.cardFill,
  cardBorder: PaletteDark.cardBorder,
};

export function useTheme(): Palette {
  const scheme = useColorScheme();
  return scheme === 'light' ? PaletteLight : PaletteDark;
}

export function useIsDark(): boolean {
  return useColorScheme() !== 'light';
}
