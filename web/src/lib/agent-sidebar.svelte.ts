import { createContext } from 'svelte';
import type { AgentChat } from './agent-chat.svelte.js';

export const dockBreakpoint = 1024;
export const minAgentWidth = 340;
export const maxAgentWidth = (viewport: number) => Math.min(720, Math.max(minAgentWidth, viewport - 600));

export class AgentSidebarState {
	open = $state(false);
	width = $state(432);
	#revision = 0;
	#trigger: HTMLElement | undefined;
	#chat: AgentChat;

	constructor(chat: AgentChat) {
		this.#chat = chat;
	}

	toggle(projectId: string, trigger: HTMLElement) {
		if (this.open) this.close();
		else void this.show(projectId, '', trigger);
	}

	async show(projectId = '', chatId = '', trigger?: HTMLElement) {
		this.open = true;
		if (trigger) this.#trigger = trigger;
		const revision = ++this.#revision;
		const loaded = this.#chat.loaded;
		if (chatId) {
			await Promise.all([this.#chat.open(chatId), this.#chat.load()]);
		} else {
			await this.#chat.load();
			if (revision === this.#revision && projectId && this.#chat.projectId !== projectId) {
				this.#chat.startNew(projectId);
			}
		}
		if (loaded && revision === this.#revision) void this.#chat.refreshCatalog();
	}

	close(restoreFocus = true) {
		this.open = false;
		this.#revision += 1;
		const trigger = this.#trigger;
		if (restoreFocus && trigger) queueMicrotask(() => {
			if (trigger.isConnected) trigger.focus({ preventScroll: true });
		});
	}
}

export const [getAgentSidebar, setAgentSidebar] = createContext<AgentSidebarState>();
