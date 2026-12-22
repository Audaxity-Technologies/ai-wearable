/**
 * Your data: take all of it, or delete all of it.
 *
 * Export writes one JSON file into a folder the user picks (Downloads, Drive,
 * anywhere the phone offers). Delete asks for the password again and cannot
 * be undone: the account, every conversation, the audio, the voiceprints.
 */

import { Directory } from 'expo-file-system';
import { useState } from 'react';
import { Alert, StyleSheet, TextInput } from 'react-native';

import { useEraseAccount, useExportAccount } from '@/api/hooks';
import { Button, Card, ErrorBanner } from './components';
import { Text } from './Text';
import { colors, radius, space, type, themed } from './theme';

export function AccountDataCard({ onErased }: { onErased: () => void }) {
  const exporter = useExportAccount();
  const eraser = useEraseAccount();
  const [confirming, setConfirming] = useState(false);
  const [password, setPassword] = useState('');

  async function exportAll() {
    try {
      const data = await exporter.mutateAsync();
      const folder = await Directory.pickDirectoryAsync();
      const day = new Date().toISOString().slice(0, 10);
      const file = folder.createFile(`audaxity-export-${day}.json`, 'application/json');
      file.write(JSON.stringify(data, null, 2));
      Alert.alert('Exported', `Saved as audaxity-export-${day}.json.`);
    } catch (error) {
      // Backing out of the folder picker is not an error worth a dialog.
      if (/cancel/i.test(String(error))) return;
      Alert.alert('Could not export', String(error));
    }
  }

  function askToErase() {
    Alert.alert(
      'Delete your account?',
      'Every conversation, task, memory, recording and voiceprint is deleted, and the account with them. This cannot be undone.',
      [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Continue', style: 'destructive', onPress: () => setConfirming(true) },
      ],
    );
  }

  async function erase() {
    try {
      await eraser.mutateAsync(password);
      setPassword('');
      setConfirming(false);
      onErased();
    } catch {
      // Shown below.
    }
  }

  return (
    <Card>
      <Text style={type.heading}>Your data</Text>
      <Text style={[type.dim, { marginTop: space.xs }]}>
        Everything is yours: take a full copy, or delete it all.
      </Text>
      <Button
        title="Export everything"
        variant="secondary"
        onPress={() => void exportAll()}
        loading={exporter.isPending}
        style={{ marginTop: space.md }}
      />
      {confirming ? (
        <>
          <Text style={[type.dim, { marginTop: space.md }]}>
            Type your password to delete the account for good.
          </Text>
          <TextInput
            value={password}
            onChangeText={setPassword}
            secureTextEntry
            autoCapitalize="none"
            placeholder="Password"
            placeholderTextColor={colors.textFaint}
            style={styles.input}
          />
          {eraser.isError ? <ErrorBanner message={String(eraser.error)} /> : null}
          <Button
            title="Delete everything"
            variant="danger"
            onPress={() => void erase()}
            disabled={!password}
            loading={eraser.isPending}
            style={{ marginTop: space.sm }}
          />
          <Button title="Cancel" variant="ghost" onPress={() => setConfirming(false)} />
        </>
      ) : (
        <Button
          title="Delete my account"
          variant="danger"
          onPress={askToErase}
          style={{ marginTop: space.sm }}
        />
      )}
    </Card>
  );
}

const styles = themed(() =>
  StyleSheet.create({
    input: {
      marginTop: space.sm,
      color: colors.text,
      backgroundColor: colors.surfaceAlt,
      borderRadius: radius.md,
      padding: space.md,
      fontSize: 15,
    },
  }),
);
