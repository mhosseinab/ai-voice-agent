/* Audio stays in bounded memory. No browser speech synthesis or recording. */
class CadenceAudioProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.captureEnabled = false;
    this.filterRadius = 24;
    this.captureInput = new Array(this.filterRadius).fill(0);
    this.capturePosition = this.filterRadius;
    // Windowed-sinc low-pass resampler prevents >8 kHz source energy aliasing into ASR.
    const cutoff = Math.min(1, 16000 / sampleRate) * 0.9;
    this.filters = Array.from({ length: 256 }, (_, phase) => {
      const coefficients = [];
      let sum = 0;
      for (let k = -this.filterRadius + 1; k <= this.filterRadius; k++) {
        const x = k - phase / 256;
        const sinc = Math.abs(x) < 1e-8 ? cutoff : Math.sin(Math.PI * cutoff * x) / (Math.PI * x);
        const window = Math.abs(x) >= this.filterRadius ? 0 : 0.5 + 0.5 * Math.cos(Math.PI * x / this.filterRadius);
        coefficients.push(sinc * window);
        sum += sinc * window;
      }
      return coefficients.map(value => value / sum);
    });
    this.captureOutput = [];
    this.queue = [];
    this.position = 0;
    this.generation = 0;
    this.bufferedSamples = 0;
    this.started = false;
    this.levelFrames = 0;
    this.progressFrames = 0;
    this.latestProgress = null;
    this.resetPlaybackStats();
    this.port.onmessage = ({ data }) => {
      if (data.type === 'capture') {
        this.captureEnabled = data.enabled;
        this.captureInput = new Array(this.filterRadius).fill(0);
        this.captureOutput = [];
        this.capturePosition = this.filterRadius;
      }
      if (data.type === 'clear') {
        if (data.generation < this.generation) return;
        this.generation = data.generation;
        this.queue = [];
        this.bufferedSamples = 0;
        this.position = 0;
        this.started = false;
        this.latestProgress = null;
        this.resetPlaybackStats();
        this.port.postMessage({ type: 'cleared', generation_id: this.generation });
      }
      if (data.type === 'audio') {
        if (data.generation < this.generation) return;
        if (data.generation > this.generation) {
          this.generation = data.generation;
          this.queue = [];
          this.bufferedSamples = 0;
          this.position = 0;
          this.started = false;
          this.latestProgress = null;
          this.resetPlaybackStats();
        }
        if (this.bufferedSamples + data.pcm.length > data.sample_rate * 2) {
          this.queue = [];
          this.bufferedSamples = 0;
          this.started = false;
          this.activePhrase = null;
          this.starving = false;
          this.port.postMessage({ type: 'overflow' });
          return;
        }
        this.queue.push(data);
        this.bufferedSamples += data.pcm.length;
      }
    };
  }

  resetPlaybackStats() {
    this.activePhrase = null;
    this.starving = false;
    this.underrunEvents = 0;
    this.underrunFrames = 0;
    this.reportedUnderrunFrames = 0;
    this.statsFrames = 0;
  }

  recordStarvation(frames) {
    if (this.activePhrase === null || frames <= 0) return;
    if (!this.starving) this.underrunEvents++;
    this.starving = true;
    this.underrunFrames += frames;
  }

  reportPlaybackStats(final = false) {
    if (!final && (this.statsFrames < sampleRate || this.underrunFrames === this.reportedUnderrunFrames)) return;
    this.port.postMessage({ type: 'playback.stats', generation_id: this.generation,
      underrun_events: this.underrunEvents, underrun_frames: this.underrunFrames, sample_rate: sampleRate });
    this.statsFrames = 0;
    this.reportedUnderrunFrames = this.underrunFrames;
  }

  capture(input) {
    if (!this.captureEnabled || !input) return;
    let square = 0;
    for (const sample of input) { this.captureInput.push(sample); square += sample * sample; }
    const ratio = sampleRate / 16000;
    while (this.capturePosition + this.filterRadius < this.captureInput.length) {
      const i = Math.floor(this.capturePosition), phase = Math.floor((this.capturePosition - i) * 256);
      const filter = this.filters[Math.min(255, phase)];
      let filtered = 0;
      for (let k = 0; k < filter.length; k++) filtered += this.captureInput[i - this.filterRadius + 1 + k] * filter[k];
      const value = Math.max(-1, Math.min(1, filtered));
      this.captureOutput.push(Math.round(value * (value < 0 ? 32768 : 32767)));
      this.capturePosition += ratio;
      if (this.captureOutput.length === 320) {
        const pcm = new Int16Array(this.captureOutput);
        this.port.postMessage({ type: 'capture', pcm }, [pcm.buffer]);
        this.captureOutput = [];
      }
    }
    const consumed = Math.max(0, Math.floor(this.capturePosition) - this.filterRadius);
    this.captureInput.splice(0, consumed);
    this.capturePosition -= consumed;
    this.levelFrames += input.length;
    if (this.levelFrames >= sampleRate / 20) {
      this.port.postMessage({ type: 'level', value: Math.sqrt(square / input.length) });
      this.levelFrames = 0;
    }
  }

  process(inputs, outputs) {
    this.capture(inputs[0]?.[0]);
    const output = outputs[0][0];
    output.fill(0);
    this.statsFrames += output.length;
    if (!this.queue.length) {
      this.started = false;
      this.recordStarvation(output.length);
      this.reportPlaybackStats();
      return true;
    }
    if (!this.started) {
      const first = this.queue[0];
      const complete = this.queue.some(p => p.flags & 1);
      if (this.bufferedSamples < first.sample_rate * 0.12 && !complete) {
        this.recordStarvation(output.length);
        this.reportPlaybackStats();
        return true;
      }
      this.started = true;
    }
    let frame = 0;
    for (; frame < output.length && this.queue.length; frame++) {
      const packet = this.queue[0];
      const i = Math.floor(this.position), fraction = this.position - i;
      if (i >= packet.pcm.length) break;
      let next;
      if (i + 1 < packet.pcm.length) next = packet.pcm[i + 1];
      else if (this.queue[1]?.phrase === packet.phrase) next = this.queue[1].pcm[0];
      else if (packet.flags & 1) next = packet.pcm[i];
      else break; // wait for a contiguous packet rather than repeat a missing sample
      output[frame] = (packet.pcm[i] * (1 - fraction) + next * fraction) / 32768;
      this.activePhrase = packet.phrase;
      this.starving = false;
      this.position += packet.sample_rate / sampleRate;
      const consumed = Math.min(packet.pcm.length, Math.floor(this.position));
      this.latestProgress = { generation_id: packet.generation, phrase_id: packet.phrase, samples_played: packet.sample_offset + consumed, completed: false };
      if (this.position >= packet.pcm.length) {
        this.queue.shift();
        this.bufferedSamples -= packet.pcm.length;
        this.position -= packet.pcm.length;
        if (packet.flags & 1) {
          this.port.postMessage({ type: 'progress', generation_id: packet.generation, phrase_id: packet.phrase, samples_played: packet.sample_offset + packet.pcm.length, completed: true });
          this.latestProgress = null;
          this.position = 0;
          this.activePhrase = null;
          this.starving = false;
          this.reportPlaybackStats(true);
        }
      }
    }
    this.recordStarvation(output.length - frame);
    this.reportPlaybackStats();
    this.progressFrames += output.length;
    if (this.progressFrames >= sampleRate / 20 && this.latestProgress) {
      this.port.postMessage({ type: 'progress', ...this.latestProgress });
      this.progressFrames = 0;
    }
    return true;
  }
}
registerProcessor('cadence-audio', CadenceAudioProcessor);
