import { describe, expect, it } from 'vitest';
import { packAudio, unpackAudio, PlaybackGuard, type AudioPacket } from '../src/lib/protocol';
const packet = (changes: Partial<AudioPacket> = {}): AudioPacket => ({ kind: 2, generation: 4, phrase: 1, sequence: 0, sample_offset: 0, sample_rate: 24000, pcm: new Int16Array([-32768, -1, 0, 32767]), flags: 0, ...changes });
describe('CVAI binary protocol', () => {
  it('uses a big-endian header and little-endian signed payload', () => {
    const buffer = packAudio(packet()), view = new DataView(buffer);
    expect(buffer.byteLength).toBe(36); expect(view.getUint32(0)).toBe(0x43564149); expect(view.getUint32(8)).toBe(4); expect(view.getInt16(28, true)).toBe(-32768);
    expect(unpackAudio(buffer)).toEqual(packet());
  });
  it('rejects malformed data and unsupported version', () => {
    expect(() => unpackAudio(new ArrayBuffer(29))).toThrow();
    const bytes = packAudio(packet()); new DataView(bytes).setUint8(4, 2); expect(() => unpackAudio(bytes)).toThrow();
  });
  it('rejects stale generations and duplicate packets after clear', () => {
    const guard = new PlaybackGuard(); expect(guard.accept(packet())).toBe(true); expect(guard.accept(packet())).toBe(false);
    guard.clear(5); expect(guard.accept(packet({ sequence: 1, sample_offset: 4 }))).toBe(false);
    expect(guard.accept(packet({ generation: 5 }))).toBe(true);
  });
  it('requires contiguous samples and forbids packets after final', () => {
    const guard = new PlaybackGuard(); expect(guard.accept(packet())).toBe(true);
    expect(guard.accept(packet({ sequence: 1, sample_offset: 8 }))).toBe(false);
    expect(guard.accept(packet({ sequence: 1, sample_offset: 4, flags: 1 }))).toBe(true);
    expect(guard.accept(packet({ sequence: 2, sample_offset: 8 }))).toBe(false);
  });
});
