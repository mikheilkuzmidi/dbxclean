import assert from 'node:assert/strict';
import test from 'node:test';
import { formatBytes, recoveryNote, selectionSize } from './review.js';

test('binary sizes use IEC units at each boundary', () => {
  assert.equal(formatBytes(0), '0 B');
  assert.equal(formatBytes(1023), '1023 B');
  assert.equal(formatBytes(1024), '1 KiB');
  assert.equal(formatBytes(1.5 * 1024 ** 2), '1.5 MiB');
  assert.equal(formatBytes(1024 ** 3), '1 GiB');
  assert.equal(formatBytes(1024 ** 4), '1 TiB');
});

test('only checked files contribute to the selection total across groups', () => {
  const groups = [
    { files: [{ path: '/keep', size: 10 }, { path: '/copy', size: 10 }] },
    { files: [{ path: '/other', size: 42 }] },
  ];
  assert.equal(selectionSize(groups, {}), 0);
  assert.equal(selectionSize(groups, { '/copy': true, '/other': true }), 52);
  assert.equal(selectionSize(groups, { '/copy': false, '/other': true }), 42);
});

test('recovery text reflects the active storage mode', () => {
  assert.match(recoveryNote(true), /does not free disk space/);
  assert.match(recoveryNote(false), /retention period/);
  assert.match(recoveryNote(false), /quota/);
});
