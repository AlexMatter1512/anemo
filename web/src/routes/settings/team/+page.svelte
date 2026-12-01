<script lang="ts">
	import { onMount } from 'svelte';
	import Copy from '@lucide/svelte/icons/copy';
	import UserPlus from '@lucide/svelte/icons/user-plus';
	import { api, date, readable } from '#lib/domain.js';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import * as Table from '#lib/components/ui/table/index.js';

	type Model = { provider: string; model: string };
	type Activity = {
		id: string;
		status: string;
		project: string | null;
		created_at: string | null;
	};
	type Member = {
		id: string;
		username: string;
		role: string;
		daily_limit: number;
		used_today: number;
		enabled_models: [string, string][];
		job_count: number;
		jobs: (Activity & { kind: string })[];
		turns: (Activity & Model)[];
	};
	type Team = { members: Member[]; models: Model[]; legacy_jobs: number };
	type Invite = { invite_url: string; invite_token: string };

	const providers: Record<string, string> = { openai: 'OpenAI', gemini: 'Gemini' };
	const maxDailyLimit = 10000;
	const modelKey = (provider: string, model: string) => provider + ':' + model;

	let team = $state<Team | null>(null);
	let selectedId = $state('');
	const selectedMember = $derived(team?.members.find((member) => member.id === selectedId));
	let dailyLimit = $state<number | undefined>();
	let modelKeys = $state<string[]>([]);
	let loadError = $state('');
	let loading = $state(true);
	let saving = $state(false);
	let saved = $state(false);
	let saveError = $state('');
	let invitation = $state<Invite | null>(null);
	let creatingInvite = $state(false);
	let inviteError = $state('');
	let copyStatus = $state('');

	function selectMember(member: Member) {
		selectedId = member.id;
		dailyLimit = member.daily_limit;
		modelKeys = member.enabled_models.map(([provider, model]) => modelKey(provider, model));
		saved = false;
		saveError = '';
	}

	async function loadTeam(signal?: AbortSignal) {
		loading = true;
		loadError = '';
		try {
			team = await api<Team>('/settings/team', 'GET', undefined, signal);
			const member = team.members.find((member) => member.id === selectedId) ?? team.members[0];
			if (member) selectMember(member);
		} catch (error) {
			if (!signal?.aborted) loadError = error instanceof Error ? error.message : 'Could not load the team.';
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		const controller = new AbortController();
		void loadTeam(controller.signal);
		return () => controller.abort();
	});

	async function saveAccess(event: SubmitEvent) {
		event.preventDefault();
		const member = selectedMember;
		const limit = dailyLimit;
		if (!team || !member || limit === undefined || saving) return;
		const enabledModels = team.models.filter(({ provider, model }) => modelKeys.includes(modelKey(provider, model)));
		saving = true;
		saved = false;
		saveError = '';
		try {
			await api('/settings/team/' + encodeURIComponent(member.id), 'POST', {
				daily_limit: limit,
				enabled_models: enabledModels,
			});
			member.daily_limit = limit;
			member.enabled_models = enabledModels.map(({ provider, model }) => [provider, model]);
			saved = true;
		} catch (error) {
			saveError = error instanceof Error ? error.message : 'Could not save agent access.';
		} finally {
			saving = false;
		}
	}

	async function createInvite() {
		creatingInvite = true;
		inviteError = '';
		copyStatus = '';
		try {
			invitation = await api<Invite>('/settings/team/invitations', 'POST');
		} catch (error) {
			inviteError = error instanceof Error ? error.message : 'Could not create an invitation.';
		} finally {
			creatingInvite = false;
		}
	}

	async function copyInvite(value: string, label: string) {
		try {
			await navigator.clipboard.writeText(value);
			copyStatus = label + ' copied.';
		} catch {
			copyStatus = 'Select the value to copy it manually.';
		}
	}
</script>

<svelte:head>
	<title>Team settings | Anemo Studio</title>
</svelte:head>

<section class="grid min-w-0 gap-5">
	<header class="flex flex-wrap items-start justify-between gap-3">
		<div>
			<h1 class="text-3xl font-semibold tracking-tight">Team</h1>
			<p class="mt-1.5 text-sm text-muted-foreground">Manage invitations, model access, and daily request limits.</p>
		</div>
		<Button onclick={createInvite} disabled={loading || !team || creatingInvite}>
			<UserPlus aria-hidden="true" />
			{creatingInvite ? 'Creating…' : 'Create invitation'}
		</Button>
	</header>

	{#if inviteError}
		<p role="alert" class="rounded-md border border-destructive/25 bg-destructive/5 px-4 py-3 text-sm text-destructive">{inviteError}</p>
	{/if}

	{#if invitation}
		<Card.Root>
			<Card.Header>
				<Card.Title>Invitation</Card.Title>
				<Card.Description>Share the link or token with one person. It expires in 24 hours.</Card.Description>
			</Card.Header>
			<Card.Content class="grid gap-3">
				<div class="grid gap-1.5">
					<label class="text-sm font-medium" for="invite-link">Invite link</label>
					<div class="flex min-w-0 gap-2">
						<Input id="invite-link" value={invitation.invite_url} readonly />
						<Button variant="outline" aria-label="Copy invite link"
							onclick={() => invitation && copyInvite(invitation.invite_url, 'Invite link')}>
							<Copy aria-hidden="true" /> Copy
						</Button>
					</div>
				</div>
				<div class="grid gap-1.5">
					<label class="text-sm font-medium" for="invite-token">Invite token</label>
					<div class="flex min-w-0 gap-2">
						<Input id="invite-token" value={invitation.invite_token} readonly />
						<Button variant="outline" aria-label="Copy invite token"
							onclick={() => invitation && copyInvite(invitation.invite_token, 'Invite token')}>
							<Copy aria-hidden="true" /> Copy
						</Button>
					</div>
				</div>
				<p role="status" class="text-sm text-muted-foreground">{copyStatus}</p>
			</Card.Content>
		</Card.Root>
	{/if}

	{#if loading}
		<Card.Root size="sm"><Card.Content><p role="status" class="text-sm text-muted-foreground">Loading team…</p></Card.Content></Card.Root>
	{:else if loadError}
		<Card.Root size="sm">
			<Card.Content class="flex flex-wrap items-center justify-between gap-3">
				<p role="alert" class="text-sm text-destructive">{loadError}</p>
				<Button variant="outline" size="sm" onclick={() => loadTeam()}>Retry</Button>
			</Card.Content>
		</Card.Root>
	{:else if team}
		<div class="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(11rem,1fr)_minmax(0,2fr)]">
			<Card.Root size="sm">
				<Card.Header>
					<Card.Title>Members</Card.Title>
				</Card.Header>
				<Card.Content>
					{#if team.members.length}
						<ul class="grid gap-1">
							{#each team.members as member (member.id)}
								<li>
									<Button
										variant={member.id === selectedId ? 'secondary' : 'ghost'}
										class="h-auto min-h-9 w-full justify-between gap-2 px-2.5 py-1.5 text-left whitespace-normal"
										aria-pressed={member.id === selectedId}
										disabled={saving}
										onclick={() => selectMember(member)}
									>
										<span class="min-w-0 wrap-anywhere">{member.username}</span>
										{#if member.role === 'admin'}<Badge variant="outline">Admin</Badge>{/if}
									</Button>
								</li>
							{/each}
						</ul>
					{:else}
						<p class="text-sm text-muted-foreground">No members.</p>
					{/if}
				</Card.Content>
			</Card.Root>

			{#if selectedMember}
				<div class="grid min-w-0 gap-4">
					<Card.Root>
						<Card.Header>
							<Card.Title class="wrap-anywhere">{selectedMember.username}</Card.Title>
							<Card.Description>
								{selectedMember.job_count} {selectedMember.job_count === 1 ? 'video job' : 'video jobs'} ·
								{selectedMember.used_today} of {selectedMember.daily_limit} agent requests used today
							</Card.Description>
						</Card.Header>
						<Card.Content>
							<form class="grid gap-4" onsubmit={saveAccess} oninput={() => saved = false}>
								<div class="grid max-w-60 gap-1.5">
									<label class="text-sm font-medium" for="daily-limit">Daily agent request limit</label>
									<Input id="daily-limit" type="number" min={0} max={maxDailyLimit} step={1}
										bind:value={dailyLimit} disabled={saving} required aria-describedby="daily-limit-hint" />
									<p id="daily-limit-hint" class="text-xs text-muted-foreground">Resets at midnight UTC.</p>
								</div>
								<fieldset disabled={saving} class="min-w-0">
									<legend class="mb-1.5 text-sm font-medium">Allowed models</legend>
									{#if team.models.length}
										<div class="divide-y overflow-hidden rounded-md border">
											{#each team.models as model (modelKey(model.provider, model.model))}
												<label class="flex min-w-0 cursor-pointer items-center gap-2.5 px-3 py-2 text-sm hover:bg-muted/50">
													<input type="checkbox" class="size-4 shrink-0 accent-primary"
														value={modelKey(model.provider, model.model)} bind:group={modelKeys} />
													<span class="min-w-0 flex-1 wrap-anywhere">{model.model}</span>
													<Badge variant="outline">{providers[model.provider] ?? model.provider}</Badge>
												</label>
											{/each}
										</div>
									{:else}
										<p class="rounded-md border bg-muted/30 px-3 py-2.5 text-sm text-muted-foreground">
											Add models in Agent providers to grant access here.
										</p>
									{/if}
								</fieldset>
								{#if saveError}<p role="alert" class="text-sm text-destructive">{saveError}</p>{/if}
								<div class="flex flex-wrap items-center gap-3">
									<Button type="submit" disabled={saving || dailyLimit === undefined}>
										{saving ? 'Saving…' : 'Save access'}
									</Button>
									{#if saved}<p role="status" class="text-sm text-muted-foreground">Access saved.</p>{/if}
								</div>
							</form>
						</Card.Content>
					</Card.Root>

					<Card.Root class="min-w-0 gap-0 overflow-hidden py-0">
						<Card.Header class="px-4 py-3.5 sm:px-5">
							<Card.Title>Recent video jobs</Card.Title>
						</Card.Header>
						{@render activityTable(selectedMember.jobs.map((job) => ({ ...job, label: readable(job.kind) })), 'Job')}
						{#if team.legacy_jobs}
							<p class="border-t px-4 py-2.5 text-xs text-muted-foreground sm:px-5">
								{team.legacy_jobs} {team.legacy_jobs === 1 ? 'older job has' : 'older jobs have'} no recorded user.
							</p>
						{/if}
					</Card.Root>

					<Card.Root class="min-w-0 gap-0 overflow-hidden py-0">
						<Card.Header class="px-4 py-3.5 sm:px-5">
							<Card.Title>Recent agent requests</Card.Title>
						</Card.Header>
						{@render activityTable(
							selectedMember.turns.map((turn) => ({
								...turn,
								label: (providers[turn.provider] ?? turn.provider) + ' · ' + turn.model,
							})),
							'Model',
						)}
					</Card.Root>
				</div>
			{/if}
		</div>
	{/if}
</section>

{#snippet activityTable(items: (Activity & { label: string })[], label: string)}
	{#if items.length}
		<Table.Root class="min-w-76 border-t" aria-label={label === 'Job' ? 'Recent video jobs' : 'Recent agent requests'}>
			<Table.Header class="bg-muted/50">
				<Table.Row>
					<Table.Head scope="col" class="px-4 sm:px-5">{label}</Table.Head>
					<Table.Head scope="col">Status</Table.Head>
					<Table.Head scope="col" class="px-4 text-right sm:px-5">Created</Table.Head>
				</Table.Row>
			</Table.Header>
			<Table.Body>
				{#each items as item (item.id)}
					<Table.Row>
						<Table.Cell class="px-4 py-2.5 whitespace-normal wrap-anywhere sm:px-5">
							<p class="font-medium">{item.label}</p>
							{#if item.project}<p class="text-xs text-muted-foreground">{item.project}</p>{/if}
						</Table.Cell>
						<Table.Cell>
							<Badge variant={item.status === 'failed' ? 'destructive' : 'secondary'}>{readable(item.status)}</Badge>
						</Table.Cell>
						<Table.Cell class="px-4 text-right text-xs text-muted-foreground sm:px-5">{date(item.created_at)}</Table.Cell>
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
	{:else}
		<p class="border-t px-4 py-4 text-sm text-muted-foreground sm:px-5">
			{label === 'Job' ? 'No recent video jobs.' : 'No recent agent requests.'}
		</p>
	{/if}
{/snippet}
