<script lang="ts">
	import { onMount, tick, untrack } from 'svelte';
	import SvelteMarkdown, { buildUnsupportedHTML, excludeRenderersOnly } from '@humanspeak/svelte-markdown';
	import ArrowUpRight from '@lucide/svelte/icons/arrow-up-right';
	import Send from '@lucide/svelte/icons/send';
	import { Button } from '#lib/components/ui/button/index.js';
	import { frameHref, getAgentChat, modelKey, providerName } from '#lib/agent-chat.svelte.js';
	import { clock } from '#lib/domain.js';

	let { compact = false, changeProject }: {
		compact?: boolean;
		changeProject: (id: string) => void;
	} = $props();

	const chat = getAgentChat();
	const project = $derived(chat.projects.find(({ id }) => id === chat.projectId));
	const conversation = $derived(project && chat.conversation(project.id));
	const model = $derived(chat.models.find((entry) => modelKey(entry) === chat.modelId));
	const remaining = $derived(Math.max(0, chat.dailyLimit - chat.usedToday));
	const markdownRenderers = {
		...excludeRenderersOnly(['image', 'link']),
		html: buildUnsupportedHTML()
	};
	const selectClass = 'h-9 w-full min-w-0 rounded-md border bg-background px-2.5 text-sm focus-visible:outline-2 focus-visible:outline-ring dark:bg-input/30';
	let history = $state<HTMLDivElement>();

	onMount(() => { void chat.refreshCatalog(); });

	$effect(() => {
		const active = conversation;
		untrack(() => { void active?.load(); });
	});

	$effect(() => {
		const active = conversation;
		if (!active || active.sending || !active.turns.some((turn) => turn.status === 'running')) return;
		const timer = setInterval(() => { void active.load(true); }, 2000);
		return () => clearInterval(timer);
	});

	$effect(() => {
		const element = history;
		const active = conversation;
		void active?.turns;
		void active?.sending;
		if (element) void tick().then(() => { element.scrollTop = element.scrollHeight; });
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!conversation?.loaded || !model || remaining === 0 || conversation.loading) return;
		await conversation.send(model);
		void chat.refreshCatalog();
	}
</script>

<div class="grid min-h-0 min-w-0 gap-4">
	<div class={compact ? 'grid gap-3' : 'grid gap-3 sm:grid-cols-2'}>
		<label class="grid min-w-0 gap-1.5 text-sm font-medium">
			Project
			<select
				class={selectClass}
				value={project?.id ?? ''}
				onchange={(event) => changeProject(event.currentTarget.value)}
				disabled={!chat.projects.length}
			>
				<option value="" disabled>{chat.loaded ? 'Select project' : 'Loading projects…'}</option>
				{#each chat.projects as entry (entry.id)}
					<option value={entry.id}>{entry.name}</option>
				{/each}
			</select>
		</label>
		<label class="grid min-w-0 gap-1.5 text-sm font-medium">
			Model
			<select class={selectClass} bind:value={chat.modelId} disabled={!chat.models.length}>
				{#if !chat.models.length}
					<option value="">{chat.loaded ? 'No model available' : 'Loading models…'}</option>
				{/if}
				{#each chat.models as entry (modelKey(entry))}
					<option value={modelKey(entry)}>{providerName[entry.provider]} · {entry.model}</option>
				{/each}
			</select>
		</label>
	</div>

	{#if chat.projectError || chat.modelError}
		<div class="flex flex-wrap items-center gap-2 text-sm">
			<p role="alert" class="text-destructive">{chat.projectError || chat.modelError}</p>
			<Button size="sm" variant="outline" onclick={() => chat.refreshCatalog()}>Retry</Button>
		</div>
	{:else if chat.loaded && !chat.models.length}
		<p class="text-sm text-muted-foreground">Ask your admin to enable an agent model for your account.</p>
	{/if}

	{#if chat.loaded && !chat.projects.length && !chat.projectError}
		<p class="text-sm text-muted-foreground">Create a project to start a conversation.</p>
	{:else if project && conversation}
		<div
			bind:this={history}
			role="log"
			aria-label="Agent conversation"
			class={`min-h-24 space-y-4 overflow-y-auto overscroll-contain rounded-lg border bg-muted/25 p-3 sm:p-4 ${compact ? 'max-h-[min(17rem,31dvh)]' : 'max-h-[min(38rem,60dvh)]'}`}
		>
			{#each conversation.turns as turn (turn.id)}
				<div class="space-y-2.5">
					<p class="ml-auto w-fit max-w-[90%] whitespace-pre-wrap rounded-xl bg-primary/10 px-3 py-2 text-sm wrap-break-word">
						{turn.prompt}
					</p>
					<div class="rounded-xl border bg-card px-3 py-2.5 text-sm">
						<p class="mb-1.5 text-xs font-medium text-muted-foreground">{providerName[turn.provider]} · {turn.model}</p>
						{#if turn.status === 'complete'}
							<div class="agent-markdown wrap-break-word">
								<SvelteMarkdown source={turn.answer} renderers={markdownRenderers} sanitizeUrl={() => ''} />
							</div>
							{#if turn.citations.length}
								<ul class="mt-3 flex flex-wrap gap-1.5" aria-label="Video references">
									{#each turn.citations as citation, index (index)}
										{@const href = frameHref(citation, project.id)}
										{#if href}
											<li>
												<a class="inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs text-primary hover:underline" {href}>
													<span>{citation.video_name} · {clock(citation.timestamp)} · Frame {citation.frame + 1}</span>
													<ArrowUpRight class="size-3 shrink-0" aria-hidden="true" />
												</a>
											</li>
										{/if}
									{/each}
								</ul>
							{/if}
						{:else}
							<p class="text-muted-foreground">{turn.status === 'running' ? 'Working on this question…' : turn.answer || 'This request failed.'}</p>
						{/if}
					</div>
				</div>
			{:else}
				<p class="text-sm text-muted-foreground">{conversation.loading ? 'Loading conversation…' : 'Ask a question about this project’s videos.'}</p>
			{/each}
			{#if conversation.sending}<p role="status" class="text-sm text-muted-foreground">Working on your question…</p>{/if}
		</div>
		{#if conversation.historyError}
			<div class="flex flex-wrap items-center gap-2 text-sm">
				<p role="alert" class="text-destructive">{conversation.historyError}</p>
				<Button size="sm" variant="outline" onclick={() => conversation?.load()}>Retry history</Button>
			</div>
		{/if}
		<form class="grid gap-2" onsubmit={submit}>
			<label class="grid gap-1.5 text-sm font-medium">
				Your question
				<textarea
					bind:value={conversation.draft}
					rows={compact ? 2 : 3}
					maxlength={4000}
					placeholder="When did an octopus show up?"
					class="w-full resize-y rounded-md border bg-background px-2.5 py-2 text-sm font-normal focus-visible:outline-2 focus-visible:outline-ring dark:bg-input/30"
				></textarea>
			</label>
			{#if conversation.sendError}<p role="alert" class="text-sm text-destructive">{conversation.sendError}</p>{/if}
			<div class="flex flex-wrap items-center justify-between gap-2">
				{#if model}
					<p class="text-xs text-muted-foreground">
						{chat.dailyLimit === 0 ? 'Agent requests are disabled for your account.' : `${remaining} of ${chat.dailyLimit} requests left today.`}
					</p>
				{/if}
				<Button
					type="submit"
					size="sm"
					class="ml-auto"
					disabled={!conversation.loaded || conversation.loading || conversation.sending || !conversation.draft.trim() || !model || remaining === 0}
				>
					<Send aria-hidden="true" />
					Send
				</Button>
			</div>
			{#if model}
				<p class="text-xs text-muted-foreground">The selected provider may receive project details and frames needed to answer.</p>
			{/if}
		</form>
	{/if}
</div>

<style>
	.agent-markdown :global(p + p) { margin-top: .5em; }
	.agent-markdown :global(ul) { list-style: disc; padding-inline-start: 1.4em; }
	.agent-markdown :global(ol) { list-style: decimal; padding-inline-start: 1.4em; }
	.agent-markdown :global(h1),
	.agent-markdown :global(h2),
	.agent-markdown :global(h3) { font-weight: 600; }
	.agent-markdown :global(pre) { overflow-x: auto; }
	.agent-markdown :global(table) { display: block; overflow-x: auto; }
	.agent-markdown :global(td),
	.agent-markdown :global(th) { border: 1px solid var(--border); padding: .2em .5em; }
</style>
