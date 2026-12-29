import React from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { Header } from '../components/Header';
import { ProfileCard } from '../components/ProfileCard';
import { StatRow } from '../components/StatRow';
import { ServerHealthCard } from '../components/ServerHealthCard';
import { Protocols, QuickActions } from '../components/TileRow';

export function HomeScreen({ topInset }: { topInset: number }) {
  return (
    <ScrollView
      style={styles.scroll}
      contentContainerStyle={[styles.content, { paddingTop: topInset + 6 }]}
      showsVerticalScrollIndicator={false}
      bounces={false}
    >
      <View>
        <Header />
        <ProfileCard />
        <StatRow />
        <ServerHealthCard />
        <Protocols />
        <QuickActions />
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  scroll: { flex: 1 },
  content: { paddingHorizontal: 16, paddingBottom: 112 },
});
