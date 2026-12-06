import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const source = readFileSync(new URL('../public/audio-worklet.js', import.meta.url), 'utf8');
function worklet(rate = 48000) {
  const messages = [];
  class Base { constructor() { this.port = { onmessage: null, postMessage: data => messages.push(data) }; } }
  let Processor;
  new Function('AudioWorkletProcessor', 'sampleRate', 'registerProcessor', source)(Base, rate, (_, value) => { Processor = value; });
  const processor = new Processor();
  return { processor, messages, send: data => processor.port.onmessage({ data }), render: input => { const out = new Float32Array(128); processor.process(input ? [[input]] : [[]], [[out]]); return out; } };
}

describe('AudioWorklet signal path', () => {
  it('captures mono PCM16 at 16 kHz from 48 kHz, in 20ms packets', () => {
    const w = worklet(); w.send({ type: 'capture', enabled: true });
    for (let block = 0; block < 375; block++) w.render(Float32Array.from({ length: 128 }, (_, i) => Math.sin(2 * Math.PI * 1000 * (block * 128 + i) / 48000) * 0.5));
    const packets = w.messages.filter(m => m.type === 'capture');
    expect(packets).toHaveLength(49); // 1 s minus filter lookahead and incomplete 20ms packet
    expect(packets.every(p => p.pcm.length === 320)).toBe(true);
    const samples = packets.flatMap(p => [...p.pcm]);
    const rms = Math.sqrt(samples.reduce((sum, n) => sum + (n / 32768) ** 2, 0) / samples.length);
    expect(rms).toBeGreaterThan(0.34); expect(rms).toBeLessThan(0.36);
  });
  it('filters high-frequency input before downsampling', () => {
    const w = worklet(); w.send({ type: 'capture', enabled: true });
    for (let block = 0; block < 150; block++) w.render(Float32Array.from({ length: 128 }, (_, i) => Math.sin(2 * Math.PI * 12000 * (block * 128 + i) / 48000)));
    const samples = w.messages.filter(m => m.type === 'capture').slice(1).flatMap(p => [...p.pcm]);
    expect(Math.sqrt(samples.reduce((sum, n) => sum + (n / 32768) ** 2, 0) / samples.length)).toBeLessThan(0.005);
  });
  it('reports real rendered completion and rejects old generations after clear', () => {
    const w = worklet();
    const packet = { type: 'audio', generation: 2, phrase: 1, sequence: 0, sample_offset: 0, sample_rate: 24000, pcm: new Int16Array(240).fill(8192), flags: 1 };
    w.send(packet);
    expect(w.messages.filter(m => m.type === 'progress')).toHaveLength(0);
    const output = [];
    for (let i = 0; i < 4; i++) output.push(...w.render());
    expect(output.filter(n => n !== 0)).toHaveLength(480); // 10 ms at 48 kHz
    expect(w.messages.some(m => m.type === 'progress' && m.completed && m.samples_played === 240)).toBe(true);
    w.send({ type: 'clear', generation: 3 }); w.send(packet);
    expect([...w.render()].every(n => n === 0)).toBe(true);
  });
  it('caps the queue and signals overflow instead of silently dropping words', () => {
    const w = worklet();
    w.send({ type: 'audio', generation: 1, phrase: 1, sample_rate: 24000, pcm: new Int16Array(48001) });
    expect(w.messages.some(m => m.type === 'overflow')).toBe(true);
    expect([...w.render()].every(n => n === 0)).toBe(true);
  });
  it('does not count idle, initial buffering or completed phrase gaps as underruns', () => {
    const w = worklet();
    for (let block = 0; block < 500; block++) w.render();
    w.send({ type: 'audio', generation: 1, phrase: 1, sample_offset: 0, sample_rate: 48000, pcm: new Int16Array(240).fill(8192), flags: 0 });
    for (let block = 0; block < 500; block++) expect([...w.render()].every(n => n === 0)).toBe(true);
    expect(w.messages.filter(m => m.type === 'playback.stats')).toHaveLength(0);
    w.send({ type: 'audio', generation: 1, phrase: 1, sample_offset: 240, sample_rate: 48000, pcm: new Int16Array(2).fill(8192), flags: 1 });
    for (let block = 0; block < 500; block++) w.render();
    expect(w.messages.filter(m => m.type === 'playback.stats')).toEqual([
      { type: 'playback.stats', generation_id: 1, underrun_events: 0, underrun_frames: 0, sample_rate: 48000 },
    ]);
    expect(w.messages.some(m => m.type === 'progress' && m.completed && m.samples_played === 242)).toBe(true);
  });
  it('counts only zero-fill after an unfinished phrase starts and limits periodic reports', () => {
    const w = worklet();
    w.send({ type: 'audio', generation: 1, phrase: 1, sample_offset: 0, sample_rate: 48000, pcm: new Int16Array(5760).fill(8192), flags: 0 });
    const rendered = [];
    for (let block = 0; block < 45; block++) rendered.push(...w.render());
    // The existing interpolator waits for the next packet before its final source sample.
    expect(rendered.filter(n => n !== 0)).toHaveLength(5759);
    expect(w.processor.underrunEvents).toBe(1);
    expect(w.processor.underrunFrames).toBe(1);
    for (let block = 45; block < 375; block++) w.render();
    let stats = w.messages.filter(m => m.type === 'playback.stats');
    expect(stats).toEqual([
      { type: 'playback.stats', generation_id: 1, underrun_events: 1, underrun_frames: 42241, sample_rate: 48000 },
    ]);
    for (let block = 0; block < 374; block++) w.render();
    expect(w.messages.filter(m => m.type === 'playback.stats')).toHaveLength(1);
    w.send({ type: 'audio', generation: 1, phrase: 1, sample_offset: 5760, sample_rate: 48000, pcm: new Int16Array(2).fill(8192), flags: 1 });
    const finalOutput = w.render();
    expect([...finalOutput].filter(n => n !== 0)).toHaveLength(3);
    stats = w.messages.filter(m => m.type === 'playback.stats');
    expect(stats).toHaveLength(2); // EOF may flush before the next periodic second.
    expect(stats[1].underrun_events).toBe(1);
    expect(stats[1].underrun_frames).toBe(42241 + 374 * 128);
    for (let block = 0; block < 500; block++) w.render();
    expect(w.messages.filter(m => m.type === 'playback.stats')).toHaveLength(2);
  });
  it('resets starvation counters on clear and rejects old-generation telemetry', () => {
    const w = worklet();
    w.send({ type: 'audio', generation: 1, phrase: 1, sample_offset: 0, sample_rate: 48000, pcm: new Int16Array(5760).fill(8192), flags: 0 });
    for (let block = 0; block < 46; block++) w.render();
    expect(w.processor.underrunFrames).toBe(129);
    w.send({ type: 'clear', generation: 2 });
    expect(w.processor.underrunFrames).toBe(0);
    w.send({ type: 'audio', generation: 1, phrase: 1, sample_offset: 5760, sample_rate: 48000, pcm: new Int16Array(2).fill(8192), flags: 1 });
    for (let block = 0; block < 500; block++) w.render();
    expect(w.messages.filter(m => m.type === 'playback.stats')).toHaveLength(0);
    w.send({ type: 'audio', generation: 2, phrase: 1, sample_offset: 0, sample_rate: 48000, pcm: new Int16Array(240).fill(8192), flags: 1 });
    w.render(); w.render();
    expect(w.messages.filter(m => m.type === 'playback.stats')).toEqual([
      { type: 'playback.stats', generation_id: 2, underrun_events: 0, underrun_frames: 0, sample_rate: 48000 },
    ]);
  });
});
