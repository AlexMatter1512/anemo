<script lang="ts">
	import type { Snippet } from 'svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';

	let {
		title,
		close,
		busy = false,
		wide = false,
		children
	}: {
		title: string;
		close: () => void;
		busy?: boolean;
		wide?: boolean;
		children: Snippet;
	} = $props();
	function changeOpen(open: boolean) {
		if (!open && !busy) close();
	}
</script>

<Dialog.Root open={true} onOpenChange={changeOpen}>
	<Dialog.Content
		showCloseButton={false}
		escapeKeydownBehavior={busy ? 'ignore' : 'close'}
		interactOutsideBehavior={busy ? 'ignore' : 'close'}
		class={wide ? 'max-h-[85vh] overflow-y-auto sm:max-w-4xl' : 'max-h-[85vh] overflow-y-auto sm:max-w-lg'}
	>
		<Dialog.Header class="flex flex-row items-start justify-between gap-4 border-b pb-3">
			<Dialog.Title class="min-w-0 break-words pt-1 text-lg">{title}</Dialog.Title>
			<Button variant="ghost" size="sm" onclick={close} disabled={busy} aria-label="Close dialog">
				Close
			</Button>
		</Dialog.Header>
		{@render children()}
	</Dialog.Content>
</Dialog.Root>
