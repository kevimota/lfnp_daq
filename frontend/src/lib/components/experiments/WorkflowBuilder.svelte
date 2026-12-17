<script lang="ts">
	import { Plus } from '@lucide/svelte';

	interface TaskTypeInfo {
		type: string;
		schema: any;
	}

	interface Props {
		tasks?: any[];
		taskTypes?: TaskTypeInfo[];
	}

	let { tasks = $bindable([]), taskTypes = [] }: Props = $props();

	function schemaFor(type: string): any {
		return taskTypes.find((info) => info.type === type)?.schema ?? { properties: {} };
	}

	function entries(value: any): [string, any][] {
		return Object.entries(value ?? {});
	}

	function optionsFor(prop: any): string[] {
		if (!prop) return [];
		if (Array.isArray(prop.enum)) return prop.enum.map((value: any) => String(value));
		const pattern = prop.pattern;
		if (typeof pattern === 'string') {
			const match = /^\^\(?([\w-]+(?:\|[\w-]+)*)\)?\$$/.exec(pattern);
			if (match) return match[1].split('|');
		}
		return [];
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

	function addTask(): void {
		const type = taskTypes[0]?.type ?? 'wait';
		tasks = [...tasks, { type, params: defaultsFor(type) }];
	}

	function removeTask(index: number): void {
		tasks = tasks.filter((_: any, i: number) => i !== index);
	}

	function moveTask(index: number, delta: number): void {
		const next = index + delta;
		if (next < 0 || next >= tasks.length) return;
		const copy = [...tasks];
		[copy[index], copy[next]] = [copy[next], copy[index]];
		tasks = copy;
	}

	function changeType(task: any, type: string): void {
		task.type = type;
		task.params = defaultsFor(type);
	}

	function setParam(task: any, key: string, value: any): void {
		task.params[key] = value;
	}
</script>

<div class="flex flex-col gap-2">
	{#each tasks as task, i}
		<div class="rounded-box border border-base-300 bg-base-100 p-3">
			<div class="flex items-center gap-2">
				<span class="badge badge-neutral badge-sm">{i + 1}</span>
				<select
					class="select select-bordered select-sm"
					value={task.type}
					onchange={(e) => changeType(task, e.currentTarget.value)}
				>
					{#each taskTypes as info (info.type)}
						<option value={info.type}>{info.type}</option>
					{/each}
				</select>
				<span class="ml-auto"></span>
				<button class="btn btn-ghost btn-xs" onclick={() => moveTask(i, -1)} disabled={i === 0}>↑</button>
				<button class="btn btn-ghost btn-xs" onclick={() => moveTask(i, 1)} disabled={i === tasks.length - 1}>↓</button>
				<button class="btn btn-ghost btn-xs text-error" onclick={() => removeTask(i)}>✕</button>
			</div>
			<div class="mt-2 grid gap-2 md:grid-cols-2">
				{#each entries(schemaFor(task.type).properties) as [key, prop]}
					{@const options = optionsFor(prop)}
					{@const required = (schemaFor(task.type).required ?? []).includes(key)}
					<label class="form-control">
						<span class="label-text text-xs">
							{prop.title ?? key}{#if required}<span class="text-error"> *</span>{/if}
						</span>
						{#if options.length}
							<select
								class="select select-bordered select-sm"
								value={task.params[key] ?? ''}
								onchange={(e) => setParam(task, key, e.currentTarget.value)}
							>
								<option value="" disabled>…</option>
								{#each options as option}
									<option value={option}>{option}</option>
								{/each}
							</select>
						{:else if prop.type === 'boolean'}
							<input
								type="checkbox"
								class="toggle toggle-sm"
								checked={!!task.params[key]}
								onchange={(e) => setParam(task, key, e.currentTarget.checked)}
							/>
						{:else if prop.type === 'number' || prop.type === 'integer'}
							<input
								type="number"
								class="input input-bordered input-sm"
								bind:value={task.params[key]}
							/>
						{:else if prop.type === 'array' && prop.items?.type === 'string'}
							<input
								class="input input-bordered input-sm"
								placeholder="comma-separated"
								value={(task.params[key] ?? []).join(', ')}
								onchange={(e) =>
									setParam(
										task,
										key,
										e.currentTarget.value
											.split(',')
											.map((value: string) => value.trim())
											.filter(Boolean)
									)}
							/>
						{:else if prop.type === 'string'}
							<input class="input input-bordered input-sm" bind:value={task.params[key]} />
						{:else}
							<textarea
								class="textarea textarea-bordered textarea-sm font-mono text-xs"
								rows="2"
								placeholder="JSON value"
								value={JSON.stringify(task.params[key] ?? null, null, 2)}
								oninput={(e) => {
									try {
										setParam(task, key, JSON.parse(e.currentTarget.value));
									} catch {}
								}}
							></textarea>
						{/if}
						{#if prop.description}
							<span class="text-xs opacity-60">{prop.description}</span>
						{/if}
					</label>
				{/each}
			</div>
		</div>
	{:else}
		<p class="text-sm opacity-60">No tasks yet. Add one below.</p>
	{/each}
	<button class="btn btn-outline btn-sm self-start" onclick={addTask}>
		<Plus size={14} /> Add task
	</button>
</div>
