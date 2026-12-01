import { resolve } from '$app/paths';
import { createContext } from 'svelte';
import { api, errorText, projectUrl, type Project } from './domain.js';

export type AgentModel = {
	provider: 'openai' | 'gemini';
	model: string;
};

export type AgentCitation = {
	href: string;
	video_name: string;
	frame: number;
	timestamp: number;
};

type AgentTurn = AgentModel & {
	id: string;
	prompt: string;
	answer: string;
	citations: AgentCitation[];
	status: 'running' | 'complete' | 'failed';
};

type ModelCatalog = {
	models: AgentModel[];
	daily_limit: number;
	used_today: number;
};

type AgentRequest = AgentModel & { prompt: string; request_id: string };

export const modelKey = ({ provider, model }: AgentModel) => `${provider}:${model}`;
export const providerName = { openai: 'OpenAI', gemini: 'Gemini' };

export function agentHref(projectId = '') {
	const route = `${resolve('/agent')}/`;
	return projectId ? `${route}?${new URLSearchParams({ project: projectId })}` : route;
}

export function frameHref(citation: AgentCitation, projectId: string) {
	if (!citation.href.startsWith('/?') || !Number.isSafeInteger(citation.frame) || citation.frame < 0) return;
	const query = new URLSearchParams(citation.href.slice(2));
	const video = query.get('video');
	if (query.get('project') !== projectId || query.get('view') !== 'video'
		|| !video || query.get('frame') !== String(citation.frame)) return;
	return `${resolve('/')}?${new URLSearchParams({ project: projectId, view: 'video', video, frame: String(citation.frame) })}`;
}

class Conversation {
	turns = $state.raw<AgentTurn[]>([]);
	draft = $state('');
	loading = $state(false);
	sending = $state(false);
	loaded = $state(false);
	historyError = $state('');
	sendError = $state('');
	#path: string;
	#pending?: AgentRequest;

	constructor(projectId: string) {
		this.#path = `${projectUrl(projectId)}/agent`;
	}

	async load(background = false) {
		if (this.loading || this.sending) return;
		this.loading = true;
		try {
			const { turns } = await api<{ turns: AgentTurn[] }>(this.#path, 'GET', undefined, AbortSignal.timeout(10_000));
			this.turns = turns;
			this.historyError = '';
			this.loaded = true;
		} catch (error) {
			if (!background || !this.loaded) this.historyError = errorText(error);
		} finally {
			this.loading = false;
		}
	}

	async send(model: AgentModel) {
		const prompt = this.draft.trim();
		if (!prompt || this.sending || this.loading) return;
		this.sending = true;
		this.sendError = '';
		const request = this.#pending?.prompt === prompt && modelKey(this.#pending) === modelKey(model)
			? this.#pending
			: { ...model, prompt, request_id: crypto.randomUUID() };
		this.#pending = request;
		try {
			const { turn } = await api<{ turn: AgentTurn }>(this.#path, 'POST', request);
			const position = this.turns.findIndex(({ id }) => id === turn.id);
			this.turns = position < 0
				? [...this.turns, turn]
				: this.turns.map((entry) => entry.id === turn.id ? turn : entry);
			if (this.draft.trim() === prompt) this.draft = '';
			this.#pending = undefined;
		} catch (error) {
			this.sendError = errorText(error);
		} finally {
			this.sending = false;
		}
		if (this.sendError) void this.load(true);
	}
}

export class AgentChat {
	projectId = $state('');
	modelId = $state('');
	projects = $state.raw<Project[]>([]);
	models = $state.raw<AgentModel[]>([]);
	dailyLimit = $state(0);
	usedToday = $state(0);
	loading = $state(false);
	loaded = $state(false);
	projectError = $state('');
	modelError = $state('');
	#conversations = new Map<string, Conversation>();

	conversation(projectId: string) {
		let conversation = this.#conversations.get(projectId);
		if (!conversation) {
			conversation = new Conversation(projectId);
			this.#conversations.set(projectId, conversation);
		}
		return conversation;
	}

	async refreshCatalog() {
		if (this.loading) return;
		this.loading = true;
		const [projects, catalog] = await Promise.allSettled([
			api<Project[]>('/projects', 'GET', undefined, AbortSignal.timeout(10_000)),
			api<ModelCatalog>('/agent/models', 'GET', undefined, AbortSignal.timeout(10_000))
		]);
		if (projects.status === 'fulfilled') {
			this.projects = projects.value;
			this.projectError = '';
		} else {
			this.projectError = errorText(projects.reason);
		}
		if (catalog.status === 'fulfilled') {
			this.models = catalog.value.models;
			this.dailyLimit = catalog.value.daily_limit;
			this.usedToday = catalog.value.used_today;
			if (!this.models.some((model) => modelKey(model) === this.modelId)) {
				this.modelId = this.models[0] ? modelKey(this.models[0]) : '';
			}
			this.modelError = '';
		} else {
			this.modelError = errorText(catalog.reason);
		}
		this.loaded = true;
		this.loading = false;
	}
}

export const [getAgentChat, setAgentChat] = createContext<AgentChat>();
