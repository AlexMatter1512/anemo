<script lang="ts">
	import { toggleMode } from 'mode-watcher';
	import Moon from '@lucide/svelte/icons/moon';
	import Plus from '@lucide/svelte/icons/plus';
	import Settings from '@lucide/svelte/icons/settings';
	import Sun from '@lucide/svelte/icons/sun';
	import { Button } from '#lib/components/ui/button/index.js';
	import { settingsHref } from '#lib/settings.js';
	import AgentToggle from './AgentToggle.svelte';

	let { projectId = '', canCreate = true, onNewProject }: {
		projectId?: string;
		canCreate?: boolean;
		onNewProject: () => void;
	} = $props();
</script>

<div class="flex shrink-0 items-center gap-1.5 sm:gap-2">
	<Button variant="outline" size="icon-sm" aria-label="New project" title="New project" aria-haspopup="dialog" disabled={!canCreate} onclick={onNewProject}>
		<Plus aria-hidden="true" />
	</Button>
	{#if projectId}<AgentToggle />{/if}
	<Button href={settingsHref()} variant="outline" size="icon-sm" aria-label="Settings" title="Settings">
		<Settings aria-hidden="true" />
	</Button>
	<Button variant="outline" size="icon-sm" aria-label="Toggle color theme" title="Toggle color theme" onclick={toggleMode}>
		<Moon class="dark:hidden" aria-hidden="true" /><Sun class="hidden dark:inline" aria-hidden="true" />
	</Button>
</div>
