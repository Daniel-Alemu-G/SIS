import { expect, it } from 'vitest';
import { distance, measurement, rampColour, rangeWindow, scoreClass } from './format';

it('classifies the displayed 0–100 number and preserves real zeroes', () => {
  const thresholds = [25, 50, 70, 85];
  expect(scoreClass(0.24, thresholds)).toBe('Very low');
  expect(scoreClass(0.249, thresholds)).toBe('Low');
  expect(scoreClass(0.72, thresholds)).toBe('Good');
  expect(measurement(0, 'mm')).toBe('0 mm');
  expect(measurement(null, 'mm')).toBe('– No data');
  expect(measurement(Number.NaN, 'mm')).toBe('– No data');
  expect(distance(0.18)).toBe('0.2 km');
  expect(distance(10.59)).toBe('11 km');
});

it('places markers linearly and never invents a high zone on open-ended thresholds', () => {
  const ph = rangeWindow({ a: 4, idealMin: 6, c: 7, idealMax: 7, d: 9 });
  expect(ph?.percent(5)).toBe(20);
  expect(ph?.percent(11)).toBe(100);
  expect(ph?.idealStart).toBe(40);
  expect(ph?.idealEnd).toBe(60);
  const up = rangeWindow({ a: 0.05, idealMin: 0.2 });
  expect(up?.hasHigh).toBe(false);
  expect(up?.percent(0.2)).toBeCloseTo(50);
  const down = rangeWindow({ a: 5, b: 10, idealMax: 5 });
  expect(down?.hasLow).toBe(false);
  expect(down?.percent(5)).toBe(50);
});

it('interpolates the server ramp in RGB like the tile renderer', () => {
  expect(rampColour([[0, '#000000'], [1, '#ffffff']], 0.5)).toBe('rgb(128, 128, 128)');
});
