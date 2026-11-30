<script lang="ts">
	import Expand from '@lucide/svelte/icons/expand';
	import GalleryHorizontalEnd from '@lucide/svelte/icons/gallery-horizontal-end';
	import { api, clock, media, readable, type Label } from '#lib/domain.js';
	import ResourceDialog from '#lib/components/ResourceDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { fishError, fishPath, trackPath, type FishBuildDetail, type FishTrack, type SaveFish, type SpeciesDecision, type TrackFrame } from './fish-workflow.js';

	let { build, videoId, classes, busy, save, jumpToFrame }: {
		build: FishBuildDetail;
		videoId: string;
		classes: Label[];
		busy: boolean;
		save: SaveFish;
		jumpToFrame?: (frame: number) => void;
	} = $props();

	let selectedId = $state('');
	let cropChoices = $state<Record<string, string[]>>({});
	let species = $state<Record<string, string>>({});
	let decisions = $state<Record<string, SpeciesDecision>>({});
	let speciesCandidates = $state<string | null>(null);
	let showFrames = $state(false);
	let frameResponse = $state.raw<{ track: string; frames: TrackFrame[] } | null>(null);
	let frameError = $state('');
	let observationPosition = $state(0);
	let observationsToMove = $state<string[]>([]);
	let moveTarget = $state('');
	let mergeOpen = $state(false);
	let mergeIds = $state<string[]>([]);
	let mergeName = $state('');
	let cropLimit = $state(8);
	let policy = $state<'review' | 'auto_confident' | 'auto'>('review');
	let fullFrame = $state<number | null>(null);
	let fullFrameError = $state(false);

	let track = $derived(build.tracks.find((candidate) => candidate.id === selectedId) ?? build.tracks[0]);
	let cropStage = $derived(build.status === 'crop_review');
	let speciesStage = $derived(build.status === 'species_review');
	let activeJobs = $derived(build.tracks.some((item) => ['queued', 'running'].includes(item.identification_status ?? '')));
	let publishable = $derived(build.tracks.some((item) => item.decision === 'accepted' ||
		(policy !== 'review' && item.decision === 'pending' && item.proposals.length && (policy === 'auto' || !item.uncertain))));
	let candidates = $derived(speciesCandidates ?? build.species_candidates?.join('\n') ?? '');
	let actualFrames = $derived(track?.frames ?? (frameResponse?.track === track?.id ? frameResponse?.frames : undefined) ?? []);
	let observationIndex = $derived(Math.min(observationPosition, Math.max(0, actualFrames.length - 1)));
	let observation = $derived(actualFrames[observationIndex]);
	let currentCrops = $derived(track ? selectedCrops(track) : []);
	let visibleCrops = $derived(track?.candidates.filter((crop, index) => index < cropLimit || currentCrops.includes(crop.id)) ?? []);
	let pendingSpecies = $derived(build.tracks.filter((item) => item.needs_review));
	let eligibleTracks = $derived(build.tracks.filter((item) => item.decision === 'pending' || item.decision === 'accepted'));

	function selectTrack(id: string) {
		selectedId = id;
		observationPosition = 0;
		observationsToMove = [];
		moveTarget = '';
		cropLimit = 8;
	}

	$effect(() => {
		void build.revision;
		const selected = track;
		const id = build.id;
		if (!showFrames || !selected || selected.frames) return;
		const controller = new AbortController();
		void api<{ frames: TrackFrame[] }>(fishPath(id) + trackPath(selected.id) + '/frames', 'GET', undefined, controller.signal)
			.then(({ frames }) => {
				if (controller.signal.aborted) return;
				frameResponse = { track: selected.id, frames };
				frameError = '';
			})
			.catch((reason) => {
				if (!controller.signal.aborted) frameError = fishError(reason);
			});
		return () => controller.abort();
	});

	function selectedCrops(item: FishTrack) {
		const available = new Set(item.candidates.map((crop) => crop.id));
		return (cropChoices[item.id] ?? item.selected).filter((id) => available.has(id));
	}

	function toggleCrop(item: FishTrack, id: string) {
		const selected = selectedCrops(item);
		if (selected.includes(id)) cropChoices[item.id] = selected.filter((value) => value !== id);
		else if (selected.length < 3) cropChoices[item.id] = [...selected, id];
	}

	function openFrame(frame: number) {
		fullFrameError = false;
		fullFrame = frame;
	}

	function identify(items: FishTrack[]) {
		const names = candidates.split(/[\n,]/).map((name) => name.trim()).filter(Boolean);
		const selections = Object.fromEntries(items.filter((item) => selectedCrops(item).length).map((item) => [item.id, selectedCrops(item)]));
		if (Object.keys(selections).length) {
			void save('/identify', { selections, species_candidates: names.length ? names : null });
		}
	}

	function saveLabel(item: FishTrack, action: 'approve' | 'manual', label?: string) {
		const name = (label ?? species[item.id] ?? item.species ?? '').trim();
		if (name) void save(trackPath(item.id) + '/decision', { action, species: name });
	}

	function changeFrame(item: FishTrack, frame: TrackFrame) {
		void save('/track-edits', {
			action: frame.excluded ? 'restore_frame' : 'drop', track_id: item.id, observation_id: frame.observation_id
		});
	}

	function toggleMove(id: string) {
		observationsToMove = observationsToMove.includes(id) ? observationsToMove.filter((value) => value !== id) : [...observationsToMove, id];
	}

	async function move(item: FishTrack) {
		if (!observationsToMove.length || !moveTarget) return;
		const moved = await save('/track-edits', {
			action: 'move', track_id: item.id, observation_ids: observationsToMove,
			target_track_id: moveTarget === 'new' ? null : moveTarget
		});
		if (moved) {
			observationsToMove = [];
			moveTarget = '';
		}
	}

	function toggleMerge(id: string) {
		mergeIds = mergeIds.includes(id) ? mergeIds.filter((value) => value !== id) : [...mergeIds, id];
	}

	async function merge(event: SubmitEvent) {
		event.preventDefault();
		if (mergeIds.length < 2) return;
		const name = mergeName.trim();
		if (await save('/track-edits', { action: 'merge', track_ids: mergeIds, ...(name ? { species: name } : {}) })) {
			mergeOpen = false;
			mergeIds = [];
			mergeName = '';
		}
	}

	function review(item: FishTrack): SpeciesDecision {
		return decisions[item.id] ?? (item.proposals[0] ? { decision: 'accepted', species: item.proposals[0].name } : { decision: 'unknown' });
	}

	function confirmSpecies(event: SubmitEvent) {
		event.preventDefault();
		void save('/species', { decisions: Object.fromEntries(pendingSpecies.map((item) => {
			const choice = review(item);
			return [item.id, choice.decision === 'accepted' ? { ...choice, species: choice.species?.trim() } : choice];
		})) });
	}
</script>

{#snippet frameActions(frame: number)}
	<div class="flex flex-wrap gap-1">
		<Button variant="ghost" size="icon-sm" aria-haspopup="dialog" aria-label={'Open full frame ' + (frame + 1)}
			title={'Open full frame ' + (frame + 1)} onclick={() => openFrame(frame)}>
			<Expand aria-hidden="true" />
		</Button>
		{#if jumpToFrame}
			<Button variant="ghost" size="icon-sm" aria-label={'Show frame ' + (frame + 1) + ' in timeline'}
				title={'Show frame ' + (frame + 1) + ' in timeline'} onclick={() => jumpToFrame?.(frame)}>
				<GalleryHorizontalEnd aria-hidden="true" />
			</Button>
		{/if}
	</div>
{/snippet}

<section class="fish-panel grid gap-4">
	<header class="flex flex-wrap items-start justify-between gap-3">
		<div>
			<h2 class="font-semibold">{speciesStage ? 'Review species' : 'Fish track review'}</h2>
			<p class="fish-quiet mt-1">{build.tracks.length} tracks · {build.tracks.filter((item) => item.decision === 'accepted').length} labeled</p>
		</div>
		{#if cropStage && eligibleTracks.length > 1}
			<Button size="sm" variant="outline" disabled={busy} aria-expanded={mergeOpen} onclick={() => (mergeOpen = !mergeOpen)}>Merge tracks</Button>
		{/if}
	</header>

	<datalist id="fish-track-classes">
		{#each classes as label (label.id)}<option value={label.name}></option>{/each}
	</datalist>

	{#if speciesStage}
		<form onsubmit={confirmSpecies} class="grid gap-4">
			{#each pendingSpecies as item (item.id)}
				{@const choice = review(item)}
				<fieldset class="grid gap-2 rounded-md border p-3" disabled={busy}>
					<legend class="px-1 text-sm font-medium">Track {item.id}</legend>
					{#if item.proposals.length}
						<div class="flex flex-wrap gap-2">
							{#each item.proposals as proposal (proposal.name)}
								<Button size="sm" variant="outline" onclick={() => (decisions[item.id] = { decision: 'accepted', species: proposal.name })}>
									{proposal.name}
								</Button>
							{/each}
						</div>
					{/if}
					<div class="grid gap-2 sm:grid-cols-2">
						<label class="grid gap-1 text-sm">
							Decision
							<select class="fish-field" value={choice.decision} onchange={(event) => {
								const decision = event.currentTarget.value as SpeciesDecision['decision'];
								decisions[item.id] = decision === 'accepted' ? { decision, species: item.proposals[0]?.name ?? '' } : { decision };
							}}>
								<option value="accepted">Accept label</option>
								<option value="unknown">Unknown</option>
								<option value="discarded">Discard</option>
							</select>
						</label>
						{#if choice.decision === 'accepted'}
							<label class="grid gap-1 text-sm">
								Species name
								<Input required maxlength={140} list="fish-track-classes" value={choice.species ?? ''}
									oninput={(event) => (decisions[item.id] = { decision: 'accepted', species: event.currentTarget.value })} />
							</label>
						{/if}
					</div>
				</fieldset>
			{/each}
			<div class="flex flex-wrap gap-2">
				<Button type="submit" disabled={busy}>Confirm species decisions</Button>
				<Button variant="outline" disabled={busy} onclick={() => save('/reopen-crops')}>Return to crop review</Button>
			</div>
		</form>
	{:else if track}
		{#if mergeOpen && cropStage}
			<form class="grid gap-2 rounded-md border p-3" onsubmit={merge}>
				<h3 class="text-sm font-semibold">Select tracks to merge</h3>
				<div class="flex flex-wrap gap-3">
					{#each eligibleTracks as item (item.id)}
						<label class="flex items-center gap-1.5 text-sm">
							<input type="checkbox" checked={mergeIds.includes(item.id)} onchange={() => toggleMerge(item.id)} disabled={busy} />
							Track {item.id}{#if item.species} · {item.species}{/if}
						</label>
					{/each}
				</div>
				<label class="grid max-w-sm gap-1 text-sm">
					Species label
					<Input bind:value={mergeName} list="fish-track-classes" maxlength={140} placeholder="Keep the existing label if compatible" />
				</label>
				<div><Button type="submit" size="sm" disabled={busy || mergeIds.length < 2}>Apply merge</Button></div>
			</form>
		{/if}
		<div class="grid gap-4 lg:grid-cols-[minmax(12rem,1fr)_minmax(0,3fr)]">
			<ul class="grid max-h-96 content-start gap-1 overflow-auto pr-1" aria-label="Fish tracks">
				{#each build.tracks as item (item.id)}
					<li>
						<Button variant={item.id === track.id ? 'secondary' : 'ghost'} aria-pressed={item.id === track.id}
							class="h-auto w-full justify-between gap-2 whitespace-normal px-2 py-2 text-left" onclick={() => selectTrack(item.id)}>
							<span class="font-medium">Track {item.id}</span>
							<span class="fish-quiet">{item.species || readable(item.decision)}</span>
						</Button>
					</li>
				{/each}
			</ul>
			<div class="grid content-start gap-4">
				<div class="flex flex-wrap items-center justify-between gap-2">
					<div>
						<h3 class="font-semibold">Track {track.id}</h3>
						<p class="fish-quiet">{track.observation_count ?? actualFrames.length} observed frames</p>
					</div>
					<Button size="sm" variant="outline" aria-expanded={showFrames} onclick={() => (showFrames = !showFrames)}>{showFrames ? 'Hide observations' : 'Review observations'}</Button>
				</div>
				{#if showFrames}
					<div class="grid gap-2 rounded-md border p-3">
						{#if observation}
							<div class="flex flex-wrap items-start gap-3">
								<img class="h-28 w-40 rounded bg-slate-900 object-contain" src={observation.url} alt={'Track crop from frame ' + (observation.frame + 1)} />
								<div class="grid gap-2">
									<div class="flex flex-wrap items-center gap-2">
										<p class="text-sm font-medium">Frame {observation.frame + 1} · {clock(observation.time)}{observation.excluded ? ' · Excluded' : ''}</p>
										{@render frameActions(observation.frame)}
									</div>
									<div class="flex flex-wrap gap-1.5">
										<Button variant="outline" size="sm" disabled={observationIndex === 0} onclick={() => (observationPosition = observationIndex - 1)}>Previous</Button>
										<Button variant="outline" size="sm" disabled={observationIndex >= actualFrames.length - 1} onclick={() => (observationPosition = observationIndex + 1)}>Next</Button>
										{#if cropStage && track.decision !== 'discarded'}
											<Button variant="outline" size="sm" disabled={busy} onclick={() => observation && track && changeFrame(track, observation)}>{observation.excluded ? 'Restore frame' : 'Exclude frame'}</Button>
											{#if !observation.excluded}
												<Button variant="outline" size="sm" aria-pressed={observationsToMove.includes(observation.observation_id)}
													disabled={busy} onclick={() => observation && toggleMove(observation.observation_id)}>Select to move</Button>
											{/if}
										{/if}
									</div>
								</div>
							</div>
							<label class="grid gap-1 text-sm">
								Observation {observationIndex + 1} of {actualFrames.length}
								<input type="range" class="w-full accent-primary dark:accent-sidebar-primary" min="0" max={actualFrames.length - 1} value={observationIndex}
									oninput={(event) => (observationPosition = event.currentTarget.valueAsNumber)} />
							</label>
							{#if cropStage && observationsToMove.length}
								<div class="flex flex-wrap items-end gap-2">
									<label class="grid gap-1 text-sm">
										Move {observationsToMove.length} selected observations to
										<select class="fish-field" bind:value={moveTarget}>
											<option value="">Choose a track</option>
											<option value="new">A new track</option>
											{#each eligibleTracks.filter((item) => item.id !== track?.id) as item (item.id)}<option value={item.id}>Track {item.id}</option>{/each}
										</select>
									</label>
									<Button size="sm" variant="outline" disabled={busy || !moveTarget} onclick={() => track && move(track)}>Move observations</Button>
									<Button size="sm" variant="ghost" onclick={() => (observationsToMove = [])}>Clear selection</Button>
								</div>
							{/if}
						{:else}
							<p class="fish-quiet" role="status">{frameError || 'No track observations available.'}</p>
						{/if}
					</div>
				{/if}
				{#if visibleCrops.length}
					<div>
						<h4 class="mb-2 text-sm font-medium">{cropStage && track.decision === 'pending' ? 'Choose up to three BioCLIP crops' : 'Track crops'}</h4>
						<div class="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-4">
							{#each visibleCrops as crop (crop.id)}
								{@const chosen = currentCrops.includes(crop.id)}
								<figure class={'overflow-hidden rounded-md border ' + (chosen ? 'border-ring ring-1 ring-ring' : '')}>
									<img class="aspect-video w-full bg-slate-900 object-contain" src={crop.url} loading="lazy" alt={'Fish crop on frame ' + (crop.frame + 1)} />
									<figcaption class="grid gap-1 p-2 text-xs">
										<span>Frame {crop.frame + 1}{crop.partial ? ' · Partial' : ''}</span>
										{#if crop.prediction}<span>{crop.prediction}</span>{/if}
										{#if cropStage && track.decision === 'pending'}
											<label class="flex items-center gap-1.5">
											<input type="checkbox" checked={chosen} disabled={busy || (!chosen && currentCrops.length >= 3)}
													onchange={() => track && toggleCrop(track, crop.id)} />
												Use crop
											</label>
										{/if}
										{@render frameActions(crop.frame)}
									</figcaption>
								</figure>
							{/each}
						</div>
						{#if track.candidates.length > cropLimit}
							<Button class="mt-2" size="sm" variant="ghost" onclick={() => (cropLimit += 8)}>Show more crops</Button>
						{/if}
					</div>
				{/if}
				{#if cropStage}
					{#if track.decision === 'pending'}
						<details class="rounded-md border p-3">
							<summary class="cursor-pointer text-sm font-medium">Limit candidate species</summary>
							<label class="mt-2 grid gap-1 text-sm">
								Scientific names
								<textarea class="fish-field" rows="3" placeholder="Separate names with commas or new lines" value={candidates}
									oninput={(event) => (speciesCandidates = event.currentTarget.value)}></textarea>
							</label>
						</details>
						<div class="flex flex-wrap gap-2">
							<Button variant="outline" disabled={busy || !selectedCrops(track).length || ['queued','running'].includes(track.identification_status ?? '')}
								onclick={() => track && identify([track])}>Identify with BioCLIP</Button>
							<Button variant="outline" disabled={busy || !build.tracks.some((item) => item.decision === 'pending' && selectedCrops(item).length)}
								onclick={() => identify(build.tracks.filter((item) => item.decision === 'pending'))}>Identify pending tracks</Button>
						</div>
					{/if}
					{#if track.identification_message}<p class="fish-quiet" role="status">{track.identification_message}</p>{/if}
					{#if track.identification_error}<p class="text-sm text-destructive" role="alert">{track.identification_error}</p>{/if}
					{#if track.proposals.length && track.decision !== 'discarded'}
						<div class="grid gap-2">
							<h4 class="text-sm font-medium">BioCLIP proposals</h4>
							{#each track.proposals as proposal (proposal.name)}
								<div class="flex flex-wrap items-center justify-between gap-2 rounded-md border px-2 py-1.5 text-sm">
									<div>{proposal.name}{#if proposal.common_name}<span class="fish-quiet"> · {proposal.common_name}</span>{/if} <span class="fish-quiet">· {proposal.score.toPrecision(3)}</span></div>
									<Button variant="outline" size="sm" disabled={busy} onclick={() => track && saveLabel(track, 'approve', proposal.name)}>Approve</Button>
								</div>
							{/each}
						</div>
					{/if}
					{#if track.decision === 'discarded' || track.decision === 'unknown'}
						<div><Button variant="outline" disabled={busy} onclick={() => track && save(trackPath(track.id) + '/decision', { action: 'restore' })}>Restore track</Button></div>
					{:else}
						<div class="flex flex-wrap items-end gap-2">
							<label class="grid min-w-36 flex-1 gap-1 text-sm">
								Species or class name
								<Input list="fish-track-classes" maxlength={140} value={species[track.id] ?? track.species ?? ''}
									oninput={(event) => { if (track) species[track.id] = event.currentTarget.value; }} />
							</label>
							<Button size="sm" variant="outline" disabled={busy || !(species[track.id] ?? track.species ?? '').trim()} onclick={() => track && saveLabel(track, 'manual')}>Save manual label</Button>
							<Button size="sm" variant="destructive" disabled={busy} onclick={() => track && save(trackPath(track.id) + '/decision', { action: 'discard' })}>Discard track</Button>
						</div>
					{/if}
				{/if}
			</div>
		</div>
	{/if}

	{#if cropStage}
		<div class="flex flex-wrap items-end justify-between gap-3 border-t pt-4">
			<label class="grid min-w-52 gap-1 text-sm">
				Unreviewed BioCLIP proposals
				<select class="fish-field" bind:value={policy}>
					<option value="review">Use approved labels only</option>
					<option value="auto_confident">Accept high-agreement proposals</option>
					<option value="auto">Accept leading proposals</option>
				</select>
			</label>
			<Button disabled={busy || activeJobs || !publishable} onclick={() => save('/publish', { species_review: policy })}>Publish dataset</Button>
		</div>
		{#if activeJobs}<p class="fish-quiet" role="status">Wait for active BioCLIP jobs before publishing.</p>{/if}
	{/if}
</section>

{#if fullFrame !== null}
	<ResourceDialog title={'Full frame ' + (fullFrame + 1)} close={() => (fullFrame = null)} wide>
		{#if fullFrameError}
			<p class="text-sm text-destructive" role="alert">Could not load the full source frame.</p>
		{:else}
			<img class="mx-auto max-h-[64vh] max-w-full rounded-md object-contain"
				src={media(videoId) + '/frames/' + fullFrame} alt={'Full source image for frame ' + (fullFrame + 1)}
				onerror={() => (fullFrameError = true)} />
		{/if}
	</ResourceDialog>
{/if}
