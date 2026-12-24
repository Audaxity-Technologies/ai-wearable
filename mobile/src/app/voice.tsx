/** Setting up your own voice, on a screen of its own (first steps, Help). */

import { useRouter } from 'expo-router';
import { ScrollView } from 'react-native';

import { useVoiceStatus } from '@/api/hooks';
import { Button, Screen } from '@/ui/components';
import { Text } from '@/ui/Text';
import { space, type } from '@/ui/theme';
import { VoiceCard } from '@/ui/VoiceCard';

export default function VoiceScreen() {
  const router = useRouter();
  const voice = useVoiceStatus();
  const enrolled = voice.data?.enrolled === true;
  return (
    <Screen>
      <ScrollView contentContainerStyle={{ padding: space.lg, gap: space.md }}>
        <Text style={type.body}>
          {enrolled && voice.data?.verification_trustworthy
            ? 'Audaxity knows your voice. What you promise is yours; what others promise is theirs.'
            : enrolled
              ? 'Your voice is saved.'
              : 'Three short recordings, somewhere quiet, holding the phone as you usually do.'}
        </Text>
        <VoiceCard
          status={voice.data}
          loading={voice.isLoading}
          onChanged={() => void voice.refetch()}
        />
        {enrolled ? (
          <Button
            title="Done"
            onPress={() => (router.canGoBack() ? router.back() : router.replace('/'))}
          />
        ) : null}
      </ScrollView>
    </Screen>
  );
}
