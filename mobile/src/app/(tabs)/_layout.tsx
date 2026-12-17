/**
 * Five tabs on a floating ink pill: Home records, Lifeline shows the day,
 * Ask answers, Tasks follows up, Approvals waits for a yes.
 *
 * Each tab lights up in its own pastel, the same colour its kind of thing
 * has everywhere else in the app, so the bar teaches the colour language.
 * Talks and the old day ring stay routes, reached from Home and the
 * Lifeline, without a tab of their own.
 */

import { Tabs } from 'expo-router';
import { type ColorValue, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { usePendingActions } from '@/api/hooks';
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

  return (
    <Tabs
      screenOptions={{
        headerStyle: { backgroundColor: colors.bg },
        headerShadowVisible: false,
        headerTintColor: colors.text,
        headerTitleStyle: { fontFamily: font.display, fontSize: 22 },
        tabBarShowLabel: false,
        tabBarStyle: {
          position: 'absolute',
          left: 16,
          right: 16,
          bottom: Math.max(insets.bottom, 8) + 6,
          marginHorizontal: 16,
          height: 66,
          paddingTop: 10,
          paddingBottom: 10,
          borderRadius: 33,
          borderTopWidth: 0,
          backgroundColor: colors.tabBar,
          elevation: 12,
          shadowColor: '#000',
          shadowOpacity: 0.25,
          shadowRadius: 18,
          shadowOffset: { width: 0, height: 8 },
        },
        tabBarItemStyle: { height: 46 },
        tabBarActiveTintColor: colors.onPastel,
        tabBarInactiveTintColor: colors.tabIcon,
        // The bar floats, so scenes stop above it.
        sceneStyle: {
          backgroundColor: colors.bg,
          paddingBottom: 66 + Math.max(insets.bottom, 8) + 16,
        },
        animation: 'shift',
      }}
    >
      <Tabs.Screen
        name="index"
        options={{
          title: 'Home',
          headerShown: false,
          tabBarIcon: tabIcon('home', colors.peach),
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
          tabBarIcon: tabIcon('task_alt', colors.mint),
        }}
      />
      <Tabs.Screen
        name="approvals"
        options={{
          title: 'Approvals',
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
