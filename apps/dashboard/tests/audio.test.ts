// Web Audio/device substitutes exercise transport/lifecycle; no physical microphone or GPU is claimed.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { VoiceAudio } from '../src/lib/audio';
import { packAudio, unpackAudio } from '../src/lib/protocol';

class WorkletProbe {
  static instances: WorkletProbe[] = [];
  port = { onmessage: null as null | ((event: { data: unknown }) => void), postMessage: vi.fn() };
  connect = vi.fn();
  disconnect = vi.fn();
  constructor() { WorkletProbe.instances.push(this); }
}
class ContextProbe {
  static instances: ContextProbe[] = [];
  destination = {};
  audioWorklet = { addModule: vi.fn().mockResolvedValue(undefined) };
  resume = vi.fn().mockResolvedValue(undefined);
  close = vi.fn().mockResolvedValue(undefined);
  createMediaStreamSource = vi.fn(() => ({ connect: vi.fn(), disconnect: vi.fn() }));
  constructor() { ContextProbe.instances.push(this); }
}
function microphone() {
  const track = new EventTarget() as EventTarget & { enabled: boolean; stop: ReturnType<typeof vi.fn> };
  track.enabled = true; track.stop = vi.fn();
  const stream = { getAudioTracks: () => [track] };
  return { track, stream };
}
function connection() {
  return { readyState: 1, bufferedAmount: 0, send: vi.fn() };
}

beforeEach(() => {
  WorkletProbe.instances = []; ContextProbe.instances = [];
  vi.stubGlobal('isSecureContext', true);
  vi.stubGlobal('AudioContext', ContextProbe);
  vi.stubGlobal('AudioWorkletNode', WorkletProbe);
  vi.stubGlobal('WebSocket', { OPEN: 1 });
});
afterEach(() => vi.unstubAllGlobals());

describe('live microphone transport and lifecycle', () => {
  it('routes the speaker test and replies through the selected output context', async () => {
    const audio = new VoiceAudio(vi.fn(), vi.fn(), vi.fn());
    await audio.prepare();
    const context = ContextProbe.instances[0] as ContextProbe & Record<string, unknown>;
    const frequency = { get value() { return 0; }, setValueAtTime: vi.fn() };
    const tone = { frequency, connect: vi.fn(), disconnect: vi.fn(), start: vi.fn(), stop: vi.fn(() => queueMicrotask(() => tone.onended?.())), onended: null as (() => void) | null };
    const gain = { gain: { setValueAtTime: vi.fn(), linearRampToValueAtTime: vi.fn() }, connect: vi.fn(), disconnect: vi.fn() };
    context.currentTime = 0;
    context.createOscillator = vi.fn(() => tone);
    context.createGain = vi.fn(() => gain);
    context.setSinkId = vi.fn().mockImplementation(async (id: string) => { context.sinkId = id; });
    await audio.setOutputDevice('headphones');
    await audio.testOutput();
    expect(context.setSinkId).toHaveBeenCalledWith('headphones');
    expect(gain.connect).toHaveBeenCalledWith(context.destination);
    expect(WorkletProbe.instances[0].connect).toHaveBeenCalledWith(context.destination);
    expect(tone.start).toHaveBeenCalledOnce();
    expect(frequency.setValueAtTime).toHaveBeenCalledWith(440, 0);
    expect(tone.disconnect).toHaveBeenCalledOnce();
    expect(ContextProbe.instances).toHaveLength(1);
    await audio.setOutputDevice('');
    expect(context.setSinkId).toHaveBeenLastCalledWith('');
    await audio.close();
  });

  it('explains unsupported speaker selection without breaking system-default playback', async () => {
    const audio = new VoiceAudio(vi.fn(), vi.fn(), vi.fn());
    await audio.setOutputDevice('');
    await expect(audio.setOutputDevice('headphones')).rejects.toThrow('system default speaker');
    await audio.prepare();
    await audio.close();
  });

  it('reports suspended output rather than treating it as enabled', async () => {
    const audio = new VoiceAudio(vi.fn(), vi.fn(), vi.fn());
    await audio.prepare();
    Object.assign(ContextProbe.instances[0], { state: 'suspended' });
    await expect(audio.prepare()).rejects.toThrow('Audio output is paused');
    await audio.close();
  });

  it('streams captured PCM to the socket and forwards returned speech to playback', async () => {
    const { stream, track } = microphone();
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(stream) } });
    const audio = new VoiceAudio(vi.fn(), vi.fn(), vi.fn());
    const socket = connection();
    audio.attach(socket as unknown as WebSocket);
    await audio.startCapture();
    const worklet = WorkletProbe.instances[0];
    const pcm = new Int16Array(320).fill(4096);
    worklet.port.onmessage!({ data: { type: 'capture', pcm } });
    worklet.port.onmessage!({ data: { type: 'capture', pcm } });
    const first = unpackAudio(socket.send.mock.calls[0][0]);
    const second = unpackAudio(socket.send.mock.calls[1][0]);
    expect(first).toMatchObject({ kind: 1, sample_rate: 16000, sequence: 0, sample_offset: 0 });
    expect([...first.pcm]).toEqual([...pcm]);
    expect(second).toMatchObject({ sequence: 1, sample_offset: 320 });
    audio.receive(packAudio({ kind: 2, generation: 1, phrase: 1, sequence: 0, sample_offset: 0, sample_rate: 24000, pcm, flags: 1 }));
    expect(worklet.port.postMessage.mock.calls.some(([message]) => message.type === 'audio' && message.kind === 2)).toBe(true);
    audio.pause();
    worklet.port.onmessage!({ data: { type: 'capture', pcm } });
    expect(socket.send).toHaveBeenCalledTimes(2);
    expect(track.stop).toHaveBeenCalled();
    await audio.close();
  });

  it('stops a permission result arriving after pause instead of starting capture', async () => {
    const { stream, track } = microphone();
    let grant!: (value: unknown) => void;
    const getUserMedia = vi.fn(() => new Promise(resolve => { grant = resolve; }));
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } });
    const audio = new VoiceAudio(vi.fn(), vi.fn(), vi.fn());
    const starting = audio.startCapture();
    await vi.waitFor(() => expect(getUserMedia).toHaveBeenCalled());
    audio.pause(); grant(stream);
    await expect(starting).rejects.toMatchObject({ name: 'AbortError' });
    expect(track.stop).toHaveBeenCalledOnce();
    expect(ContextProbe.instances[0].createMediaStreamSource).not.toHaveBeenCalled();
    await audio.close();
  });

  it('does not leak a microphone when the session closes during the permission prompt', async () => {
    const { stream, track } = microphone();
    let grant!: (value: unknown) => void;
    const getUserMedia = vi.fn(() => new Promise(resolve => { grant = resolve; }));
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } });
    const audio = new VoiceAudio(vi.fn(), vi.fn(), vi.fn());
    const starting = audio.startCapture();
    await vi.waitFor(() => expect(getUserMedia).toHaveBeenCalled());
    await audio.close(); grant(stream);
    await expect(starting).rejects.toMatchObject({ name: 'AbortError' });
    expect(track.stop).toHaveBeenCalledOnce();
  });
});
