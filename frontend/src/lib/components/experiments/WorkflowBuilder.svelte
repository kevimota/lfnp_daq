<script lang="ts">
	import { Plus } from '@lucide/svelte';

	interface TaskTypeInfo {
		type: string;
		schema: any;
	}

	interface Props {
		tasks?: any[];
		taskTypes?: TaskTypeInfo[];
		detectorNames?: string[];
	}

	let {
		tasks = $bindable([]),
		taskTypes = [],
		detectorNames = []
	}: Props = $props();

	// Draft task being edited; null = modal closed. index -1 = new task.
	let editingIndex = $state<number | null>(null);
	let draft = $state<any>(null);
	let editorError = $state<string | null>(null);
	let dragIndex = $state<number | null>(null);
	let dragOverIndex = $state<number | null>(null);

	function schemaFor(type: string): any {
		return taskTypes.find((info) => info.type === type)?.schema ?? { properties: {} };
	}

	function entries(value: any): [string, any][] {
		return Object.entries(value ?? {});
	}

	function unwrap(prop: any): any {
		if (!prop) return {};
		const branches = prop.anyOf ?? prop.oneOf;
		if (Array.isArray(branches)) {
			const nonNull = branches.filter((branch: any) => branch.type !== 'null');
			if (nonNull.length === 1) {
				const inner = unwrap(nonNull[0]);
				return {
					...inner,
					title: prop.title ?? inner.title,
					description: prop.description ?? inner.description,
					default: prop.default ?? inner.default
				};
			}
		}
		return prop;
	}

	function optionsFor(prop: any): string[] {
		const field = unwrap(prop);
		if (!field) return [];
		if (Array.isArray(field.enum)) return field.enum.map((value: any) => String(value));
		const pattern = field.pattern;
		if (typeof pattern === 'string') {
			const match = /^\^\(?([\w-]+(?:\|[\w-]+)*)\)?\$$/.exec(pattern);
			if (match) return match[1].split('|');
		}
		return [];
	}

	function parseList(text: string, itemType: string | undefined): any[] {
		const items = text
			.split(',')
			.map((value) => value.trim())
			.filter(Boolean);
		if (itemType === 'number' || itemType === 'integer') {
			return items.map(Number).filter((value: number) => !Number.isNaN(value));
		}
		if (itemType === 'boolean') {
			return items.map((value) => value.toLowerCase() === 'true' || value === '1');
		}
		return items;
	}

	function defaultsFor(type: string): Record<string, any> {
		const schema = schemaFor(type);
		const properties = schema.properties ?? {};
		const params: Record<string, any> = {};
		for (const [key, prop] of Object.entries<any>(properties)) {
			if (prop.default !== undefined) params[key] = prop.default;
		}
		for (const key of schema.required ?? []) {
			if (key in params) continue;
			const prop = properties[key] ?? {};
			const options = optionsFor(prop);
			if (options.length) params[key] = options[0];
			else if (prop.type === 'array') params[key] = [];
			else if (prop.type === 'boolean') params[key] = false;
			else if (prop.type === 'number' || prop.type === 'integer') params[key] = 0;
			else params[key] = '';
		}
		return params;
	}

	function summary(task: any): string {
		const params = task?.params ?? {};
		const keys = [
			'detector_names',
			'detectors',
			'detector',
			'target_state',
			'duration_s',
			'duration_seconds',
			'trigger_mode',
			'env_correction_mode'
		];
		const parts: string[] = [];
		for (const key of keys) {
			const value = params[key];
			if (value === undefined || value === null) continue;
			if (Array.isArray(value) && value.length === 0) continue;
			parts.push(Array.isArray(value) ? value.join(', ') : String(value));
			if (parts.length >= 3) break;
		}
		return parts.join(' · ');
	}

	function openEditor(index: number) {
		editingIndex = index;
		draft = JSON.parse(JSON.stringify(tasks[index]));
		editorError = null;
	}

	function openNew() {
		const type = taskTypes[0]?.type ?? 'wait';
		editingIndex = -1;
		draft = { type, params: defaultsFor(type) };
		editorError = null;
	}

	function closeEditor() {
		editingIndex = null;
		draft = null;
		editorError = null;
	}

	function changeDraftType(type: string) {
		draft.type = type;
		draft.params = defaultsFor(type);
	}

	function setParam(key: string, value: any) {
		draft.params[key] = value;
	}

	function isDetectorList(key: string, prop: any): boolean {
		return (
			(key === 'detector_names' || key === 'detectors') &&
			(prop?.type === 'array' ? prop.items?.type === 'string' : true)
		);
	}

	function isDetectorSingle(key: string): boolean {
		return key === 'detector';
	}

	function toggleDetector(key: string, name: string, checked: boolean) {
		const current: string[] = Array.isArray(draft.params[key]) ? [...draft.params[key]] : [];
		draft.params[key] = checked
			? [...current.filter((item) => item !== name), name]
			: current.filter((item) => item !== name);
	}

	function missingRequired(): string[] {
		const schema = schemaFor(draft.type);
		return (schema.required ?? []).filter((key: string) => {
			const value = draft.params[key];
			return (
				value === undefined ||
				value === null ||
				value === '' ||
				(Array.isArray(value) && value.length === 0)
			);
		});
	}

	function saveDraft() {
		const missing = missingRequired();
		if (missing.length) {
			editorError = `Missing required: ${missing.join(', ')}`;
			return;
		}
		if (editingIndex === -1) {
			tasks = [...tasks, draft];
		} else if (editingIndex !== null) {
			const copy = [...tasks];
			copy[editingIndex] = draft;
			tasks = copy;
		}
		closeEditor();
	}

	function removeTask(index: number) {
		tasks = tasks.filter((_: any, i: number) => i !== index);
	}

	function moveTask(index: number, delta: number) {
		const next = index + delta;
		if (next < 0 || next >= tasks.length) return;
		const copy = [...tasks];
		[copy[index], copy[next]] = [copy[next], copy[index]];
		tasks = copy;
	}

	function dropTask(index: number) {
		if (dragIndex === null || dragIndex === index) {
			dragIndex = null;
			dragOverIndex = null;
			return;
		}
		const copy = [...tasks];
		const [moved] = copy.splice(dragIndex, 1);
		copy.splice(index, 0, moved);
		tasks = copy;
		dragIndex = null;
		dragOverIndex = null;
	}
</script>

<div class="flex flex-col gap-2" role="list">
	{#each tasks as task, i (i)}
		<div
			class="flex items-center gap-2 rounded-box border bg-base-100 p-2 {dragOverIndex === i ? 'border-primary' : 'border-base-300'}"
			role="listitem"
			draggable="true"
			ondragstart={() => (dragIndex = i)}
			ondragover={(e) => {
				e.preventDefault();
				dragOverIndex = i;
			}}
			ondragleave={() => {
				if (dragOverIndex === i) dragOverIndex = null;
			}}
			ondrop={(e) => {
				e.preventDefault();
				dropTask(i);
			}}
			ondragend={() => {
				dragIndex = null;
				dragOverIndex = null;
			}}
		>
			<span class="cursor-grab badge badge-neutral badge-sm" title="Drag to reorder">{i + 1}</span>
			<button type="button" class="flex min-w-0 flex-1 flex-col items-start text-left" onclick={() => openEditor(i)}>
				<span class="font-mono text-sm font-semibold">{task.type}</span>
				<span class="truncate text-xs opacity-60">{summary(task) || 'no parameters'}</span>
			</button>
			<button class="btn btn-ghost btn-xs" onclick={() => moveTask(i, -1)} disabled={i === 0}>↑</button>
			<button class="btn btn-ghost btn-xs" onclick={() => moveTask(i, 1)} disabled={i === tasks.length - 1}>↓</button>
			<button class="btn btn-ghost btn-xs text-error" onclick={() => removeTask(i)}>✕</button>
		</div>
	{:else}
		<p class="text-sm opacity-60">No tasks yet. Add one below.</p>
	{/each}
	<button class="btn btn-outline btn-sm self-start" onclick={openNew}>
		<Plus size={14} /> Add task
	</button>
</div>

{#if draft}
	<div class="modal modal-open" role="dialog">
		<div class="modal-box max-h-[85vh] max-w-3xl overflow-y-auto">
			<h3 class="text-lg font-bold">
				{editingIndex === -1 ? 'Add task' : `Edit task ${(editingIndex ?? 0) + 1}`}
			</h3>
			<div class="mt-3 flex flex-col gap-4">
				<div class="form-control flex flex-col">
					<span class="label-text">Task type</span>
					<select
						class="select select-bordered w-full"
						value={draft.type}
						onchange={(e) => changeDraftType(e.currentTarget.value)}
					>
						{#each taskTypes as info (info.type)}
							<option value={info.type}>{info.type}</option>
						{/each}
					</select>
					{#if schemaFor(draft.type).description}
						<span class="text-sm opacity-60">{schemaFor(draft.type).description}</span>
					{/if}
				</div>

				<div class="grid gap-4 md:grid-cols-2">
					{#each entries(schemaFor(draft.type).properties) as [key, prop]}
						{@const field = unwrap(prop)}
						{@const options = optionsFor(field)}
						{@const required = (schemaFor(draft.type).required ?? []).includes(key)}
						<div class="form-control flex flex-col">
							<span class="label-text">
								{field.title ?? key}{#if required}<span class="text-error"> *</span>{/if}
							</span>
							{#if isDetectorList(key, field)}
								<div class="flex flex-wrap gap-x-3 gap-y-1 rounded-box border border-base-300 p-2">
									{#each detectorNames as name (name)}
										<label class="label cursor-pointer gap-2">
											<input
												type="checkbox"
												class="checkbox checkbox-sm"
												checked={(draft.params[key] ?? []).includes(name)}
												onchange={(e) => toggleDetector(key, name, e.currentTarget.checked)}
											/>
											<span class="label-text">{name}</span>
										</label>
									{:else}
										<span class="text-sm opacity-60">No detectors in the active definition.</span>
									{/each}
								</div>
								<span class="text-sm opacity-60">
									{key === 'detectors' ? 'Leave empty to use all detectors.' : 'From the active definition.'}
								</span>
							{:else if isDetectorSingle(key)}
								<select
									class="select select-bordered w-full"
									value={draft.params[key] ?? ''}
									onchange={(e) => setParam(key, e.currentTarget.value)}
								>
									<option value="" disabled>…</option>
									{#each detectorNames as name (name)}
										<option value={name}>{name}</option>
									{/each}
								</select>
							{:else if options.length}
								<select
									class="select select-bordered w-full"
									value={draft.params[key] ?? ''}
									onchange={(e) => setParam(key, e.currentTarget.value)}
								>
									<option value="" disabled>…</option>
									{#each options as option}
										<option value={option}>{option}</option>
									{/each}
								</select>
							{:else if field.type === 'boolean'}
								<input
									type="checkbox"
									class="toggle"
									checked={!!draft.params[key]}
									onchange={(e) => setParam(key, e.currentTarget.checked)}
								/>
							{:else if field.type === 'number' || field.type === 'integer'}
								<input type="number" class="input input-bordered w-full" bind:value={draft.params[key]} />
							{:else if field.type === 'array' && ['string', 'number', 'integer', 'boolean'].includes(field.items?.type ?? '')}
								<input
									class="input input-bordered w-full"
									placeholder="comma-separated"
									value={(draft.params[key] ?? []).join(', ')}
									onchange={(e) => setParam(key, parseList(e.currentTarget.value, field.items?.type))}
								/>
							{:else if field.type === 'string'}
								<input class="input input-bordered w-full" bind:value={draft.params[key]} />
							{:else}
								<textarea
									class="textarea textarea-bordered w-full font-mono text-sm"
									rows="3"
									placeholder="JSON value"
									value={JSON.stringify(draft.params[key] ?? null, null, 2)}
									oninput={(e) => {
										try {
											setParam(key, JSON.parse(e.currentTarget.value));
										} catch {}
									}}
								></textarea>
							{/if}
							{#if field.description}
								<span class="text-sm opacity-60">{field.description}</span>
							{/if}
						</div>
					{/each}
				</div>
				{#if editorError}
					<div class="alert alert-error">{editorError}</div>
				{/if}
			</div>
			<div class="modal-action">
				<button class="btn btn-ghost" onclick={closeEditor}>Cancel</button>
				<button class="btn btn-primary" onclick={saveDraft}>Save task</button>
			</div>
		</div>
		<div class="modal-backdrop" onclick={closeEditor}></div>
	</div>
{/if}
