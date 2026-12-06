/** Native Live audio; captions never stand in for rendered phrase acknowledgments. */
export class LiveVoice {
  private peer?: RTCPeerConnection;
  private channel?: RTCDataChannel;
  private microphone?: MediaStream;
  private remote = new Audio();
  private request = 0;
  private blocked = false;
  private muted = false;
  private context?: AudioContext;
  private meter = 0;
  private rejectReady?: (error: Error) => void;

  constructor(private negotiate: (sdp: string) => Promise<{ sdp: string }>, private error: (message: string) => void,
    private disconnected: () => void, private device = '', private level: (value: number) => void = () => {}) {
    this.remote.autoplay = true;
  }

  async start() {
    this.pause();
    const request = ++this.request;
    const microphone = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true }, video: false });
    if (request !== this.request) {
      microphone.getTracks().forEach(track => track.stop());
      throw new Error('Microphone start was cancelled.');
    }
    this.microphone = microphone;
    const peer = this.peer = new RTCPeerConnection();
    this.blocked = false; this.muted = false; this.remote.muted = false;
    peer.ontrack = event => {
      if (request !== this.request) return;
      this.remote.srcObject = event.streams[0] ?? new MediaStream([event.track]);
      void this.remote.play().catch(() => this.error('Live audio playback was blocked. Use Test speaker, then restart the conversation.'));
    };
    peer.onconnectionstatechange = () => {
      if (request === this.request && ['failed', 'disconnected', 'closed'].includes(peer.connectionState)) this.disconnected();
    };
    microphone.getTracks().forEach(track => peer.addTrack(track, microphone));
    const channel = this.channel = peer.createDataChannel('oai-events');
    let timer: ReturnType<typeof setTimeout>;
    const ready = new Promise<void>((resolve, reject) => {
      this.rejectReady = reject;
      timer = setTimeout(() => reject(new Error('GPT-Live did not start. Check model access and network.')), 45000);
      channel.onmessage = ({ data }) => {
        try {
          const event = JSON.parse(String(data));
          if (event.type === 'session.started') resolve();
          if (event.type === 'session.closed') this.disconnected();
        } catch { this.error('An invalid Live session event was ignored.'); }
      };
    });
    // Install a rejection handler before network awaits; pause can reject readiness early.
    void ready.catch(() => {});
    try {
      await this.setOutputDevice(this.device);
      await peer.setLocalDescription(await peer.createOffer());
      if (peer.iceGatheringState !== 'complete') await new Promise<void>((resolve, reject) => {
        const timeout = setTimeout(() => { peer.removeEventListener('icegatheringstatechange', changed); reject(new Error('WebRTC ICE gathering timed out.')); }, 8000);
        const changed = () => { if (peer.iceGatheringState === 'complete') { clearTimeout(timeout); peer.removeEventListener('icegatheringstatechange', changed); resolve(); } };
        peer.addEventListener('icegatheringstatechange', changed);
        changed();
      });
      if (request !== this.request) throw new Error('Live connection was cancelled.');
      const answer = await this.negotiate(peer.localDescription!.sdp);
      if (request !== this.request) throw new Error('Live connection was cancelled.');
      await peer.setRemoteDescription({ type: 'answer', sdp: answer.sdp });
      await ready;
      if (request !== this.request) throw new Error('Live connection was cancelled.');
      this.context = new AudioContext({ latencyHint: 'interactive' });
      const analyser = this.context.createAnalyser();
      const source = this.context.createMediaStreamSource(microphone);
      source.connect(analyser);
      const samples = new Float32Array(analyser.fftSize);
      const sample = () => {
        if (request !== this.request) return;
        analyser.getFloatTimeDomainData(samples);
        this.level(this.muted ? 0 : Math.min(1, Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length) * 5));
        this.meter = requestAnimationFrame(sample);
      };
      sample();
    } catch (error) {
      this.pause();
      throw error;
    } finally { clearTimeout(timer!); this.rejectReady = undefined; }
  }

  async setOutputDevice(device: string) {
    const output = this.remote as HTMLAudioElement & { setSinkId?: (id: string) => Promise<void> };
    if (output.setSinkId) await output.setSinkId(device);
    else if (device) throw new Error('This browser uses the system default speaker for Live audio.');
    this.device = device;
  }
  block(blocked: boolean) { this.blocked = blocked; this.remote.muted = blocked || this.muted; }
  mute(muted: boolean) { this.muted = muted; this.remote.muted = muted || this.blocked; this.microphone?.getAudioTracks().forEach(track => { track.enabled = !muted; }); }
  pause() {
    this.request++;
    this.rejectReady?.(new Error('Live connection was cancelled.'));
    this.remote.muted = true;
    this.remote.pause(); this.remote.srcObject = null;
    this.microphone?.getTracks().forEach(track => track.stop()); this.microphone = undefined;
    if (this.peer) { this.peer.onconnectionstatechange = null; this.peer.close(); this.peer = undefined; }
    this.channel?.close(); this.channel = undefined;
    cancelAnimationFrame(this.meter);
    void this.context?.close(); this.context = undefined;
    this.level(0);
  }
}
