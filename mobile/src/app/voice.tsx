/** Your own voice: taught here the first time, looked after here later.
 *  Reached from the first steps, Settings, Help and About you. */

import { useRouter } from 'expo-router';
import { useState } from 'react';
import { ScrollView, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useVoiceStatus } from '@/api/hooks';
import { Loading, Screen } from '@/ui/components';
import { space } from '@/ui/theme';
import { VoiceCard } from '@/ui/VoiceCard';
import { VoiceActions, VoiceStage } from '@/ui/VoiceStage';
import { useVoiceSetup } from '@/voice/useVoiceSetup';

export default function VoiceScreen() {
  const voice = useVoiceStatus();
  // Decided once: finishing the setup ends on "It knows your voice", and does
  // not swap the screen away under the person.
  const [first, setFirst] = useState<boolean | null>(null);
  if (first === null && !voice.isLoading) setFirst(voice.data?.enrolled !== true);

  if (first === null) return <Loading label="Looking for your voice" />;
  if (first) return <Setup />;
  return (
    <Screen>
      <ScrollView contentContainerStyle={{ padding: space.lg }}>
        <VoiceCard
          status={voice.data}
          loading={voice.isLoading}
          onChanged={() => void voice.refetch()}
        />
      </ScrollView>
    </Screen>
  );
}

function Setup() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const setup = useVoiceSetup();
  const leave = () => (router.canGoBack() ? router.back() : router.replace('/'));
  return (
    <Screen>
      <ScrollView
        contentContainerStyle={{ flexGrow: 1, justifyContent: 'center', padding: space.xl }}
      >
        <VoiceStage setup={setup} title="Teach it your voice" />
      </ScrollView>
      <View style={{ paddingHorizontal: space.xl, paddingBottom: insets.bottom + space.lg }}>
        <VoiceActions setup={setup} onDone={leave} doneTitle="Done" onSkip={leave} />
      </View>
    </Screen>
  );
}
