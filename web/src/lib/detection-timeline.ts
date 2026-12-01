import type { Frame, Result } from '#lib/domain.js';

export type DetectionSpan = {
	startFrame: number;
	endFrame: number;
	startTime: number;
	endTime: number;
};

export type DetectionLane = {
	classId: number;
	label: string;
	spans: DetectionSpan[];
};

export function detectionLanes(
	results: readonly Result[],
	frames: readonly Frame[] = [],
	classNames: readonly string[] = []
): DetectionLane[] {
	const ordered = results.toSorted((left, right) => left.index - right.index);
	const frameEnds = new Map(frames.map((frame) => [frame.index, frame.time + frame.duration]));
	const lanes = new Map<number, DetectionLane>();
	for (const [position, { index, time, boxes }] of ordered.entries()) {
		if (!boxes.length) continue;
		const next = ordered[position + 1];
		const previous = ordered[position - 1];
		const fallbackEnd = next?.index === index + 1 ? next.time
			: previous?.index === index - 1 ? time + (time - previous.time) : time;
		const nextTime = next && next.index > index ? next.time : Infinity;
		const endTime = Math.max(time, Math.min(frameEnds.get(index) ?? fallbackEnd, nextTime));

		for (const { class_id: classId, label } of boxes) {
			let lane = lanes.get(classId);
			if (!lane) {
				lane = { classId, label, spans: [] };
				lanes.set(classId, lane);
			}
			const last = lane.spans.at(-1);
			if (last?.endFrame === index) {
				last.endTime = Math.max(last.endTime, endTime);
			} else if (last?.endFrame === index - 1 && Math.round(last.endTime * 1_000_000) >= Math.round(time * 1_000_000)) {
				// Imported presentation timestamps have one-microsecond precision.
				last.endFrame = index;
				last.endTime = endTime;
			} else {
				lane.spans.push({ startFrame: index, endFrame: index, startTime: time, endTime });
			}
		}
	}

	const labelKey = (label: string) => label.trim().toLowerCase();
	const labels = new Set(Array.from(lanes.values(), ({ label }) => labelKey(label)));
	let nextClassId = classNames.length;
	for (const [index, label] of classNames.entries()) {
		const key = labelKey(label);
		if (!key || labels.has(key)) continue;
		// A saved detection's ID and label take precedence over the model's current list.
		let classId = index;
		if (lanes.has(classId)) {
			while (lanes.has(nextClassId)) nextClassId += 1;
			classId = nextClassId++;
		}
		lanes.set(classId, { classId, label, spans: [] });
		labels.add(key);
	}
	return Array.from(lanes.values()).sort((left, right) => left.classId - right.classId);
}
