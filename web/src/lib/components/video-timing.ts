export function framePositionAtTime(frames: readonly { time: number }[], time: number) {
	// Imported MP4s use a one-microsecond time base, even when adjacent frames are only one tick apart.
	const target = Math.round(time * 1_000_000);
	let first = 0;
	let last = frames.length - 1;
	while (first < last) {
		const middle = Math.ceil((first + last) / 2);
		if (Math.round(frames[middle].time * 1_000_000) <= target) first = middle;
		else last = middle - 1;
	}
	return first;
}

export function videoTimestamp(seconds: number) {
	const milliseconds = Math.max(0, Math.round(seconds * 1000));
	const wholeSeconds = Math.floor(milliseconds / 1000);
	const minutes = Math.floor(wholeSeconds / 60);
	return `${minutes}:${String(wholeSeconds % 60).padStart(2, '0')}.${String(milliseconds % 1000).padStart(3, '0')}`;
}
