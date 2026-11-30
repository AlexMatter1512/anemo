<script lang="ts">
	import { onMount } from 'svelte';
	import Expand from '@lucide/svelte/icons/expand';
	import GalleryHorizontalEnd from '@lucide/svelte/icons/gallery-horizontal-end';
	import ImageIcon from '@lucide/svelte/icons/image';
	import { api, clock, readable, type Label } from '#lib/domain.js';
	import ResourceDialog from '#lib/components/ResourceDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { fishError, fishPath, trackPath, type FishBuildDetail, type FishTrack, type SaveFish, type SpeciesDecision, type TrackFrame } from './fish-workflow.js';

	type ReviewTrack = FishTrack & {
		draft_key?: string | null;
		classification_origin?: string | null;
		identification_job_id?: string | null;
		identification_crops?: string[];
		identification_candidates?: string[] | null;
		identification_model_id?: string | null;
	};
	type CropImage = { frame: number; url: string };
	type CropDraft = { evidence: string; ids: string[] };
	type DecisionDraft = { evidence: string; value: SpeciesDecision };
	type Drafts = {
		crops: Record<string, CropDraft>;
		speciesCrops: Record<string, CropDraft>;
		decisions: Record<string, DecisionDraft>;
	};

	let { build, classes, busy, save, jumpToFrame }: {
		build: Omit<FishBuildDetail, 'tracks'> & { tracks: ReviewTrack[]; track_edits_key?: string | null };
		classes: Label[];
		busy: boolean;
		save: SaveFish;
		jumpToFrame?: (frame: number) => void;
	} = $props();

	let selectedId = $state('');
	let drafts = $state<Drafts>({ crops: {}, speciesCrops: {}, decisions: {} });
	let draftsLoaded = $state(false);
	let species = $state<Record<string, string>>({});
	let approvalNames = $state<Record<string, { job: string | null; name: string }>>({});
	let speciesCandidates = $state<string | null>(null);
	let identificationIds = $state<string[]>([]);
	let identificationTrackId = $state('');
	let identificationModel = $state('bioclip-2');
	let identificationCropLimit = $state(16);
	let identificationError = $state('');
	let frameResponse = $state.raw<{ track: string; revision: number; frames: TrackFrame[] } | null>(null);
	let frameError = $state('');
	let frameRetry = $state(0);
	let selectedObservations = $state<string[]>([]);
	let moveTarget = $state('');
	let mergeOpen = $state(false);
	let mergeIds = $state<string[]>([]);
	let mergeName = $state('');
	let policy = $state<'review' | 'auto_confident' | 'auto'>('review');
	let enlargedCrop = $state<CropImage | null>(null);
	let cropError = $state(false);

	let track = $derived(build.tracks.find((candidate) => candidate.id === selectedId) ?? build.tracks[0]);
	let cropStage = $derived(build.status === 'crop_review');
	let speciesStage = $derived(build.status === 'species_review');
	let activeJobs = $derived(build.tracks.some(identifying));
	let autoLabels = $derived(policy === 'review' ? [] : build.tracks.filter((item) => item.decision === 'pending' &&
		hasProposal(item) && (policy === 'auto' || !item.uncertain)));
	let staleAutoLabels = $derived(autoLabels.some((item) => !matchesScoredCrops(item)));
	let publishable = $derived(!staleAutoLabels && (autoLabels.length > 0 || build.tracks.some((item) => item.decision === 'accepted')));
	let candidates = $derived(speciesCandidates ?? build.species_candidates?.join('\n') ?? '');
	let requestedCandidates = $derived(candidates.split(/[\n,]/).map((name) => name.trim()).filter(Boolean));
	let identifiable = $derived(build.tracks.filter(canChooseIdentification));
	let identificationTracks = $derived(build.tracks.filter((item) => identificationIds.includes(item.id)));
	let identificationTrack = $derived(identificationTracks.find((item) => item.id === identificationTrackId) ?? identificationTracks[0]);
	let chosenIdentificationCrops = $derived(identificationTrack ? selectedCrops(identificationTrack) : []);
	let readyIdentification = $derived(identificationTracks.filter((item) => speciesStage
		? selectedCrops(item).length > 0 && hasCropChanges(item)
		: canIdentify(item)));
	let loadedFrames = $derived(track?.frames ?? (frameResponse?.track === track?.id && frameResponse?.revision === build.revision
		? frameResponse.frames : undefined));
	let actualFrames = $derived(loadedFrames ?? []);
	let selectedObservationIds = $derived(new Set(selectedObservations));
	let selectedFrames = $derived(actualFrames.filter((frame) => selectedObservationIds.has(frame.observation_id)));
	let retainedSelection = $derived(selectedFrames.filter((frame) => !frame.excluded));
	let droppedSelection = $derived(selectedFrames.filter((frame) => frame.excluded));
	let allSelected = $derived(actualFrames.length > 0 && selectedFrames.length === actualFrames.length);
	let pendingSpecies = $derived(build.tracks.filter((item) => item.needs_review));
	let pendingCropChanges = $derived(speciesStage && pendingSpecies.some(hasCropChanges));
	let eligibleTracks = $derived(build.tracks.filter((item) => item.decision === 'pending' || item.decision === 'accepted'));
	let draftKey = $derived('anemo-fish-review/' + build.id);

	onMount(() => {
		try {
			const saved: Partial<Drafts> | null = JSON.parse(sessionStorage.getItem(draftKey) ?? 'null');
			if (saved) drafts = { crops: saved.crops ?? {}, speciesCrops: saved.speciesCrops ?? {}, decisions: saved.decisions ?? {} };
		} catch {
			// Browsers can disable storage without disabling review.
		}
		draftsLoaded = true;
	});

	$effect(() => {
		if (!draftsLoaded) return;
		const hasDrafts = Object.values(drafts).some((entries) => Object.keys(entries).length > 0);
		try {
			if (hasDrafts) sessionStorage.setItem(draftKey, JSON.stringify(drafts));
			else sessionStorage.removeItem(draftKey);
		} catch {
			// Browsers can disable storage without disabling review.
		}
	});

	function selectTrack(id: string) {
		selectedId = id;
		selectedObservations = [];
		moveTarget = '';
	}

	$effect(() => {
		const revision = build.revision;
		void frameRetry;
		const selected = track;
		const id = build.id;
		if (!selected || selected.frames) return;
		const controller = new AbortController();
		frameError = '';
		void api<{ frames: TrackFrame[] }>(fishPath(id) + trackPath(selected.id) + '/frames', 'GET', undefined, controller.signal)
			.then(({ frames }) => {
				if (controller.signal.aborted) return;
				frameResponse = { track: selected.id, revision, frames };
				frameError = '';
			})
			.catch((reason) => {
				if (!controller.signal.aborted) frameError = fishError(reason);
			});
		return () => controller.abort();
	});

	function cropEvidence(item: ReviewTrack) {
		return JSON.stringify([build.track_edits_key ?? null, item.selected, item.identification_job_id ?? null]);
	}

	function selectedCrops(item: ReviewTrack) {
		const available = new Set(item.candidates.map((crop) => crop.id));
		const draft = (speciesStage ? drafts.speciesCrops : drafts.crops)[item.id];
		const saved = item.selected.filter((id) => available.has(id));
		if (draft?.evidence !== cropEvidence(item) || !Array.isArray(draft.ids) || draft.ids.length > 3) return saved;
		return draft.ids.every((id) => typeof id === 'string' && available.has(id)) ? draft.ids : saved;
	}

	function toggleCrop(item: ReviewTrack, id: string) {
		const choices = speciesStage ? drafts.speciesCrops : drafts.crops;
		const selected = selectedCrops(item);
		const next = selected.includes(id) ? selected.filter((value) => value !== id) : [...selected, id];
		if (next.length > 3) return;
		if (sameChoices(item.selected, next)) delete choices[item.id];
		else choices[item.id] = { evidence: cropEvidence(item), ids: next };
	}

	function openCrop(crop: CropImage) {
		cropError = false;
		enlargedCrop = { frame: crop.frame, url: crop.url };
	}

	function thumbnail(item: ReviewTrack) {
		return (item.candidates.find((crop) => crop.id === item.selected[0]) ?? item.candidates[0] ?? item.frames?.[0])?.url;
	}

	function sameChoices(first: string[], second: string[]) {
		if (first.length !== second.length) return false;
		const choices = new Set(second);
		return first.every((id) => choices.has(id));
	}

	function identifying(item: ReviewTrack) {
		return item.identification_status === 'queued' || item.identification_status === 'running';
	}

	function hasProposal(item: ReviewTrack) {
		return item.identification_status === 'completed' && item.proposals.length > 0;
	}

	function matchesScoredCrops(item: ReviewTrack) {
		return sameChoices(item.identification_crops ?? item.selected, selectedCrops(item));
	}

	function hasCropChanges(item: ReviewTrack) {
		return !sameChoices(item.selected, selectedCrops(item));
	}

	function canChooseIdentification(item: ReviewTrack) {
		return item.decision === 'pending' && item.candidates.length > 0 && !identifying(item);
	}

	function canIdentify(item: ReviewTrack) {
		return canChooseIdentification(item) && selectedCrops(item).length > 0 &&
			(item.identification_status !== 'completed' || !matchesScoredCrops(item) ||
			(item.identification_model_id ?? 'bioclip-2') !== identificationModel ||
			!sameChoices(item.identification_candidates ?? [], requestedCandidates));
	}

	async function identify(items: ReviewTrack[]) {
		const selections = Object.fromEntries(items.filter(canIdentify).map((item) => [item.id, selectedCrops(item)]));
		const ids = Object.keys(selections);
		if (ids.length && await save('/identify', { selections, model_id: identificationModel,
			species_candidates: requestedCandidates.length ? requestedCandidates : null })) {
			for (const id of ids) delete drafts.crops[id];
			return true;
		}
		return false;
	}

	function approvalName(item: ReviewTrack) {
		const draft = approvalNames[item.id];
		return draft && draft.job === (item.identification_job_id ?? null) ? draft.name :
			item.species ?? item.proposals[0]?.name ?? '';
	}

	function saveLabel(item: ReviewTrack, action: 'approve' | 'manual', label?: string) {
		if (action === 'approve' && (!hasProposal(item) || !matchesScoredCrops(item))) return;
		const name = (label ?? (action === 'approve' ? approvalName(item) : species[item.id] ?? item.species ?? '')).trim();
		if (name) void save(trackPath(item.id) + '/decision', { action, species: name });
	}

	async function rescore(item: ReviewTrack) {
		const selected = selectedCrops(item);
		if (!selected.length || !hasCropChanges(item)) return false;
		if (await save('/crops', { selections: { [item.id]: selected }, model_id: identificationModel })) {
			delete drafts.speciesCrops[item.id];
			delete drafts.decisions[item.id];
			return true;
		}
		return false;
	}

	function openIdentification(items: ReviewTrack[]) {
		identificationIds = items.map((item) => item.id);
		identificationTrackId = identificationIds[0] ?? '';
		identificationCropLimit = 16;
		identificationError = '';
	}

	async function submitIdentification(event: SubmitEvent) {
		event.preventDefault();
		if (busy || !readyIdentification.length) return;
		identificationError = '';
		const submitted = speciesStage ? await rescore(readyIdentification[0]) : await identify(readyIdentification);
		if (submitted) identificationIds = [];
		else identificationError = 'Could not start identification. Your crop choices are still available.';
	}

	function toggleObservation(id: string) {
		selectedObservations = selectedObservations.includes(id) ? selectedObservations.filter((value) => value !== id) : [...selectedObservations, id];
	}

	function changeFrames(item: ReviewTrack, action: 'drop' | 'restore_frame') {
		const ids = (action === 'drop' ? retainedSelection : droppedSelection).map((frame) => frame.observation_id);
		if (ids.length) void save('/track-edits', { action, track_id: item.id, observation_ids: ids });
	}

	async function move(item: FishTrack) {
		if (!selectedFrames.length || !moveTarget) return;
		const moved = await save('/track-edits', {
			action: 'move', track_id: item.id, observation_ids: selectedFrames.map((frame) => frame.observation_id),
			target_track_id: moveTarget === 'new' ? null : moveTarget
		});
		if (moved) {
			selectedObservations = [];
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

	function reviewEvidence(item: ReviewTrack) {
		return item.draft_key ?? JSON.stringify(item.selected);
	}

	function review(item: ReviewTrack): SpeciesDecision {
		const draft = drafts.decisions[item.id];
		if (draft?.evidence === reviewEvidence(item) && draft.value &&
			['accepted', 'unknown', 'discarded'].includes(draft.value.decision) &&
			(draft.value.species === undefined || typeof draft.value.species === 'string')) return draft.value;
		return item.proposals[0] ? { decision: 'accepted', species: item.proposals[0].name } : { decision: 'unknown' };
	}

	function setReview(item: ReviewTrack, value: SpeciesDecision) {
		drafts.decisions[item.id] = { evidence: reviewEvidence(item), value };
	}

	async function confirmSpecies(event: SubmitEvent) {
		event.preventDefault();
		if (pendingCropChanges) return;
		if (await save('/species', { decisions: Object.fromEntries(pendingSpecies.map((item) => {
			const choice = review(item);
			return [item.id, choice.decision === 'accepted' ? { ...choice, species: choice.species?.trim() } : choice];
		})) })) drafts.decisions = {};
	}
</script>

{#snippet cropActions(crop: CropImage, timeline: boolean)}
	<div class="flex flex-wrap gap-1">
		<Button variant="ghost" size="icon-sm" aria-haspopup="dialog" aria-label={'Enlarge crop from frame ' + (crop.frame + 1)}
			title={'Enlarge crop from frame ' + (crop.frame + 1)} onclick={() => openCrop(crop)}>
			<Expand aria-hidden="true" />
		</Button>
		{#if timeline && jumpToFrame}
			<Button variant="ghost" size="icon-sm" aria-label={'Show frame ' + (crop.frame + 1) + ' in timeline'}
				title={'Show frame ' + (crop.frame + 1) + ' in timeline'} onclick={() => jumpToFrame?.(crop.frame)}>
				<GalleryHorizontalEnd aria-hidden="true" />
			</Button>
		{/if}
	</div>
{/snippet}

{#snippet evidenceCard(item: ReviewTrack, crop: FishTrack['candidates'][number], selected: string[], editable: boolean)}
	{@const chosen = selected.includes(crop.id)}
	<figure class={'w-36 shrink-0 overflow-hidden rounded-md border ' + (chosen ? 'border-ring ring-1 ring-ring' : '')}>
		<img class="aspect-video w-full bg-muted object-contain" src={crop.url} loading="lazy" alt={'Fish crop on frame ' + (crop.frame + 1)} />
		<figcaption class="grid gap-1 p-2 text-xs">
			<span>Frame {crop.frame + 1}{crop.partial ? ' · Partial' : ''}</span>
			{#if crop.prediction}<span>{crop.prediction}</span>{/if}
			{#if editable}
				<label class="flex items-center gap-1.5">
					<input type="checkbox" checked={chosen} disabled={busy || (!chosen && selected.length >= 3)}
						onchange={() => toggleCrop(item, crop.id)} />
					Use crop
				</label>
			{/if}
			{@render cropActions(crop, !editable)}
		</figcaption>
	</figure>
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
				<fieldset class="grid min-w-0 gap-2 rounded-md border p-3" disabled={busy}>
					<legend class="px-1 text-sm font-medium">Track {item.id}</legend>
					{#if item.selected.length}
						<div class="flex min-w-0 gap-2 overflow-x-auto px-1 pb-2" role="group" aria-label={'Identification evidence for track ' + item.id}>
							{#each item.candidates.filter((crop) => item.selected.includes(crop.id)) as crop (crop.id)}
								{@render evidenceCard(item, crop, item.selected, false)}
							{/each}
						</div>
					{/if}
					{#if item.candidates.length}
						<div><Button size="sm" variant="outline" aria-haspopup="dialog" onclick={() => openIdentification([item])}>Change crops and identify again</Button></div>
					{/if}
					{#if item.proposals.length}
						<div class="flex flex-wrap gap-2">
							{#each item.proposals as proposal (proposal.name)}
								<Button size="sm" variant="outline" aria-pressed={choice.decision === 'accepted' && choice.species === proposal.name}
									onclick={() => setReview(item, { decision: 'accepted', species: proposal.name })}>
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
								setReview(item, decision === 'accepted' ? { decision, species: item.proposals[0]?.name ?? '' } : { decision });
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
									oninput={(event) => setReview(item, { decision: 'accepted', species: event.currentTarget.value })} />
							</label>
						{/if}
					</div>
				</fieldset>
			{/each}
			<div class="flex flex-wrap gap-2">
				<Button type="submit" disabled={busy || pendingCropChanges}>Confirm species decisions</Button>
				<Button variant="outline" disabled={busy} onclick={() => save('/reopen-crops')}>Return to crop review</Button>
			</div>
			{#if pendingCropChanges}<p class="fish-quiet" role="status">Re-identify changed crops before confirming species decisions.</p>{/if}
		</form>
	{:else if track}
		{@const editable = cropStage && (track.decision === 'pending' || track.decision === 'accepted')}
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
		<div class="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(13rem,1fr)_minmax(0,3fr)]">
			<div class="min-w-0">
				<h3 class="mb-2 text-sm font-medium">Found tracks</h3>
				<ul class="grid max-h-80 content-start gap-1 overflow-y-auto rounded-md border p-1" aria-label="Found tracks">
					{#each build.tracks as item (item.id)}
						{@const thumb = thumbnail(item)}
						<li>
							<Button variant={item.id === track.id ? 'secondary' : 'ghost'} aria-pressed={item.id === track.id}
								class="h-auto w-full justify-start gap-2 whitespace-normal px-2 py-1.5 text-left" onclick={() => selectTrack(item.id)}>
								{#if thumb}
									<img class="h-9 w-12 shrink-0 rounded-sm bg-muted object-cover" src={thumb} loading="lazy" alt="" />
								{:else}
									<span class="grid h-9 w-12 shrink-0 place-items-center rounded-sm bg-muted text-muted-foreground"><ImageIcon aria-hidden="true" /></span>
								{/if}
								<span class="grid min-w-0 gap-0.5">
									<span class="font-medium">Track {item.id}</span>
									<span class="truncate text-xs text-muted-foreground">{item.species || readable(item.decision)}</span>
								</span>
							</Button>
						</li>
					{/each}
				</ul>
			</div>
			<div class="grid min-w-0 content-start gap-4">
				<div>
					<h3 class="font-semibold">Track {track.id}</h3>
					<p class="fish-quiet">{track.observation_count ?? actualFrames.length} observed frames</p>
				</div>
				{#if actualFrames.length}
					<div class="grid min-w-0 gap-2">
						<div class="flex flex-wrap items-center justify-between gap-2">
							<h4 class="text-sm font-medium">Observations</h4>
							{#if editable}
								<div class="flex flex-wrap items-center gap-2">
									<span class="fish-quiet" role="status">{selectedFrames.length} selected</span>
									<Button size="sm" variant="ghost" disabled={busy || allSelected}
										onclick={() => (selectedObservations = actualFrames.map((frame) => frame.observation_id))}>Select all</Button>
									<Button size="sm" variant="ghost" disabled={busy || !selectedFrames.length}
										onclick={() => (selectedObservations = [])}>Clear selection</Button>
								</div>
							{/if}
						</div>
						{#key track.id}
							<ul class="flex w-full min-w-0 gap-2 overflow-x-auto px-1 pb-2" aria-label="Track observations">
								{#each actualFrames as observation (observation.observation_id)}
									{@const selected = selectedObservationIds.has(observation.observation_id)}
									<li class={'w-36 shrink-0 overflow-hidden rounded-md border ' + (selected ? 'border-ring ring-1 ring-ring' : '')}>
										<img class="aspect-video w-full bg-muted object-contain" src={observation.url} loading="lazy"
											alt={'Track crop from frame ' + (observation.frame + 1)} />
										<div class="grid gap-1 p-2 text-xs">
											<span class="font-medium">Frame {observation.frame + 1} · {clock(observation.time)}</span>
											{#if observation.excluded}<span class="text-muted-foreground">Dropped</span>{/if}
											{#if editable}
												<label class="flex items-center gap-1.5">
													<input type="checkbox" checked={selected} disabled={busy} onchange={() => toggleObservation(observation.observation_id)} />
													Select <span class="sr-only">observation on frame {observation.frame + 1}</span>
												</label>
											{/if}
											{@render cropActions(observation, true)}
										</div>
									</li>
								{/each}
							</ul>
						{/key}
						{#if editable && selectedFrames.length}
							<div class="grid gap-2 rounded-md border p-3">
								<div class="flex flex-wrap items-end gap-2">
									<label class="grid min-w-40 gap-1 text-sm">
										Move selected observations to
										<select class="fish-field" bind:value={moveTarget} disabled={busy}>
											<option value="">Choose a track</option>
											<option value="new">A new track</option>
											{#each eligibleTracks.filter((item) => item.id !== track?.id) as item (item.id)}<option value={item.id}>Track {item.id}</option>{/each}
										</select>
									</label>
									<Button size="sm" variant="outline" disabled={busy || !moveTarget} onclick={() => track && move(track)}>Move observations</Button>
									<Button size="sm" variant="outline" disabled={busy || !retainedSelection.length}
										onclick={() => track && changeFrames(track, 'drop')}>Drop selected frames</Button>
									<Button size="sm" variant="outline" disabled={busy || !droppedSelection.length}
										onclick={() => track && changeFrames(track, 'restore_frame')}>Recover selected frames</Button>
								</div>
								<p class="text-xs text-muted-foreground">Dropping a frame excludes it from every track in this dataset. Moving a dropped observation keeps it dropped.</p>
							</div>
						{/if}
					</div>
				{:else if frameError && !loadedFrames}
					<div class="flex flex-wrap items-center gap-2">
						<p class="fish-quiet" role="status">{frameError}</p>
						<Button size="sm" variant="outline" onclick={() => (frameRetry += 1)}>Retry observations</Button>
					</div>
				{:else}
					<p class="fish-quiet" role="status">{loadedFrames ? 'No track observations available.' : 'Loading observations…'}</p>
				{/if}
				{#if cropStage}
					{#if track.decision === 'pending'}
						<div class="flex flex-wrap gap-2">
							<Button variant="outline" disabled={busy || !canChooseIdentification(track)} aria-haspopup="dialog"
								onclick={() => track && openIdentification([track])}>Identify species automatically</Button>
							<Button variant="outline" disabled={busy || !identifiable.length} aria-haspopup="dialog"
								onclick={() => openIdentification(identifiable)}>Identify pending tracks automatically</Button>
						</div>
					{/if}
					{#if track.identification_message}<p class="fish-quiet" role="status">{track.identification_message}</p>{/if}
					{#if track.identification_error}<p class="text-sm text-destructive" role="alert">{track.identification_error}</p>{/if}
					{#if hasProposal(track) && (track.decision === 'pending' || track.classification_origin === 'bioclip_review')}
						{@const matches = matchesScoredCrops(track)}
						<div class="grid gap-2">
							<h4 class="text-sm font-medium">Identification proposals</h4>
							{#each track.proposals as proposal (proposal.name)}
								<div class="flex flex-wrap items-center justify-between gap-2 rounded-md border px-2 py-1.5 text-sm">
									<div>{proposal.name}{#if proposal.common_name}<span class="fish-quiet"> · {proposal.common_name}</span>{/if} <span class="fish-quiet">· {proposal.score.toPrecision(3)}</span></div>
									<Button variant="outline" size="sm" disabled={busy || !matches} onclick={() => track && saveLabel(track, 'approve', proposal.name)}>Approve</Button>
								</div>
							{/each}
							{#if !matches}
								<p class="fish-quiet" role="status">Re-identify this track to score the selected crops before approving a species.</p>
							{:else}
								<div class="flex flex-wrap items-end gap-2">
									<label class="grid min-w-36 flex-1 gap-1 text-sm">
									Species to approve
										<Input maxlength={140} list="fish-track-classes" disabled={busy} value={approvalName(track)}
											oninput={(event) => {
												if (track) approvalNames[track.id] = { job: track.identification_job_id ?? null, name: event.currentTarget.value };
											}} />
									</label>
									<Button variant="outline" size="sm" disabled={busy || !approvalName(track).trim()}
										onclick={() => track && saveLabel(track, 'approve')}>Approve species</Button>
								</div>
							{/if}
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
				Unreviewed identification proposals
				<select class="fish-field" bind:value={policy}>
					<option value="review">Use approved labels only</option>
					<option value="auto_confident">Accept high-agreement proposals</option>
					<option value="auto">Accept leading proposals</option>
				</select>
			</label>
			<Button disabled={busy || activeJobs || !publishable} onclick={() => save('/publish', { species_review: policy })}>Publish dataset</Button>
		</div>
		{#if activeJobs}<p class="fish-quiet" role="status">Wait for active identification jobs before publishing.</p>{/if}
		{#if staleAutoLabels}<p class="fish-quiet" role="status">Re-identify tracks with changed crop selections before using their proposals automatically.</p>{/if}
	{/if}
</section>

{#if identificationTrack}
	<ResourceDialog title="Identify species automatically" close={() => (identificationIds = [])} {busy} wide>
		<form class="grid min-w-0 gap-4" onsubmit={submitIdentification}>
			<div class="grid gap-3 sm:grid-cols-2">
				<label class="grid gap-1 text-sm font-medium">
					Identification model
					<select class="fish-field" bind:value={identificationModel} disabled={busy}>
						<option value="bioclip-2">BioCLIP 2</option>
					</select>
				</label>
				{#if identificationTracks.length > 1}
					<label class="grid gap-1 text-sm font-medium">
						Track evidence
						<select class="fish-field" value={identificationTrack.id} disabled={busy} onchange={(event) => {
							identificationTrackId = event.currentTarget.value;
							identificationCropLimit = 16;
						}}>
							{#each identificationTracks as item (item.id)}
								<option value={item.id}>Track {item.id} · {selectedCrops(item).length} selected</option>
							{/each}
						</select>
					</label>
				{/if}
			</div>
			<div class="grid min-w-0 gap-2">
				<div class="flex flex-wrap items-center justify-between gap-2">
					<h3 class="text-sm font-medium">Choose up to three crops for track {identificationTrack.id}</h3>
					<span class="fish-quiet" role="status">{chosenIdentificationCrops.length} of 3 selected</span>
				</div>
				{#key identificationTrack.id}
					<ul class="flex w-full min-w-0 gap-2 overflow-x-auto px-1 pb-2" aria-label={'Crop choices for track ' + identificationTrack.id}>
						{#each identificationTrack.candidates.filter((crop, index) => index < identificationCropLimit || chosenIdentificationCrops.includes(crop.id)) as crop (crop.id)}
							<li class="shrink-0">{@render evidenceCard(identificationTrack, crop, chosenIdentificationCrops, true)}</li>
						{/each}
					</ul>
				{/key}
				<div class="flex flex-wrap gap-2">
					{#if identificationTrack.candidates.length > identificationCropLimit}
						<Button size="sm" variant="ghost" onclick={() => (identificationCropLimit += 16)}>Show more crops</Button>
					{/if}
					{#if hasCropChanges(identificationTrack)}
						<Button size="sm" variant="ghost" disabled={busy} onclick={() => {
							if (identificationTrack) delete (speciesStage ? drafts.speciesCrops : drafts.crops)[identificationTrack.id];
						}}>Reset crop choices</Button>
					{/if}
				</div>
			</div>
			{#if !speciesStage}
				<details class="rounded-md border p-3">
					<summary class="cursor-pointer text-sm font-medium">Limit candidate species</summary>
					<label class="mt-2 grid gap-1 text-sm">
						Scientific names
						<textarea class="fish-field" rows="3" placeholder="Separate names with commas or new lines" value={candidates}
							disabled={busy} oninput={(event) => (speciesCandidates = event.currentTarget.value)}></textarea>
					</label>
				</details>
			{/if}
			{#if identificationError}<p class="text-sm text-destructive" role="alert">{identificationError}</p>{/if}
			<div>
				<Button type="submit" disabled={busy || !readyIdentification.length}>
					{speciesStage ? 'Re-identify this track' : identificationTracks.length > 1 ? `Identify ${readyIdentification.length} tracks` : 'Run identification'}
				</Button>
			</div>
		</form>
	</ResourceDialog>
{/if}

{#if enlargedCrop}
	<ResourceDialog title={'Crop from frame ' + (enlargedCrop.frame + 1)} close={() => (enlargedCrop = null)} wide>
		{#if cropError}
			<p class="text-sm text-destructive" role="alert">Could not load this crop.</p>
		{:else}
			<img class="mx-auto max-h-[64vh] max-w-full rounded-md object-contain"
				src={enlargedCrop.url} alt={'Enlarged crop from frame ' + (enlargedCrop.frame + 1)}
				onerror={() => (cropError = true)} />
		{/if}
	</ResourceDialog>
{/if}
