import { createContext } from 'svelte';
import type { AgentChat, AgentModel, AgentSpeciesCrops } from './agent-chat.svelte.js';

export const dockBreakpoint = 1024;
export const minAgentWidth = 340;
export const maxAgentWidth = (viewport: number) => Math.min(720, Math.max(minAgentWidth, viewport - 600));

export class AgentSidebarState {
	open = $state(false);
	width = $state(432);
	#requestedChat = '';
	#trigger: HTMLElement | undefined;
	#chat: AgentChat;

	constructor(chat: AgentChat) {
		this.#chat = chat;
	}

	toggle(trigger: HTMLElement) {
		if (this.open) this.close();
		else if (this.#chat.projectId) {
			this.open = true;
			this.#trigger = trigger;
			void this.#chat.refreshCatalog();
		}
	}

	setWorkspace(projectId: string, chatId: string) {
		const changed = this.#chat.projectId !== projectId;
		if (!changed && this.#requestedChat === chatId) return;
		if (changed) {
			this.open = Boolean(projectId && chatId);
			this.#trigger = undefined;
		} else if (projectId && chatId) {
			this.open = true;
		}
		this.#requestedChat = chatId;
		void this.#chat.enterProject(projectId, chatId);
	}

	identifySpecies(crops: AgentSpeciesCrops, model: AgentModel) {
		this.open = Boolean(this.#chat.projectId);
		return this.#chat.identifySpecies(crops, model);
	}

	close(restoreFocus = true) {
		this.open = false;
		const trigger = this.#trigger;
		if (restoreFocus && trigger) queueMicrotask(() => {
			if (trigger.isConnected) trigger.focus({ preventScroll: true });
		});
	}
}

export const [getAgentSidebar, setAgentSidebar] = createContext<AgentSidebarState>();
