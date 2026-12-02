import React, { useState } from 'react';
import { StyleSheet, Text, View, TextInput, TouchableOpacity, ScrollView, Image, ActivityIndicator, Alert } from 'react-native';
import * as FileSystem from 'expo-file-system';
import * as MediaLibrary from 'expo-media-library';
import { Video } from 'expo-av';

// Replace with your local IP address when running on device
const API_URL = 'http://192.168.1.100:8000'; 

export default function App() {
  const [url, setUrl] = useState('');
  const [loading, setLoading] = useState(false);
  const [media, setMedia] = useState([]);
  const [ytData, setYtData] = useState(null);
  const [ytFormat, setYtFormat] = useState('mp4');
  const [ytQuality, setYtQuality] = useState('720');
  const [downloadingYt, setDownloadingYt] = useState(false);

  const analyzeUrl = async () => {
    if (!url) return;
    setLoading(true);
    setMedia([]);
    setYtData(null);

    try {
      const response = await fetch(`${API_URL}/api/analyze`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
      });

      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'Failed to analyze');

      if (data.type === 'youtube') {
        setYtData(data);
        setYtFormat('mp4');
        const firstQuality = data.qualities && data.qualities.length > 0
          ? String(data.qualities[0].height)
          : '720';
        setYtQuality(firstQuality);
      } else {
        setMedia(data.media || []);
      }
    } catch (error) {
      Alert.alert('Error', error.message);
    } finally {
      setLoading(false);
    }
  };

  const selectYtFormat = (fmt) => {
    setYtFormat(fmt);
    if (fmt === 'mp3') {
      setYtQuality('192');
    } else {
      const firstQuality = ytData?.qualities?.length
        ? String(ytData.qualities[0].height)
        : '720';
      setYtQuality(firstQuality);
    }
  };

  const downloadYouTubeMedia = async () => {
    if (!ytData) return;
    setDownloadingYt(true);
    try {
      if (ytFormat === 'mp4') {
        const { status } = await MediaLibrary.requestPermissionsAsync();
        if (status !== 'granted') {
          Alert.alert('Permission needed', 'Please grant permission to save to gallery');
          return;
        }
      }

      const filename = `youtube_${Date.now()}.${ytFormat}`;
      const fileUri = FileSystem.documentDirectory + filename;
      const downloadUrl = `${API_URL}/api/youtube_download?url=${encodeURIComponent(ytData.url)}&format=${ytFormat}&quality=${encodeURIComponent(ytQuality)}`;

      const downloadRes = await FileSystem.downloadAsync(downloadUrl, fileUri);
      if (downloadRes.status === 200) {
        if (ytFormat === 'mp4') {
          const asset = await MediaLibrary.createAssetAsync(downloadRes.uri);
          await MediaLibrary.createAlbumAsync('SocialDownloader', asset, false);
          Alert.alert('Success', 'Saved video to Gallery!');
        } else {
          Alert.alert('Success', `MP3 saved to ${downloadRes.uri}`);
        }
      } else {
        throw new Error('Download failed');
      }
    } catch (error) {
      Alert.alert('Error', 'Failed to download: ' + error.message);
    } finally {
      setDownloadingYt(false);
    }
  };

  const downloadMedia = async (mediaUrl, type) => {
    try {
      const { status } = await MediaLibrary.requestPermissionsAsync();
      if (status !== 'granted') {
        Alert.alert('Permission needed', 'Please grant permission to save to gallery');
        return;
      }

      const filename = mediaUrl.split('/').pop().split('?')[0] || `download.${type === 'image' ? 'jpg' : 'mp4'}`;
      const fileUri = FileSystem.documentDirectory + filename;

      // Use proxy download if needed, or direct if headers allow
      // For this demo, we try direct first, but in production, use the proxy endpoint
      const downloadRes = await FileSystem.downloadAsync(
        `${API_URL}/api/proxy_download?url=${encodeURIComponent(mediaUrl)}`,
        fileUri
      );

      if (downloadRes.status === 200) {
        const asset = await MediaLibrary.createAssetAsync(downloadRes.uri);
        await MediaLibrary.createAlbumAsync('SocialDownloader', asset, false);
        Alert.alert('Success', 'Saved to Gallery!');
      } else {
        throw new Error('Download failed');
      }
    } catch (error) {
      Alert.alert('Error', 'Failed to download: ' + error.message);
    }
  };

  return (
    <View style={styles.container}>
      <View style={styles.header}>
        <Text style={styles.title}>Social Downloader</Text>
      </View>

      <View style={styles.inputContainer}>
        <TextInput
          style={styles.input}
          placeholder="Paste Link (IG, FB, Threads, X, YouTube)"
          value={url}
          onChangeText={setUrl}
          autoCapitalize="none"
        />
        <TouchableOpacity style={styles.button} onPress={analyzeUrl} disabled={loading}>
          {loading ? <ActivityIndicator color="#fff" /> : <Text style={styles.buttonText}>Analyze</Text>}
        </TouchableOpacity>
      </View>

      <ScrollView style={styles.results}>
        {ytData && (
          <View style={styles.card}>
            {ytData.thumbnail ? (
              <Image source={{ uri: ytData.thumbnail }} style={styles.preview} />
            ) : null}
            <Text style={styles.ytTitle}>{ytData.title}</Text>
            <View style={styles.optionRow}>
              {['mp4', 'mp3'].map((fmt) => (
                <TouchableOpacity
                  key={fmt}
                  style={[styles.chip, ytFormat === fmt && styles.chipActive]}
                  onPress={() => selectYtFormat(fmt)}
                >
                  <Text style={[styles.chipText, ytFormat === fmt && styles.chipTextActive]}>
                    {fmt.toUpperCase()}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
            <View style={styles.optionRow}>
              {(ytFormat === 'mp3'
                ? (ytData.audio_qualities || []).map((q) => ({ value: q.bitrate, label: `${q.bitrate}k` }))
                : (ytData.qualities || [{ height: 720, label: '720p' }]).map((q) => ({ value: String(q.height), label: `${q.height}p` }))
              ).map((opt) => (
                <TouchableOpacity
                  key={opt.value}
                  style={[styles.chip, ytQuality === opt.value && styles.chipActive]}
                  onPress={() => setYtQuality(opt.value)}
                >
                  <Text style={[styles.chipText, ytQuality === opt.value && styles.chipTextActive]}>
                    {opt.label}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
            <TouchableOpacity
              style={styles.downloadBtn}
              onPress={downloadYouTubeMedia}
              disabled={downloadingYt}
            >
              {downloadingYt ? (
                <ActivityIndicator color="#fff" />
              ) : (
                <Text style={styles.downloadText}>
                  Download {ytFormat.toUpperCase()} ({ytFormat === 'mp3' ? `${ytQuality} kbps` : `${ytQuality}p`})
                </Text>
              )}
            </TouchableOpacity>
          </View>
        )}
        {media.map((item, index) => (
          <View key={index} style={styles.card}>
            {item.type === 'image' ? (
              <Image source={{ uri: item.url }} style={styles.preview} />
            ) : (
              <Video
                source={{ uri: item.url }}
                style={styles.preview}
                useNativeControls
                resizeMode="contain"
              />
            )}
            <TouchableOpacity 
              style={styles.downloadBtn}
              onPress={() => downloadMedia(item.url, item.type)}
            >
              <Text style={styles.downloadText}>Download {item.quality || ''}</Text>
            </TouchableOpacity>
          </View>
        ))}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: '#f5f5f5',
    paddingTop: 50,
  },
  header: {
    padding: 20,
    alignItems: 'center',
  },
  title: {
    fontSize: 24,
    fontWeight: 'bold',
    color: '#333',
  },
  inputContainer: {
    padding: 20,
    backgroundColor: '#fff',
    margin: 16,
    borderRadius: 10,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.1,
    shadowRadius: 4,
    elevation: 3,
  },
  input: {
    borderWidth: 1,
    borderColor: '#ddd',
    padding: 12,
    borderRadius: 8,
    marginBottom: 12,
    fontSize: 16,
  },
  button: {
    backgroundColor: '#4f46e5',
    padding: 15,
    borderRadius: 8,
    alignItems: 'center',
  },
  buttonText: {
    color: '#fff',
    fontWeight: 'bold',
    fontSize: 16,
  },
  results: {
    flex: 1,
    padding: 16,
  },
  card: {
    backgroundColor: '#fff',
    borderRadius: 12,
    padding: 12,
    marginBottom: 16,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.1,
    shadowRadius: 2,
    elevation: 2,
  },
  preview: {
    width: '100%',
    height: 200,
    borderRadius: 8,
    backgroundColor: '#eee',
  },
  downloadBtn: {
    marginTop: 12,
    backgroundColor: '#10b981',
    padding: 12,
    borderRadius: 8,
    alignItems: 'center',
  },
  downloadText: {
    color: '#fff',
    fontWeight: 'bold',
  },
  ytTitle: {
    fontSize: 16,
    fontWeight: 'bold',
    color: '#333',
    marginTop: 10,
    marginBottom: 8,
  },
  optionRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginBottom: 8,
  },
  chip: {
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: '#ddd',
    backgroundColor: '#f9fafb',
  },
  chipActive: {
    backgroundColor: '#4f46e5',
    borderColor: '#4f46e5',
  },
  chipText: {
    fontSize: 13,
    color: '#374151',
    fontWeight: '600',
  },
  chipTextActive: {
    color: '#fff',
  },
});
