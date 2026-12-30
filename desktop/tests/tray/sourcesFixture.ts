import type {SourcesStatus} from '../../front/src/tray/types';

export type SourceFixture = SourcesStatus & Required<Pick<SourcesStatus,'gitlab' | 'jira'>>;

export function makeSources(): SourceFixture {
  return {
    gitlab: {
      available: true,
      configured: true,
      instance_url: 'https://git.example',
      resource_revision: 'g1',
      watch: {available: true, enabled: false, url: null, resource_revision: 'gw1'},
      error: null,
    },
    jira: {
      available: true,
      managed: true,
      configured: true,
      token_configured: true,
      base_url: 'https://jira.example',
      ca_file: null,
      poll_jql: 'assignee = currentUser()',
      poll_interval_seconds: 300,
      token_revision: 'j1',
      settings_revision: 's1',
      error: null,
    },
    confluence: {
      available: true,
      managed: true,
      configured: false,
      token_configured: false,
      base_url: 'https://conf.example',
      ca_file: null,
      default_space: 'DEV',
      token_revision: 'c1',
      settings_revision: 's1',
      error: null,
    },
    voice: {
      available: true,
      managed: true,
      stt_configured: true,
      tts_configured: false,
      stt_token_configured: false,
      stt_url: 'http://127.0.0.1:8791/v1/audio/transcriptions',
      stt_model: 'tiny',
      stt_language: 'ru',
      tts_url: null,
      tts_model: 'tts-1',
      tts_voice: 'alloy',
      ws_enabled: false,
      listening: false,
      port: 0,
      ws_path: '/stackchan/v1/ws',
      persona_name: 'Серафима',
      connected_clients: 0,
      token_revision: 'v1',
      settings_revision: 's1',
      error: null,
    },
  };
}
