import type { Dataset, FishBuild } from '#lib/domain.js';

export type ResourceForm =
	| { type: 'merge' | 'train' | 'import' }
	| { type: 'rename' | 'delete'; dataset: Dataset }
	| { type: 'delete-build'; build: FishBuild };

export const modelGroups = [
	{ id: 'custom', name: 'Custom detectors' },
	{ id: 'base', name: 'Base models' },
	{ id: 'detection', name: 'Specialized detectors' }
] as const;

export const resourceStatusClass = (status: string) => {
	if (['completed', 'ready'].includes(status)) {
		return 'bg-blue-100 text-blue-900 dark:bg-blue-950 dark:text-blue-200';
	}
	if (status === 'failed') return 'bg-destructive/10 text-destructive';
	if (['running', 'processing', 'detecting', 'classifying', 'measuring_motion'].includes(status)) {
		return 'bg-sky-50 text-sky-800 dark:bg-sky-950 dark:text-sky-200';
	}
	return 'bg-muted text-muted-foreground';
};

export const frameCount = (count: number) =>
	`${count.toLocaleString()} ${count === 1 ? 'frame' : 'frames'}`;
