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
		return 'bg-primary text-primary-foreground';
	}
	if (status === 'failed' || status === 'cancelled') return 'bg-destructive/10 text-destructive';
	if (['running', 'processing', 'detecting', 'classifying', 'measuring_motion'].includes(status)) {
		return 'border-primary/25 bg-accent text-accent-foreground';
	}
	return 'bg-muted text-muted-foreground';
};

export const frameCount = (count: number) =>
	`${count.toLocaleString()} ${count === 1 ? 'frame' : 'frames'}`;
