export function formatBytes(bytes, decimals = 2) {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB', 'EiB'];
  let index = 0;
  while (bytes >= 1024 && index < units.length - 1) {
    bytes /= 1024;
    index += 1;
  }
  return Number(bytes.toFixed(Math.max(0, decimals))) + ' ' + units[index];
}

export function selectionSize(groups, selected) {
  let bytes = 0;
  for (const group of groups) {
    for (const file of group.files) {
      if (selected[file.path]) bytes += file.size;
    }
  }
  return bytes;
}

export function recoveryNote(local) {
  return local
    ? 'Quarantined files stay on disk. Moving them does not free disk space.'
    : 'Dropbox keeps deleted files for your account’s retention period. Sizes do not measure quota changes.';
}
