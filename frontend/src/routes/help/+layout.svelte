<script lang="ts">
  import { page } from '$app/state';
  import { guidePages } from '$lib/content/guide';

  let { children } = $props();
</script>

<svelte:head>
  <title>Help — LFNP DAQ</title>
</svelte:head>

<div class="mx-auto max-w-5xl">
  <h1 class="w-fit uppercase text-4xl my-2 mb-4 p-2 bg-neutral">
    <strong>Help</strong>
  </h1>

  <ul class="menu menu-horizontal bg-base-200 rounded-box mb-6 flex-wrap gap-1">
    {#each guidePages as p}
      <li>
        <a
          href={p.slug ? `/help/${p.slug}` : '/help'}
          class:active={p.slug
            ? page.url.pathname === `/help/${p.slug}`
            : page.url.pathname === '/help'}>
          {p.title}
        </a>
      </li>
    {/each}
  </ul>

  {@render children()}
</div>
