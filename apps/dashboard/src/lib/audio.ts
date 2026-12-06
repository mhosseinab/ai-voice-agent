import { packAudio, PlaybackGuard, unpackAudio } from './protocol';

type SendControl = (type: string, data: Record<string, unknown>) => void;
type OutputAudioContext = AudioContext & { sinkId?: string | { type: 'none' }; setSinkId?: (deviceId: string) => Promise<void> };

export class VoiceAudio {
  private context?: OutputAudioContext;
  private node?: AudioWorkletNode;
  private stream?: MediaStream;
  private source?: MediaStreamAudioSourceNode;
  private socket?: WebSocket;
  private sequence = 0;
  private offset = 0;
  private generation = 0;
  private captureEnabled = false;
  private captureRequest = 0;
  private guard = new PlaybackGuard();
  constructor(private control: SendControl, private level: (value: number) => void, private error: (message: string) => void, private outputDevice = '') {}

  async prepare(routeOutput = true) {
    if (!globalThis.isSecureContext) throw new Error('Microphone access needs HTTPS or localhost.');
    this.context ??= new AudioContext({ latencyHint: 'interactive' });
    await this.context.resume();
    if (this.context.state && this.context.state !== 'running') throw new Error('Audio output is paused by the browser. Click Test speaker to enable sound.');
    if (routeOutput && this.outputDevice && this.context.sinkId !== this.outputDevice) {
      if (typeof this.context.setSinkId !== 'function') throw new Error('This browser uses your system default speaker. Change the system output device, or use Chrome to select it here.');
      await this.context.setSinkId(this.outputDevice);
    }
    if (!this.node) {
      await this.context.audioWorklet.addModule('/audio-worklet.js');
      this.node = new AudioWorkletNode(this.context, 'cadence-audio', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], channelCount: 1, channelCountMode: 'explicit' });
      this.node.connect(this.context.destination);
      this.node.port.onmessage = ({ data }) => {
        if (data.type === 'capture' && this.captureEnabled && this.socket?.readyState === WebSocket.OPEN) {
          if (this.socket.bufferedAmount > 16000) {
            this.pause(); this.clear(this.generation + 1); this.control('control.interrupt', { reason: 'capture_backpressure' });
            this.error('The connection is too slow for live audio. Capture paused; resume when it improves.');
            return;
          }
          this.socket.send(packAudio({ kind: 1, generation: this.generation, phrase: 0, sequence: this.sequence++, sample_offset: this.offset, sample_rate: 16000, pcm: data.pcm }));
          this.offset += data.pcm.length;
        }
        if (data.type === 'level') this.level(data.value);
        if (data.type === 'progress') this.control('playback.progress', { generation_id: data.generation_id, phrase_id: data.phrase_id, samples_played: data.samples_played, completed: data.completed, client_time_ms: performance.now() });
        if (data.type === 'playback.stats') this.control('playback.stats', { generation_id: data.generation_id, underrun_events: data.underrun_events, underrun_frames: data.underrun_frames, sample_rate: data.sample_rate });
        if (data.type === 'cleared') this.control('playback.cleared', { generation_id: data.generation_id, client_time_ms: performance.now() });
        if (data.type === 'overflow') {
          this.clear(this.generation + 1); this.control('control.interrupt', { reason: 'playback_backpressure' });
          this.error('Playback fell behind. This reply was interrupted to keep the conversation current.');
        }
      };
    }
  }

  async setOutputDevice(deviceId: string) {
    await this.prepare(false);
    if (typeof this.context!.setSinkId !== 'function') {
      if (deviceId) throw new Error('This browser uses your system default speaker. Change the system output device, or use Chrome to select it here.');
    } else await this.context!.setSinkId(deviceId);
    this.outputDevice = deviceId;
  }

  async testOutput() {
    await this.prepare();
    const context = this.context!;
    const tone = context.createOscillator(), gain = context.createGain();
    tone.frequency.setValueAtTime(440, context.currentTime);
    gain.gain.setValueAtTime(0, context.currentTime);
    gain.gain.linearRampToValueAtTime(0.15, context.currentTime + 0.03);
    gain.gain.setValueAtTime(0.15, context.currentTime + 0.35);
    gain.gain.linearRampToValueAtTime(0, context.currentTime + 0.4);
    tone.connect(gain); gain.connect(context.destination);
    const ended = new Promise<void>(resolve => { tone.onended = () => { tone.disconnect(); gain.disconnect(); resolve(); }; });
    tone.start(); tone.stop(context.currentTime + 0.42);
    await ended;
  }

  attach(socket: WebSocket) { this.socket = socket; this.guard = new PlaybackGuard(); this.guard.clear(this.generation); }
  async startCapture() {
    const request = ++this.captureRequest;
    await this.prepare();
    if (request !== this.captureRequest) throw new DOMException('Microphone start was cancelled.', 'AbortError');
    if (!this.stream) {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true }, video: false });
      // Permission may arrive after pause/disconnect/close; never revive a stopped session.
      if (request !== this.captureRequest) {
        stream.getAudioTracks().forEach(track => track.stop());
        throw new DOMException('Microphone start was cancelled.', 'AbortError');
      }
      try {
        this.source = this.context!.createMediaStreamSource(stream);
        this.source.connect(this.node!);
        this.stream = stream;
      } catch (error) {
        stream.getAudioTracks().forEach(track => track.stop());
        this.source?.disconnect(); this.source = undefined;
        throw error;
      }
    }
    this.sequence = 0; this.offset = 0; this.captureEnabled = true;
    this.stream.getAudioTracks().forEach(track => { track.enabled = true; });
    this.node!.port.postMessage({ type: 'capture', enabled: true });
  }
  mute(muted: boolean) {
    if (muted) this.captureRequest++;
    this.captureEnabled = !muted;
    this.stream?.getAudioTracks().forEach(track => { track.enabled = !muted; });
    this.node?.port.postMessage({ type: 'capture', enabled: !muted });
    if (muted) this.level(0);
  }
  pause() { this.captureRequest++; this.captureEnabled = false; this.node?.port.postMessage({ type: 'capture', enabled: false }); this.stream?.getAudioTracks().forEach(track => track.stop()); this.source?.disconnect(); this.stream = undefined; this.source = undefined; this.level(0); }
  clear(generation: number) {
    if (generation < this.generation) return;
    this.generation = generation; this.guard.clear(generation); this.node?.port.postMessage({ type: 'clear', generation });
  }
  receive(buffer: ArrayBuffer) {
    try {
      const packet = unpackAudio(buffer);
      if (!this.guard.accept(packet)) return;
      this.generation = packet.generation;
      this.node?.port.postMessage({ type: 'audio', ...packet }, [packet.pcm.buffer]);
    } catch { this.error('An invalid audio packet was rejected.'); }
  }
  async close() { this.pause(); this.node?.disconnect(); this.node = undefined; this.socket = undefined; await this.context?.close(); this.context = undefined; }
}
