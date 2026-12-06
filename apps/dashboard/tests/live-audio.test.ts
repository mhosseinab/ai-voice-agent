// Labeled browser fakes verify lifecycle only; no WebRTC/provider acceptance claim.
import { afterEach, expect, it, vi } from 'vitest';
import { LiveVoice } from '../src/lib/live-audio';

afterEach(() => vi.unstubAllGlobals());

it('releases late microphone permission after stop without starting a paid session', async () => {
  let grant!: (value: unknown) => void;
  const stop = vi.fn();
  const negotiate = vi.fn();
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: () => new Promise(resolve => { grant = resolve; }) } });
  vi.stubGlobal('Audio', class { autoplay = true; muted = false; pause() {} srcObject = null; });
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  const live = new LiveVoice(negotiate, vi.fn(), vi.fn());
  const started = live.start();
  live.pause();
  grant({ getTracks: () => [{ stop }], getAudioTracks: () => [{ stop }] });
  await expect(started).rejects.toThrow();
  expect(stop).toHaveBeenCalled();
  expect(negotiate).not.toHaveBeenCalled();
});
