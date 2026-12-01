import { ApiError, type FishBuild } from '#lib/domain.js';

export const megaFishId = 'fathomnet-megafish-yolov5s-640';

export type MotionInterval = {
	rank: number;
	start_frame: number;
	stop_frame: number;
	start: number;
	end: number;
	peak_frame: number | null;
	peak_time: number | null;
	score: number;
	selected?: boolean;
	partial?: boolean;
};

export type FishRange =
	| { scope: 'full' }
	| { scope: 'ranked'; rank: number }
	| { scope: 'range'; start_frame: number; end_frame: number };

type FrameBox = {
	track_id: string;
	box: [number, number, number, number];
	detector_label?: string;
};

export type TimelineFrame = { frame: number; time: number };
export type DetectorSample = TimelineFrame & {
	count: number;
	peak_score: number | null;
	boxes: FrameBox[];
	excluded?: boolean;
};

export type Timeline = {
	availability: 'recorded' | 'legacy' | 'pending';
	analysis: {
		duration: number;
		intervals: MotionInterval[];
		motion: MotionSignal | null;
		sampled_frames: number;
		track_count: number;
		detection_count: number;
		samples: DetectorSample[];
		chosen: TimelineFrame[];
		added_frames?: (TimelineFrame & { boxes: FrameBox[] })[];
	} | null;
};

export type MotionSignal = {
	points: { frame: number; time: number; raw: number; smoothed: number | null }[];
	baseline: number | null;
	start_threshold: number | null;
	end_threshold: number | null;
	quiet_start: number | null;
	quiet_end: number | null;
};

export type ExactFrame = DetectorSample & { sampled: boolean; added_boxes: FrameBox[] };

type Crop = { id: string; frame: number; time: number; url: string; partial: boolean; prediction?: string | null };
export type TrackFrame = {
	frame: number;
	time: number;
	url: string;
	observation_id: string;
	candidate_id: string;
	source_track_id: string;
	excluded: boolean;
};

export type SpeciesDecision = { decision: 'accepted' | 'unknown' | 'discarded'; species?: string };

export type FishTrack = {
	id: string;
	candidates: Crop[];
	selected: string[];
	proposals: { name: string; common_name?: string | null; score: number | null }[];
	species: string | null;
	decision: 'pending' | SpeciesDecision['decision'];
	needs_review: boolean;
	uncertain?: boolean;
	identification_status?: string | null;
	identification_error?: string | null;
	identification_message?: string | null;
	identification_progress?: number | null;
	kept_frames?: number[] | null;
	observation_count?: number;
	frames?: TrackFrame[];
};

export type FishBuildDetail = FishBuild & {
	workflow?: 'guided' | 'automatic';
	motion_state?: 'pending' | 'skipped' | 'completed';
	motion_reused?: boolean;
	intervals?: MotionInterval[];
	detection_runs?: {
		job_id: string;
		model_name?: string;
		start_frame: number;
		end_frame: number;
		sampled_frames: number;
		new_tracks: number;
	}[];
	species_candidates?: string[] | null;
	tracks: FishTrack[];
};

export type SaveFish = (path: string, fields?: object) => Promise<boolean>;

export function fishPath(id: string) {
	return '/fish-builds/' + encodeURIComponent(id);
}

export function trackPath(id: string) {
	return '/tracks/' + encodeURIComponent(id);
}

export function frameBounds(range: FishRange, intervals: MotionInterval[], count: number) {
	if (range.scope === 'full') return count > 0 ? { first: 0, last: count - 1 } : null;
	if (range.scope === 'ranked') {
		const interval = intervals.find((item) => item.rank === range.rank);
		return interval ? { first: interval.start_frame, last: interval.stop_frame - 1 } : null;
	}
	const first = range.start_frame;
	const last = range.end_frame;
	return Number.isInteger(first) && Number.isInteger(last) && first >= 0 && first <= last && last < count
		? { first, last }
		: null;
}

export function fishError(error: unknown) {
	const message = error instanceof Error ? error.message : String(error);
	return error instanceof ApiError && (error.status === 405 || (error.status === 404 && ['Not Found', 'Request failed (404).'].includes(message)))
		? 'Fish dataset tools are unavailable in the current API.'
		: message;
}
