<script lang="ts">
  import { page } from '$app/state';
  import HelpArticle from '$lib/components/HelpArticle.svelte';
  import { guidePages } from '$lib/content/guide';

  const current = $derived(guidePages.find((p) => p.slug === page.params.slug));
</script>

{#if current}
  <HelpArticle markdown={current.markdown} />
{:else}
  <p class="text-base-content/50">
    Page not found. <a class="link" href="/help">Back to the guide</a>.
  </p>
{/if}
