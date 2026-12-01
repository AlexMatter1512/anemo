import { resolve } from '$app/paths';
import { createContext } from 'svelte';
import { api, apiResponse, ApiError, errorText } from './domain.js';

export type AgentModel = {
	provider: 'openai' | 'gemini';
	model: string;
	reasoning_efforts?: string[];
};

export const agentTools = [
	{ id: 'list_videos', label: 'List project videos' },
	{ id: 'motion_intervals', label: 'Read motion analysis' },
	{ id: 'inspect_frame', label: 'Inspect a frame' },
	{ id: 'inspect_frame_range', label: 'Sample a range of frames' }
] as const;

type AgentTool = typeof agentTools[number]['id'];

export type AgentCitation = {
	href: string;
	video_name: string;
	frame: number;
	timestamp: number;
};

export type AgentActivity = {
	thinking: string[];
	tools: {
		id: string;
		name: string;
		status: 'running' | 'complete' | 'failed';
		detail: string;
	}[];
};

export type AgentTurn = AgentModel & {
	id: string;
	prompt: string;
	answer: string;
	citations: AgentCitation[];
	status: 'running' | 'complete' | 'failed';
	created_at: string;
	activity?: AgentActivity;
	attachments?: { href: string; label: string }[];
};

export type AgentSpeciesCrops = {
	build_id: string;
	revision: number;
	track_id: string;
	crop_ids: string[];
};

export type AgentChatSummary = AgentModel & {
	id: string;
	project_id: string;
	project_name: string;
	owner_name: string;
	can_continue: boolean;
	title: string;
	created_at: string;
	updated_at: string;
};

type ModelCatalog = {
	models: AgentModel[];
	daily_limit: number;
	used_today: number;
};

type AgentRequest = {
	prompt: string;
	request_id: string;
	tools: AgentTool[];
	reasoning_effort: string;
	species_crops?: AgentSpeciesCrops;
};
type ChatDetail = { chat: AgentChatSummary; turns: AgentTurn[] };
type ChatReply = { chat: AgentChatSummary };
type StreamRecord = { turn?: AgentTurn; chat?: AgentChatSummary; replay?: boolean; error?: string };

export const modelKey = ({ provider, model }: AgentModel) => `${provider}:${model}`;
export const providerName = { openai: 'OpenAI', gemini: 'Gemini' };
const chatPath = (id: string) => '/agent/chats/' + encodeURIComponent(id);
const storedChatKey = 'anemo:agent:current';
const projectQuery = (projectId: string) => '?' + new URLSearchParams({ project_id: projectId });

export function agentHref(projectId = '', chatId = '') {
	const query = new URLSearchParams();
	if (projectId) query.set('project', projectId);
	if (chatId) query.set('chat', chatId);
	return query.size ? `${resolve('/')}?${query}` : resolve('/');
}

export async function legacyAgentHref(projectId: string, chatId: string) {
	if (projectId || !chatId) return agentHref(projectId, chatId);
	try {
		const { chat } = await api<ChatDetail>(chatPath(chatId), 'GET', undefined, AbortSignal.timeout(10_000));
		return agentHref(chat.project_id, chatId);
	} catch {
		return agentHref();
	}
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
	readonly projectId: string;
	modelId = $state('');
	reasoningEffort = $state('');
	enabledTools = $state<AgentTool[]>(agentTools.map(({ id }) => id));
	summary = $state.raw<AgentChatSummary>();
	turns = $state.raw<AgentTurn[]>([]);
	#draft = $state('');
	#draftRevision = 0;
	loading = $state(false);
	sending = $state(false);
	loaded = $state(true);
	historyError = $state('');
	sendError = $state('');
	modelSaving = $state(false);
	modelSaveError = $state('');
	speciesCrops?: AgentSpeciesCrops;
	#pending?: { key: string; request: AgentRequest };
	#onSummary: (summary: AgentChatSummary) => void;

	constructor(projectId: string, modelId: string, onSummary: (summary: AgentChatSummary) => void) {
		this.projectId = projectId;
		this.modelId = modelId;
		this.#onSummary = onSummary;
	}

	get draft() { return this.#draft; }
	get readOnly() { return this.summary?.can_continue === false; }

	set draft(value: string) {
		this.#draft = value;
		this.#draftRevision += 1;
	}

	clearDraft() {
		this.draft = '';
		return this.#draftRevision;
	}

	restoreDraft(value: string, revision: number) {
		if (revision === this.#draftRevision) this.draft = value;
	}

	selectModel(id: string) {
		if (id !== this.modelId) this.reasoningEffort = '';
		this.modelId = id;
	}

	applySummary(summary: AgentChatSummary, expectedId?: string) {
		if (!summary.id || (expectedId !== undefined && summary.id !== expectedId)
			|| summary.project_id !== this.projectId) {
			throw new Error('The saved conversation did not match the requested chat.');
		}
		this.summary = summary;
		this.selectModel(modelKey(summary));
		this.#onSummary(summary);
	}

	async load(background = false) {
		const id = this.summary?.id;
		if (!id || this.loading || this.sending || this.modelSaving) return;
		this.loading = true;
		try {
			const { chat, turns } = await api<ChatDetail>(
				chatPath(id) + projectQuery(this.projectId), 'GET', undefined, AbortSignal.timeout(10_000)
			);
			this.applySummary(chat, id);
			this.turns = turns;
			this.historyError = '';
			this.loaded = true;
		} catch (error) {
			if (!background || !this.loaded) this.historyError = errorText(error);
		} finally {
			this.loading = false;
		}
	}

	pendingRequest(prompt: string): AgentRequest {
		const options = {
			prompt,
			tools: this.speciesCrops ? [] : [...this.enabledTools].sort(),
			reasoning_effort: this.reasoningEffort,
			species_crops: this.speciesCrops
		};
		const key = JSON.stringify([this.modelId, options]);
		if (this.#pending?.key !== key) {
			this.#pending = { key, request: { ...options, request_id: crypto.randomUUID() } };
		}
		return this.#pending.request;
	}

	updateTurn(turn: AgentTurn) {
		const previous = this.turns.find(({ id }) => id === turn.id);
		if (previous && previous.status !== 'running' && turn.status === 'running') return;
		if (!turn.activity && previous?.activity) turn = { ...turn, activity: previous.activity };
		this.turns = previous
			? this.turns.map((entry) => entry.id === turn.id ? turn : entry)
			: [...this.turns, turn];
	}

	discardTurn(id: string) {
		this.turns = this.turns.filter((entry) => entry.id !== id);
	}

	finishTurn(turn: AgentTurn, request: AgentRequest) {
		if (turn.id !== request.request_id) throw new Error('The agent returned a different request.');
		this.updateTurn(turn);
		this.speciesCrops = undefined;
		this.#pending = undefined;
	}
}

async function streamTurn(id: string, request: AgentRequest, onRecord: (record: StreamRecord) => void) {
	const response = await apiResponse(chatPath(id) + '/turns/stream', 'POST', request);
	if (!response.body) throw new Error('The agent response could not be read.');
	const reader = response.body.getReader();
	const decoder = new TextDecoder();
	let buffer = '';
	try {
		while (true) {
			const { value, done } = await reader.read();
			if (done) throw new Error('The connection to the agent was interrupted. Try again.');
			buffer += decoder.decode(value, { stream: true });
			const records = buffer.split('\n');
			buffer = records.pop() ?? '';
			for (const line of records) {
				if (!line.trim()) continue;
				const record = JSON.parse(line) as StreamRecord;
				if (record.error) throw new Error(record.error);
				if (!record.turn || record.turn.id !== request.request_id) {
					throw new Error('The agent returned a different request.');
				}
				onRecord(record);
				if (record.replay || record.turn.status !== 'running') return record.turn;
			}
		}
	} finally {
		void reader.cancel().catch(() => undefined);
		reader.releaseLock();
	}
}

function storedChat(projectId: string) {
	try {
		return sessionStorage.getItem(`${storedChatKey}:${projectId}`) ?? sessionStorage.getItem(storedChatKey) ?? '';
	} catch {
		return '';
	}
}

function rememberChat(projectId: string, id: string) {
	if (!projectId) return;
	try {
		sessionStorage.setItem(`${storedChatKey}:${projectId}`, id);
		sessionStorage.removeItem(storedChatKey);
	} catch {
		// Chat state remains available in the active app session.
	}
}

export class AgentChat {
	#projectId = $state('');
	models = $state.raw<AgentModel[]>([]);
	chats = $state.raw<AgentChatSummary[]>([]);
	dailyLimit = $state(0);
	usedToday = $state(0);
	loading = $state(false);
	loaded = $state(false);
	modelError = $state('');
	chatsError = $state('');
	opening = $state(false);
	openError = $state('');
	active = $state.raw(new Conversation('', '', (summary) => this.#record(summary)));
	#conversations = new Map<string, Conversation>();
	#selection = 0;
	#scope = 0;
	#catalogRequest?: Promise<void>;
	#loadRequest?: Promise<void>;

	get projectId() { return this.#projectId; }
	get modelId() { return this.active.modelId; }
	get current() { return this.active.summary; }
	get currentChatId() { return this.current?.id ?? ''; }
	get modelSaving() { return this.active.modelSaving; }
	get modelSaveError() { return this.active.modelSaveError; }

	#record(summary: AgentChatSummary) {
		if (summary.project_id !== this.projectId) return;
		this.chats = [...this.chats.filter(({ id }) => id !== summary.id), summary].sort(
			(a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at) || b.id.localeCompare(a.id),
		);
	}

	#modelOrDefault(modelId: string) {
		if (this.models.some((model) => modelKey(model) === modelId)) return modelId;
		return this.models[0] ? modelKey(this.models[0]) : '';
	}

	#resetConversation() {
		this.#selection += 1;
		this.active = new Conversation(this.projectId, this.#modelOrDefault(this.modelId), (summary) => this.#record(summary));
		this.opening = false;
		this.openError = '';
	}

	startNew() {
		this.#resetConversation();
		rememberChat(this.projectId, '');
	}

	async enterProject(projectId: string, chatId: string) {
		if (projectId === this.projectId) {
			if (projectId && chatId) await this.open(chatId);
			return;
		}
		const remembered = projectId ? storedChat(projectId) : '';
		const scope = ++this.#scope;
		this.#projectId = projectId;
		this.#resetConversation();
		this.chats = [];
		this.chatsError = '';
		this.loaded = false;
		this.loading = false;
		this.#loadRequest = undefined;
		if (!projectId) return;

		const selection = this.#selection;
		await this.load();
		if (scope !== this.#scope || selection !== this.#selection) return;
		const id = chatId || this.chats.find(({ id }) => id === remembered)?.id
			|| this.chats.find(({ can_continue }) => can_continue)?.id;
		if (id) await this.open(id);
	}

	async open(id: string) {
		const projectId = this.projectId;
		if (!id || !projectId) return false;
		if (this.currentChatId === id && !this.opening) return true;
		const selection = ++this.#selection;
		this.opening = true;
		this.openError = '';
		try {
			let conversation = this.#conversations.get(id);
			if (conversation?.projectId === projectId) {
				void conversation.load(true);
			} else {
				const { chat, turns } = await api<ChatDetail>(
					chatPath(id) + projectQuery(projectId), 'GET', undefined, AbortSignal.timeout(10_000)
				);
				if (selection !== this.#selection) return false;
				conversation = new Conversation(projectId, '', (summary) => this.#record(summary));
				conversation.applySummary(chat, id);
				conversation.turns = turns;
				this.#conversations.set(id, conversation);
			}
			this.active = conversation;
			rememberChat(projectId, id);
			return true;
		} catch (error) {
			if (selection === this.#selection) {
				this.openError = errorText(error);
				if (storedChat(projectId) === id && error instanceof ApiError && [401, 403, 404].includes(error.status)) {
					rememberChat(projectId, '');
				}
			}
			return false;
		} finally {
			if (selection === this.#selection) this.opening = false;
		}
	}

	load() {
		if (!this.projectId) return Promise.resolve();
		if (this.#loadRequest) return this.#loadRequest;
		const scope = this.#scope;
		const request = this.#load(scope).finally(() => {
			if (scope === this.#scope) this.#loadRequest = undefined;
		});
		this.#loadRequest = request;
		return request;
	}

	async #load(scope: number) {
		this.loading = true;
		try {
			await Promise.all([this.refreshCatalog(), this.refreshChats()]);
			if (scope === this.#scope) this.loaded = true;
		} finally {
			if (scope === this.#scope) this.loading = false;
		}
	}

	async refreshChats() {
		const projectId = this.projectId;
		const scope = this.#scope;
		if (!projectId) return;
		try {
			const { chats } = await api<{ chats: AgentChatSummary[] }>(
				'/agent/chats' + projectQuery(projectId), 'GET', undefined, AbortSignal.timeout(10_000)
			);
			if (scope !== this.#scope) return;
			this.chats = chats.filter((chat) => chat.project_id === projectId);
			for (const { summary } of this.#conversations.values()) {
				if (!summary || summary.project_id !== projectId) continue;
				const updated = this.chats.find(({ id }) => id === summary.id);
				if (!updated || Date.parse(summary.updated_at) > Date.parse(updated.updated_at)) this.#record(summary);
			}
			this.chatsError = '';
		} catch (error) {
			if (scope === this.#scope) this.chatsError = errorText(error);
		}
	}

	refreshCatalog() {
		this.#catalogRequest ??= this.#refreshCatalog().finally(() => { this.#catalogRequest = undefined; });
		return this.#catalogRequest;
	}

	async #refreshCatalog() {
		try {
			const catalog = await api<ModelCatalog>('/agent/models', 'GET', undefined, AbortSignal.timeout(10_000));
			this.models = catalog.models;
			this.dailyLimit = catalog.daily_limit;
			this.usedToday = catalog.used_today;
			if (!this.current && !this.active.sending) {
				this.active.selectModel(this.#modelOrDefault(this.modelId));
			}
			this.modelError = '';
		} catch (error) {
			this.modelError = errorText(error);
		}
	}

	async changeModel(modelId: string) {
		const conversation = this.active;
		const model = this.models.find((entry) => modelKey(entry) === modelId);
		if (!model || conversation.readOnly || conversation.sending || conversation.modelSaving || conversation.loading) return false;
		if (modelId === conversation.modelId) return true;
		conversation.modelSaveError = '';
		const id = conversation.summary?.id;
		if (!id) {
			conversation.selectModel(modelId);
			return true;
		}
		conversation.modelSaving = true;
		try {
			const { chat } = await api<ChatReply>(chatPath(id), 'PATCH', model);
			conversation.applySummary(chat, id);
			return true;
		} catch (error) {
			conversation.modelSaveError = errorText(error);
			return false;
		} finally {
			conversation.modelSaving = false;
		}
	}

	async identifySpecies(crops: AgentSpeciesCrops, model: AgentModel): Promise<boolean> {
		const projectId = this.projectId;
		if (!projectId) throw new Error('Open the source project to identify these crops.');
		const selected = modelKey(model);
		if (!this.models.some((candidate) => modelKey(candidate) === selected)) await this.refreshCatalog();
		if (projectId !== this.projectId) throw new Error('The active project changed. Select these crops again.');
		if (!this.models.some((candidate) => modelKey(candidate) === selected)) {
			throw new Error(this.modelError || 'That model is unavailable for your account.');
		}
		if (this.active.sending) throw new Error('Wait for the current Agent request to finish.');

		this.startNew();
		const conversation = this.active;
		conversation.selectModel(selected);
		conversation.speciesCrops = crops;
		conversation.draft = 'identify the specie from the pictures';
		const accepted = await this.send();
		if (!accepted) throw new Error(conversation.sendError || 'Could not send the selected crops.');
		return true;
	}

	async send(): Promise<boolean> {
		const conversation = this.active;
		const draft = conversation.draft;
		const prompt = draft.trim();
		const model = this.models.find((entry) => modelKey(entry) === conversation.modelId);
		if (!prompt || !model || conversation.readOnly || conversation.projectId !== this.projectId || !this.projectId
			|| conversation.sending || conversation.loading
			|| conversation.modelSaving || this.opening) return false;
		conversation.sending = true;
		conversation.sendError = '';
		const request = conversation.pendingRequest(prompt);
		const draftRevision = conversation.clearDraft();
		let persisted = conversation.turns.some(({ id }) => id === request.request_id);
		if (!persisted) {
			conversation.updateTurn({
				...model, id: request.request_id, prompt, answer: '', citations: [],
				status: 'running', created_at: new Date().toISOString(),
			});
		}
		try {
			let id = conversation.summary?.id;
			if (!id) {
				const { chat } = await api<ChatReply>('/agent/chats', 'POST', { project_id: conversation.projectId, ...model });
				conversation.applySummary(chat);
				id = chat.id;
				this.#conversations.set(id, conversation);
				if (this.active === conversation) rememberChat(conversation.projectId, id);
			}
			const chatId = id;
			const turn = await streamTurn(chatId, request, (record) => {
				persisted = true;
				if (record.chat) conversation.applySummary(record.chat, chatId);
				if (record.turn) conversation.updateTurn(record.turn);
			});
			conversation.finishTurn(turn, request);
		} catch (error) {
			if (!persisted) conversation.discardTurn(request.request_id);
			conversation.restoreDraft(draft, draftRevision);
			conversation.sendError = errorText(error);
		} finally {
			conversation.sending = false;
		}
		if (conversation.sendError) void conversation.load(true);
		void this.refreshCatalog();
		return persisted;
	}
}

export const [getAgentChat, setAgentChat] = createContext<AgentChat>();
