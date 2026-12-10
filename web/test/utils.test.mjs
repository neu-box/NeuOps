import assert from 'node:assert/strict'
import { formatTime, formatTimeShort } from '../src/utils.js'

process.env.TZ = 'UTC'
const iso = '2026-12-10T11:57:44Z'
const milliseconds = Date.parse(iso)
for (const input of [iso, '2026-12-10T19:57:44+08:00', milliseconds / 1000,
  String(milliseconds / 1000), milliseconds, String(milliseconds)]) {
  assert.equal(formatTime(input), '2026-12-10 11:57:44')
  assert.equal(formatTimeShort(input), '12-10 11:57')
}
for (const input of [null, undefined, '', '  ', NaN, Infinity, 'bad date', {}, true]) {
  assert.equal(formatTime(input), '—')
  assert.equal(formatTimeShort(input), '—')
}
assert.equal(formatTime(0), '1970-01-01 00:00:00')
console.log('Date formatting: timestamp/ISO/timezone/invalid-input checks passed')
