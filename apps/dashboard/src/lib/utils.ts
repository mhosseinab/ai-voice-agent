import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...values: ClassValue[]) { return twMerge(clsx(values)); }
export function duration(seconds: number) { return `${Math.floor(seconds / 60).toString().padStart(2, '0')}:${Math.floor(seconds % 60).toString().padStart(2, '0')}`; }
export function money(value?: number) { return value == null ? '—' : `$${value.toFixed(value < 0.01 && value > 0 ? 4 : 3)}`; }
export function milliseconds(value?: number) { return value == null ? '—' : value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${Math.round(value)} ms`; }
export function readable(value: string) { return value.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase()); }
