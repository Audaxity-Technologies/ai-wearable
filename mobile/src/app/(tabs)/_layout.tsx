/**
 * Five tabs on a floating ink pill: Home records, Lifeline shows the day,
 * Ask answers, Tasks follows up, Approvals waits for a yes.
 *
 * Each tab lights up in its own pastel, the same colour its kind of thing
 * has everywhere else in the app, so the bar teaches the colour language.
 * Talks and the old day ring stay routes, reached from Home and the
 * Lifeline, without a tab of their own.
 */

import { floatingTabBar, sceneBelowTabBar } from '@/ui/tabBar';
import { Tabs } from 'expo-router';
import { type ColorValue, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { usePendingActions } from '@/api/hooks';
import { useCallImport } from '@/recording/useCallImport';
import { useIsRecording } from '@/recording/useIsRecording';
import { Icon, type IconName } from '@/ui/Icon';
import { colors, font, radius } from '@/ui/theme';

function tabIcon(name: IconName, tint: string) {
  function TabIcon({ color, focused }: { color: ColorValue; focused: boolean }) {
    return (
      <View
        style={{
          width: 46,
          height: 46,
          borderRadius: radius.pill,
          alignItems: 'center',
          justifyContent: 'center',
          backgroundColor: focused ? tint : 'transparent',
        }}
      >
        <Icon name={name} size={22} color={focused ? colors.onPastel : color} />
      </View>
    );
  }
  return TabIcon;
}

export default function TabsLayout() {
  const insets = useSafeAreaInsets();
  const pending = usePendingActions();
  const waiting = pending.data?.total ?? pending.data?.actions.length ?? 0;
  // A red mark on Home from every tab while the microphone is on, so
  // nobody has to wonder whether it is still listening.
  const recording = useIsRecording();
  // Calls the phone recorded become conversations while the app is open.
  useCallImport();

  return (
    <Tabs
      screenOptions={{
        headerStyle: { backgroundColor: colors.bg },
        headerShadowVisible: false,
        headerTintColor: colors.text,
        headerTitleStyle: { fontFamily: font.display, fontSize: 22 },
        tabBarShowLabel: false,
        tabBarStyle: floatingTabBar(insets.bottom),
        tabBarItemStyle: { height: 46 },
        tabBarActiveTintColor: colors.onPastel,
        tabBarInactiveTintColor: colors.tabIcon,
        // The bar floats, so scenes stop above it.
        sceneStyle: sceneBelowTabBar(insets.bottom),
        animation: 'shift',
      }}
    >
      <Tabs.Screen
        name="index"
        options={{
          title: 'Home',
          headerShown: false,
          tabBarIcon: tabIcon('home', colors.peach),
          tabBarBadge: recording ? 'REC' : undefined,
          tabBarBadgeStyle: {
            backgroundColor: colors.coral,
            color: colors.onPastel,
            fontFamily: font.bodySemi,
            fontSize: 9,
          },
          tabBarAccessibilityLabel: recording ? 'Home, recording' : 'Home',
        }}
      />
      <Tabs.Screen
        name="lifeline"
        options={{
          title: 'Lifeline',
          headerShown: false,
          tabBarIcon: tabIcon('timeline', colors.lilac),
        }}
      />
      <Tabs.Screen
        name="ask"
        options={{
          title: 'Ask',
          headerShown: false,
          tabBarIcon: tabIcon('auto_awesome', colors.pink),
        }}
      />
      <Tabs.Screen
        name="conversations"
        options={{ title: 'Talks', href: null }}
      />
      <Tabs.Screen
        name="tasks"
        options={{
          title: 'Tasks',
          headerShown: false,
          tabBarIcon: tabIcon('task_alt', colors.mint),
        }}
      />
      <Tabs.Screen
        name="approvals"
        options={{
          title: 'Approvals',
          headerShown: false,
          tabBarIcon: tabIcon('inbox', colors.butter),
          tabBarBadge: waiting > 0 ? (waiting > 99 ? '99+' : waiting) : undefined,
          tabBarBadgeStyle: { backgroundColor: colors.coral, color: colors.onPastel, fontSize: 10 },
        }}
      />
      <Tabs.Screen
        name="day"
        options={{ title: 'Your day', href: null }}
      />
    </Tabs>
  );
}
