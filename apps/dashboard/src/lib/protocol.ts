export const HEADER_SIZE = 28;
export const MAX_PACKET_BYTES = 16 * 1024;
export interface AudioPacket { kind: 1 | 2; generation: number; phrase: number; sequence: number; sample_offset: number; sample_rate: number; pcm: Int16Array; flags?: number }

export function packAudio(packet: AudioPacket): ArrayBuffer {
  if (packet.pcm.length === 0 || packet.pcm.byteLength + HEADER_SIZE > MAX_PACKET_BYTES) throw new Error('Invalid audio packet size');
  const buffer = new ArrayBuffer(HEADER_SIZE + packet.pcm.byteLength);
  const view = new DataView(buffer);
  view.setUint32(0, 0x43564149, false); view.setUint8(4, 1); view.setUint8(5, packet.kind); view.setUint16(6, packet.flags ?? 0, false);
  view.setUint32(8, packet.generation, false); view.setUint32(12, packet.phrase, false); view.setUint32(16, packet.sequence, false); view.setUint32(20, packet.sample_offset, false); view.setUint32(24, packet.sample_rate, false);
  for (let i = 0; i < packet.pcm.length; i++) view.setInt16(HEADER_SIZE + i * 2, packet.pcm[i], true);
  return buffer;
}

export function unpackAudio(buffer: ArrayBuffer): AudioPacket {
  if (buffer.byteLength <= HEADER_SIZE || buffer.byteLength > MAX_PACKET_BYTES || (buffer.byteLength - HEADER_SIZE) % 2) throw new Error('Invalid audio packet size');
  const view = new DataView(buffer);
  if (view.getUint32(0, false) !== 0x43564149 || view.getUint8(4) !== 1) throw new Error('Unsupported audio protocol');
  const kind = view.getUint8(5), rate = view.getUint32(24, false), flags = view.getUint16(6, false);
  if ((kind !== 1 && kind !== 2) || rate < 8000 || rate > 96000 || flags > 1) throw new Error('Invalid audio header');
  const pcm = new Int16Array((buffer.byteLength - HEADER_SIZE) / 2);
  for (let i = 0; i < pcm.length; i++) pcm[i] = view.getInt16(HEADER_SIZE + i * 2, true);
  return { kind, generation: view.getUint32(8, false), phrase: view.getUint32(12, false), sequence: view.getUint32(16, false), sample_offset: view.getUint32(20, false), sample_rate: rate, pcm, flags };
}

/** Never reuse this guard across a reconnected audio transport. Old audio is not replayable. */
export class PlaybackGuard {
  generation = 0;
  private phrases = new Map<number, { sequence: number; offset: number; final: boolean }>();
  clear(generation: number) { if (generation < this.generation) return; this.generation = generation; this.phrases.clear(); }
  accept(packet: AudioPacket): boolean {
    if (packet.kind !== 2 || packet.generation < this.generation) return false;
    if (packet.generation > this.generation) this.clear(packet.generation);
    const prev = this.phrases.get(packet.phrase);
    if (prev && (prev.final || packet.sequence <= prev.sequence || packet.sample_offset !== prev.offset)) return false;
    if (!prev && packet.sample_offset !== 0) return false;
    this.phrases.set(packet.phrase, { sequence: packet.sequence, offset: packet.sample_offset + packet.pcm.length, final: !!(packet.flags! & 1) });
    return true;
  }
}
