<script lang="ts">
  import { Marked, type Tokens } from 'marked';

  let { markdown }: { markdown: string } = $props();

  // Guide pages link to each other as `page.md` so the same files work in the
  // app and on GitHub Pages. Map those links to the app's help routes here.
  const marked = new Marked({
    renderer: {
      heading({ tokens, depth }: Tokens.Heading) {
        // Mirrors Jekyll's heading ids so `page.md#section` works in the app too.
        const html = this.parser.parseInline(tokens);
        const id = html
          .toLowerCase()
          .replace(/<[^>]+>/g, '')
          .replace(/[^\w\s-]/g, '')
          .trim()
          .replace(/\s+/g, '-');
        return `<h${depth} id="${id}">${html}</h${depth}>`;
      },
      link({ href, title, tokens }: Tokens.Link) {
        const match = href.match(/^(?:\.\/)?([a-z0-9-]+)\.md(#.*)?$/i);
        if (!match) return false;

        const [, slug, hash = ''] = match;
        const target = slug === 'index' ? `/help${hash}` : `/help/${slug}${hash}`;
        const titleAttr = title ? ` title="${title}"` : '';
        return `<a href="${target}"${titleAttr}>${this.parser.parseInline(tokens)}</a>`;
      }
    }
  });

  const html = $derived(marked.parse(markdown, { async: false }));
</script>

<article class="prose prose-invert max-w-none">
  {@html html}
</article>

<style>
  article :global(img) {
    display: block;
    margin-left: auto;
    margin-right: auto;
  }
</style>
