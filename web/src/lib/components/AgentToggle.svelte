<script lang="ts">
	import MessageCircle from '@lucide/svelte/icons/message-circle';
	import { getAgentSidebar } from '#lib/agent-sidebar.svelte.js';
	import { Button } from '#lib/components/ui/button/index.js';

	let { projectId = '' }: { projectId?: string } = $props();
	const sidebar = getAgentSidebar();
</script>

<Button
	variant={sidebar.open ? 'secondary' : 'outline'}
	size="icon-sm"
	aria-label={sidebar.open ? 'Close Agent' : 'Open Agent'}
	aria-expanded={sidebar.open}
	aria-controls={sidebar.open ? 'agent-sidebar' : undefined}
	title={sidebar.open ? 'Close Agent' : 'Open Agent'}
	onclick={(event) => sidebar.toggle(projectId, event.currentTarget)}
>
	<MessageCircle aria-hidden="true" />
</Button>
