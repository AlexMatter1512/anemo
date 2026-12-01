<script lang="ts">
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import type { AgentActivity } from '#lib/agent-chat.svelte.js';
	import { readable } from '#lib/domain.js';

	let { activity, running }: { activity?: AgentActivity; running: boolean } = $props();

	const thinking = $derived(activity?.thinking ?? []);
	const tools = $derived(activity?.tools ?? []);
	const activeTools = $derived(running ? tools.filter(({ status }) => status === 'running').length : 0);
	const summaryClass = 'flex w-fit cursor-pointer list-none items-center gap-1.5 rounded px-1 py-1 text-xs focus-visible:outline-2 focus-visible:outline-ring [&::-webkit-details-marker]:hidden';
	const iconClass = 'size-3 shrink-0 text-muted-foreground motion-safe:transition-transform group-open:rotate-90';
</script>

{#if running || thinking.length || tools.length}
	<div class="space-y-0.5 pb-1">
		{#if running || thinking.length}
			<details class="group">
				<summary class={summaryClass}>
					<ChevronRight class={iconClass} aria-hidden="true" />
					<span class="font-medium">Thinking</span>
					<span class="text-muted-foreground">
						{running ? (thinking.length ? 'In progress' : 'Waiting') : `${thinking.length} ${thinking.length === 1 ? 'update' : 'updates'}`}
					</span>
				</summary>
				<div class="ml-2.5 space-y-1.5 border-l pl-3 text-xs leading-relaxed text-muted-foreground">
					{#each thinking as note, index (index)}
						<p class="whitespace-pre-wrap wrap-break-word">{note}</p>
					{:else}
						<p>Waiting for a progress update…</p>
					{/each}
				</div>
			</details>
		{/if}

		{#if running || tools.length}
			<details class="group">
				<summary class={summaryClass}>
					<ChevronRight class={iconClass} aria-hidden="true" />
					<span class="font-medium">Tool activity</span>
					<span class="text-muted-foreground">
						{#if activeTools}
							{activeTools} running
						{:else if tools.length}
							{tools.length} {tools.length === 1 ? 'call' : 'calls'}
						{:else}
							Waiting
						{/if}
					</span>
				</summary>
				{#if tools.length}
					<ul class="ml-2.5 space-y-2 border-l pl-3 text-xs">
						{#each tools as tool (tool.id)}
							{@const status = !running && tool.status === 'running' ? 'interrupted' : tool.status}
							<li class="space-y-0.5">
								<div class="flex flex-wrap items-baseline gap-x-2">
									<span class="font-medium">{readable(tool.name)}</span>
									<span class={status === 'failed' || status === 'interrupted' ? 'text-destructive' : 'text-muted-foreground'}>
										{readable(status)}
									</span>
								</div>
								{#if tool.detail}
									<p class="whitespace-pre-wrap leading-relaxed text-muted-foreground wrap-break-word">{tool.detail}</p>
								{/if}
							</li>
						{/each}
					</ul>
				{:else}
					<p class="ml-2.5 border-l pl-3 text-xs leading-relaxed text-muted-foreground">Waiting for tool calls…</p>
				{/if}
			</details>
		{/if}
	</div>
{/if}
